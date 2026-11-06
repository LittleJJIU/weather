"""Real redis-py command/Lua surface in memory, never developer Redis data."""
import fakeredis
from dataclasses import dataclass
from datetime import datetime, timezone

from app.services.inspection_agent.memory import InspectionRedisStore
from app.services.inspection_agent.memory.config import MemorySettings
from app.services.inspection_agent.memory.chroma_memory import ArchiveUnavailable, SummaryCheckpoint
from app.services.inspection_agent.memory.chroma_memory import InspectionChromaArchive, UserProfile


def make_memory_store(**settings):
    return InspectionRedisStore(fakeredis.FakeRedis(decode_responses=True), MemorySettings(**settings))


class FakeArchive:
    enabled = True

    def __init__(self):
        self.episodes = {}
        self.checkpoints = {}
        self.fail_store = False
        self.deleted = []
        self.profiles = {}
        self.search_results = {}

    def latest_checkpoint(self, user_id, conversation_id):
        values = [value for (owner, conversation, _), value in self.checkpoints.items()
                  if owner == str(user_id) and conversation == conversation_id]
        return max(values, key=lambda item: item.version, default=None)

    def checkpoint(self, user_id, conversation_id, version, _end_sequence=None):
        return self.checkpoints.get((str(user_id), conversation_id, version))

    def store(self, user_id, conversation_id, start_sequence, end_sequence,
              version, incremental_summary, cumulative_summary, created_at=None):
        if self.fail_store:
            raise ArchiveUnavailable()
        current = self.latest_checkpoint(user_id, conversation_id)
        if current and current.version > version:
            return False
        created_at = created_at or datetime.now(timezone.utc).isoformat()
        self.episodes[(str(user_id), conversation_id, start_sequence, end_sequence, version)] = incremental_summary
        self.checkpoints[(str(user_id), conversation_id, version)] = SummaryCheckpoint(
            cumulative_summary, version, 1, end_sequence, created_at)
        return True

    def delete_conversation(self, user_id, conversation_id):
        owner = str(user_id)
        self.episodes = {key: value for key, value in self.episodes.items()
                         if key[:2] != (owner, conversation_id)}
        self.checkpoints = {key: value for key, value in self.checkpoints.items()
                            if key[:2] != (owner, conversation_id)}
        self.deleted.append((owner, conversation_id))

    normalize_profile = staticmethod(InspectionChromaArchive.normalize_profile)

    def search(self, user_id, conversation_id, _query, **_kwargs):
        return list(self.search_results.get((str(user_id), conversation_id), []))

    def profile(self, user_id):
        return self.profiles.get(str(user_id))

    def update_profile(self, user_id, additions, source_conversation_id='', source_end_sequence=0):
        owner = str(user_id)
        current = self.profiles.get(owner)
        merged = {key: list(current.data[key]) if current else []
                  for key in ('preferences', 'project_context', 'long_term_needs')}
        for key, values in InspectionChromaArchive.normalize_profile(additions).items():
            for value in values:
                if value not in merged[key]:
                    merged[key].append(value)
        version = (current.version if current else 0) + 1
        record = UserProfile(merged, version, datetime.now(timezone.utc).isoformat(),
                             source_conversation_id, source_end_sequence)
        self.profiles[owner] = record
        return record

    def delete_profile(self, user_id):
        self.profiles.pop(str(user_id), None)
