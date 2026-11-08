"""Best-effort post-response summary maintenance.

The answer transaction is already committed before this function runs. Failures
are deliberately contained: original messages remain in MySQL and Redis is not
trimmed until both Chroma records are confirmed.
"""
import logging
import threading

from .chroma_memory import ArchiveUnavailable, ProfileVersionConflict
from .conversations import ConversationRepository
from .manager import InspectionMemoryManager, MemoryUnavailable
from .summary import SummaryGenerationError, SummaryGenerator
from .profile import ProfileGenerationError, ProfileGenerator


logger = logging.getLogger(__name__)
_active_guard = threading.Lock()
_active = set()


def _archive_batch(repo, archive, settings, user_id, conversation_id, generator, profile_generator=None):
    conversation = repo.owned(conversation_id)
    if hasattr(repo, 'has_private_attachments') and repo.has_private_attachments(conversation_id):
        # Private files and subsequent paraphrases stay in this conversation's
        # SQL/working memory, never in cross-conversation archive/profile data.
        return False
    sequence = conversation.message_count
    if sequence < settings.compression_trigger:
        return False
    checkpoint = archive.latest_checkpoint(user_id, conversation_id)
    covered = checkpoint.end_sequence if checkpoint else 0
    previous = checkpoint.summary if checkpoint else ''
    if sequence - covered < settings.compression_trigger:
        return False

    # Never archive the latest four complete turns. Use bounded, whole-turn
    # batches so a recovery of a very long SQL transcript cannot overflow Qwen.
    end_sequence = min(sequence - settings.retained_turns * 2,
                       covered + settings.compression_batch_messages)
    end_sequence -= end_sequence % 2
    if end_sequence <= covered:
        return False
    messages = repo.message_range(conversation_id, covered + 1, end_sequence)
    if len(messages) != end_sequence - covered:
        return False
    while len(messages) > 2 and sum(len(item['content']) for item in messages) > settings.summary_input_chars:
        messages = messages[:-2]
        end_sequence -= 2
    if (not messages or messages[0]['role'] != 'user' or messages[-1]['role'] != 'assistant'
            or any(item['sequence'] != covered + index + 1 for index, item in enumerate(messages))):
        return False

    # Capture revision BEFORE any slow summary/extraction work. A manual PATCH
    # or DELETE during that work makes the automatic proposal stale.
    profile_snapshot = None
    if profile_generator is not None and hasattr(archive, 'profile_state'):
        try:
            profile_snapshot = archive.profile_state(user_id)
        except ArchiveUnavailable:
            profile_generator = None
            logger.warning('Inspection profile read unavailable; summary maintenance continues')
    repo.db.rollback()  # Never hold a SQL transaction during model I/O.
    request_id = 'summary-' + conversation_id + '-' + str(covered + 1) + '-' + str(end_sequence)
    incremental = generator.incremental(messages, request_id)
    cumulative = generator.merge(previous, incremental, request_id)
    archived = archive.store(
        user_id, conversation_id, covered + 1, end_sequence, end_sequence,
        incremental, cumulative)
    if archived and profile_generator is not None:
        try:
            additions = profile_generator.extract(messages, request_id)
            if hasattr(profile_generator, 'reconcile') and hasattr(archive, 'reconcile_profile'):
                operations = profile_generator.reconcile(profile_snapshot, additions, messages, request_id)
                archive.reconcile_profile(
                    user_id, operations, conversation_id, covered + 1, end_sequence,
                    expected_version=profile_snapshot.version if profile_snapshot else 0,
                    source_event_at=max((item.get('created_at', '') for item in messages
                                         if item['role'] == 'user'), default=''))
            elif any(additions.values()):
                archive.update_profile(user_id, additions, conversation_id, end_sequence)
        except (ArchiveUnavailable, ProfileGenerationError, ProfileVersionConflict):
            # Profile is independent derived data. A failed extraction must not
            # invalidate the confirmed summaries or prevent Redis publication.
            logger.warning('Inspection profile maintenance unavailable; summaries remain valid')
        except Exception:
            logger.error('Inspection profile maintenance failed; summaries remain valid')
    return bool(archived)


def maintain_conversation(session_factory, user_id, conversation_id, store, archive,
                          generator=None, profile_generator=None):
    """FastAPI background entry point; never raises into a completed response."""
    if not archive.enabled:
        return
    key = (str(user_id), conversation_id)
    with _active_guard:
        if key in _active:
            return
        _active.add(key)
    supplied_generator = generator is not None
    generator = generator or SummaryGenerator(store.settings.summary_target_chars)
    # Existing focused tests provide their own summary generator and should not
    # accidentally reach a real model. Production background calls provide none.
    if profile_generator is None and not supplied_generator:
        profile_generator = ProfileGenerator()
    db = None
    try:
        db = session_factory()
        repo = ConversationRepository(db, user_id)
        changed = False
        for _ in range(store.settings.maintenance_rounds):
            if not _archive_batch(repo, archive, store.settings, user_id, conversation_id,
                                  generator, profile_generator):
                break
            changed = True
        if not changed:
            return
        # Chroma is authoritative for derived coverage. Only after it confirms
        # archive success do we take the short Redis lock and publish a trimmed
        # snapshot at the newest SQL sequence.
        memory = InspectionMemoryManager(repo, store, archive)
        with memory.session(user_id, conversation_id):
            if memory.lease is None:
                return
            row = repo.owned(conversation_id)
            memory._restore(conversation_id)
            memory._publish(row.message_count)
    except (ArchiveUnavailable, MemoryUnavailable, SummaryGenerationError):
        logger.warning('Inspection summary maintenance unavailable; original MySQL messages were retained')
    except Exception:
        logger.error('Inspection summary maintenance failed; original MySQL messages were retained')
    finally:
        if db is not None:
            db.close()
        with _active_guard:
            _active.discard(key)
