"""Inspection summary archives in ChromaDB.

Chroma is disposable derived data. MySQL remains the only source of original
messages. Collection access is user-scoped and checkpoints are append-only,
versioned by the highest covered SQL message sequence.
"""
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from functools import wraps
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path


logger = logging.getLogger(__name__)
EPISODIC_COLLECTION = 'inspection_episodic'
CHECKPOINT_COLLECTION = 'inspection_summary_checkpoints'
PROFILE_COLLECTION = 'inspection_user_profiles'
PROFILE_FIELDS = ('preferences', 'project_context', 'long_term_needs')


class ArchiveUnavailable(Exception):
    """Sanitized failure boundary for optional derived memory."""


class ProfileVersionConflict(Exception):
    """A caller tried to commit reconciliation against an older profile."""


def serialized_profile(method):
    @wraps(method)
    def wrapped(self, user_id, *args, **kwargs):
        with self.profile_guard(user_id):
            return method(self, user_id, *args, **kwargs)
    return wrapped


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def archive_id(kind, user_id, conversation_id, start_sequence, end_sequence, version):
    value = [kind, str(user_id), conversation_id, start_sequence, end_sequence, version]
    return kind + '-' + hashlib.sha256(_encoded(value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class SummaryCheckpoint:
    summary: str
    version: int
    start_sequence: int
    end_sequence: int
    created_at: str


@dataclass(frozen=True)
class EpisodicHit:
    text: str
    conversation_id: str
    start_sequence: int
    end_sequence: int
    version: int
    distance: float


@dataclass(frozen=True)
class UserProfile:
    data: dict
    version: int
    updated_at: str
    source_conversation_id: str
    source_end_sequence: int
    entries: tuple = ()
    generation: int = 1
    deleted: bool = False
    source_watermarks: dict = None
    last_source_at: str = ''
    manual_updated_at: str = ''


class DisabledArchive:
    enabled = False

    def latest_checkpoint(self, *_):
        return None

    def checkpoint(self, *_):
        return None

    def store(self, *_args, **_kwargs):
        raise ArchiveUnavailable()

    def delete_conversation(self, *_):
        return None

    def search(self, *_args, **_kwargs):
        return []

    def profile(self, *_):
        return None

    def update_profile(self, *_args, **_kwargs):
        raise ArchiveUnavailable()

    def delete_profile(self, *_):
        return None


class ChineseEmbeddingFunction:
    """Local-only Chinese sentence embedding; never calls an external API."""
    def __init__(self, model_name=None, device=None):
        self.model_name = model_name or os.getenv('INSPECTION_EMBEDDING_MODEL', 'BAAI/bge-small-zh-v1.5')
        self.device = device or os.getenv('INSPECTION_EMBEDDING_DEVICE', 'cpu')
        self.local_only = os.getenv('INSPECTION_EMBEDDING_LOCAL_ONLY', 'true').lower() == 'true'
        self.model = None
        self._load_lock = threading.Lock()

    def _load(self):
        if self.model is not None:
            return
        with self._load_lock:
            if self.model is not None:
                return
            try:
                from sentence_transformers import SentenceTransformer
                model_name = self.model_name
                model_path = Path(model_name).expanduser()
                if self.local_only and not model_path.exists():
                    # sentence-transformers 2.7 has no local_files_only constructor
                    # argument. Resolve strictly from the HF cache before loading.
                    from huggingface_hub import snapshot_download
                    model_name = snapshot_download(model_name, local_files_only=True)
                elif model_path.exists():
                    model_name = str(model_path)
                self.model = SentenceTransformer(model_name, device=self.device)
            except Exception:
                raise ArchiveUnavailable() from None

    def __call__(self, input):
        try:
            self._load()
            return self.model.encode(list(input), normalize_embeddings=True).tolist()
        except Exception:
            raise ArchiveUnavailable() from None


def default_persist_path():
    """Resolve the historical weather-api-relative Chroma directory."""
    path = Path(os.getenv('INSPECTION_CHROMA_PATH', './data/inspection-chroma')).expanduser()
    if not path.is_absolute():
        # This module moved one directory deeper; parents[4] is the same
        # weather-api root that parents[3] identified before the move.
        path = Path(__file__).resolve().parents[4] / path
    return path.resolve()


class InspectionChromaArchive:
    enabled = True

    def __init__(self, client=None, embedding_function=None):
        try:
            if client is None:
                import chromadb
                from chromadb.config import Settings
                path = default_persist_path()
                path.mkdir(parents=True, exist_ok=True)
                client = chromadb.PersistentClient(
                    path=str(path), settings=Settings(anonymized_telemetry=False))
            self.client = client
            settings = client.get_settings() if hasattr(client, 'get_settings') else None
            root = getattr(settings, 'persist_directory', None)
            self.profile_lock_path = (Path(root).resolve() if root else
                Path(tempfile.gettempdir()) / ('inspection-test-locks-' + str(id(client)))) / '.profile-locks'
            self.profile_lock_path.mkdir(parents=True, exist_ok=True)
            self.embedding_function = embedding_function or ChineseEmbeddingFunction()
            self._episodic = None
            self._checkpoints = None
            self._profiles = None
        except Exception:
            raise ArchiveUnavailable() from None

    def _collection(self, name):
        attributes = {
            EPISODIC_COLLECTION: '_episodic',
            CHECKPOINT_COLLECTION: '_checkpoints',
            PROFILE_COLLECTION: '_profiles',
        }
        if name not in attributes:
            raise ArchiveUnavailable()
        attribute = attributes[name]
        collection = getattr(self, attribute)
        if collection is None:
            try:
                collection = self.client.get_or_create_collection(
                    name=name, metadata={'hnsw:space': 'cosine'},
                    embedding_function=self.embedding_function)
                setattr(self, attribute, collection)
            except Exception:
                raise ArchiveUnavailable() from None
        return collection

    @contextmanager
    def profile_guard(self, user_id):
        # Embedded Chroma and the OS lock share the same persistent directory.
        # flock has no lease expiry: paused workers cannot write after a new
        # owner acquires the lock. All profile writes use this path.
        import fcntl
        deadline = time.monotonic() + 5
        with (self.profile_lock_path / (self._profile_id(user_id) + '.lock')).open('a') as handle:
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise ArchiveUnavailable() from None
                    time.sleep(0.01)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    @staticmethod
    def _where(user_id, conversation_id):
        return {'$and': [
            {'user_id': {'$eq': str(user_id)}},
            {'conversation_id': {'$eq': conversation_id}},
        ]}

    @staticmethod
    def _where_user(user_id):
        return {'user_id': {'$eq': str(user_id)}}

    @staticmethod
    def _parse_checkpoint(result, expected_user, expected_conversation, expected_version=None):
        documents = result.get('documents') or []
        metadatas = result.get('metadatas') or []
        candidates = []
        for document, metadata in zip(documents, metadatas):
            try:
                valid = (isinstance(document, str) and document.strip()
                         and metadata['user_id'] == str(expected_user)
                         and metadata['conversation_id'] == expected_conversation
                         and metadata['kind'] == 'checkpoint'
                         and type(metadata['version']) is int
                         and type(metadata['start_sequence']) is int
                         and type(metadata['end_sequence']) is int
                         and metadata['start_sequence'] == 1
                         and metadata['end_sequence'] >= 2
                         and metadata['end_sequence'] % 2 == 0
                         and isinstance(metadata['created_at'], str))
                if valid and (expected_version is None or metadata['version'] == expected_version):
                    candidates.append(SummaryCheckpoint(
                        document, metadata['version'], metadata['start_sequence'],
                        metadata['end_sequence'], metadata['created_at']))
            except (KeyError, TypeError):
                continue
        return max(candidates, key=lambda item: (item.version, item.end_sequence), default=None)

    def latest_checkpoint(self, user_id, conversation_id):
        try:
            result = self._collection(CHECKPOINT_COLLECTION).get(
                where=self._where(user_id, conversation_id), include=['documents', 'metadatas'])
            return self._parse_checkpoint(result, user_id, conversation_id)
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None

    def checkpoint(self, user_id, conversation_id, version, end_sequence):
        ident = archive_id('checkpoint', user_id, conversation_id, 1, end_sequence, version)
        try:
            result = self._collection(CHECKPOINT_COLLECTION).get(
                ids=[ident], include=['documents', 'metadatas'])
            return self._parse_checkpoint(result, user_id, conversation_id, version)
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None

    def store(self, user_id, conversation_id, start_sequence, end_sequence,
              version, incremental_summary, cumulative_summary, created_at=None):
        if (type(start_sequence) is not int or type(end_sequence) is not int
                or start_sequence < 1 or start_sequence % 2 != 1
                or end_sequence < start_sequence or end_sequence % 2
                or version != end_sequence or not incremental_summary.strip()
                or not cumulative_summary.strip()):
            raise ValueError('Invalid Inspection archive record')
        current = self.latest_checkpoint(user_id, conversation_id)
        if current is not None and current.version > version:
            return False
        if current is not None and current.version == version:
            exact = self.checkpoint(user_id, conversation_id, version, end_sequence)
            if exact is None or exact.summary != cumulative_summary:
                raise ArchiveUnavailable()
            return True
        created_at = created_at or datetime.now(timezone.utc).isoformat()
        episode_id = archive_id('episode', user_id, conversation_id, start_sequence, end_sequence, version)
        checkpoint_id = archive_id('checkpoint', user_id, conversation_id, 1, end_sequence, version)
        common = {'user_id': str(user_id), 'conversation_id': conversation_id,
                  'version': version, 'created_at': created_at}
        try:
            # Deterministic IDs make a retry idempotent. Checkpoint is written
            # second: Redis is never trimmed if either durable archive write fails.
            self._collection(EPISODIC_COLLECTION).upsert(
                ids=[episode_id], documents=[incremental_summary], metadatas=[{
                    **common, 'kind': 'episode', 'start_sequence': start_sequence,
                    'end_sequence': end_sequence,
                }])
            self._collection(CHECKPOINT_COLLECTION).upsert(
                ids=[checkpoint_id], documents=[cumulative_summary], metadatas=[{
                    **common, 'kind': 'checkpoint', 'start_sequence': 1,
                    'end_sequence': end_sequence,
                }])
            return True
        except Exception:
            raise ArchiveUnavailable() from None

    def delete_conversation(self, user_id, conversation_id):
        where = self._where(user_id, conversation_id)
        try:
            self._collection(EPISODIC_COLLECTION).delete(where=where)
            self._collection(CHECKPOINT_COLLECTION).delete(where=where)
        except Exception:
            raise ArchiveUnavailable() from None

    @staticmethod
    def _normalized_text(value):
        return re.sub(r'[\W_]+', '', value or '', flags=re.UNICODE).lower()

    @classmethod
    def _duplicates(cls, left, right):
        left, right = cls._normalized_text(left), cls._normalized_text(right)
        if not left or not right:
            return False
        shorter, longer = sorted((left, right), key=len)
        if len(shorter) >= 20 and shorter in longer:
            return True
        return SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.82

    @staticmethod
    def _rows(result):
        ids = result.get('ids') or []
        documents = result.get('documents') or []
        metadatas = result.get('metadatas') or []
        distances = result.get('distances') or []
        if ids and isinstance(ids[0], list):
            ids = ids[0]
        if documents and isinstance(documents[0], list):
            documents = documents[0]
        if metadatas and isinstance(metadatas[0], list):
            metadatas = metadatas[0]
        if distances and isinstance(distances[0], list):
            distances = distances[0]
        return zip(ids, documents, metadatas, distances or [0.0] * len(ids))

    def _query_episodes(self, query, user_id, conversation_id, limit):
        collection = self._collection(EPISODIC_COLLECTION)
        count = collection.count()
        if count < 1:
            return []
        where = self._where(user_id, conversation_id) if conversation_id else self._where_user(user_id)
        result = collection.query(
            query_texts=[query], n_results=min(limit, count), where=where,
            include=['documents', 'metadatas', 'distances'])
        rows = []
        for ident, document, metadata, distance in self._rows(result):
            try:
                valid = (isinstance(ident, str) and isinstance(document, str) and document.strip()
                         and metadata['kind'] == 'episode'
                         and metadata['user_id'] == str(user_id)
                         and (conversation_id is None or metadata['conversation_id'] == conversation_id)
                         and isinstance(metadata['conversation_id'], str)
                         and type(metadata['start_sequence']) is int
                         and type(metadata['end_sequence']) is int
                         and type(metadata['version']) is int
                         and isinstance(distance, (int, float)))
                if valid:
                    rows.append((ident, EpisodicHit(
                        document.strip(), metadata['conversation_id'], metadata['start_sequence'],
                        metadata['end_sequence'], metadata['version'], float(distance))))
            except (KeyError, TypeError, ValueError):
                continue
        return rows

    def search(self, user_id, conversation_id, query, candidate_limit=5, result_limit=3,
               max_distance=0.65, exclude_texts=()):
        """Return isolated, attributable episodic summaries for model context."""
        query = (query or '').strip()
        if (not query or candidate_limit != 5 or not 1 <= result_limit <= 3
                or not 0 < max_distance <= 2):
            return []
        try:
            current = self._query_episodes(query, user_id, conversation_id, candidate_limit)
            rows = list(current)
            # Current-conversation results have strict priority. Only supplement
            # from this same user when fewer than three relevant rows survive.
            current_relevant = [row for row in current if row[1].distance <= max_distance]
            if len(current_relevant) < result_limit:
                rows.extend(self._query_episodes(query, user_id, None, candidate_limit))
            selected, seen_ids = [], set()
            for ident, hit in rows:
                if ident in seen_ids or hit.distance > max_distance:
                    continue
                seen_ids.add(ident)
                if any(self._duplicates(hit.text, value) for value in exclude_texts if value):
                    continue
                if any(self._duplicates(hit.text, value.text) for value in selected):
                    continue
                selected.append(hit)
                if len(selected) >= min(candidate_limit, result_limit):
                    break
            return selected
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None

    @staticmethod
    def _profile_id(user_id):
        return 'profile-' + hashlib.sha256(_encoded(['profile', str(user_id)]).encode('utf-8')).hexdigest()

    @staticmethod
    def normalize_profile(value):
        if not isinstance(value, dict) or any(key not in PROFILE_FIELDS for key in value):
            return {key: [] for key in PROFILE_FIELDS}
        blocked = re.compile(
            r'(?i)(password|passwd|api[ _-]?key|token|access[ _-]?token|refresh[ _-]?token|bearer|jwt|secret|'
            r'密码|口令|令牌|密钥)|(?:eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}\.)|(?:sk-[A-Za-z0-9_-]{12,})')
        amount = r'[零〇一二两三四五六七八九十百千万\d]+'
        transient_alarm = re.compile(
            rf'(?:{amount}\s*(?:条|个|起).{{0,10}}(?:告警|裂缝))|'
            rf'(?:(?:告警|裂缝).{{0,14}}{amount}\s*(?:条|个|起))|'
            r'(?:(?:当前|目前|实时|最近|今天|本周).{0,20}(?:告警|裂缝).{0,10}(?:没有|无|为零))')
        result = {}
        for key in PROFILE_FIELDS:
            entries, seen = [], set()
            source = value.get(key, [])
            if not isinstance(source, list):
                source = []
            for item in source:
                if not isinstance(item, str):
                    continue
                item = ' '.join(item.split()).strip()
                normalized = item.casefold()
                if (not 2 <= len(item) <= 160 or normalized in seen
                        or blocked.search(item) or transient_alarm.search(item)):
                    continue
                seen.add(normalized)
                entries.append(item)
                if len(entries) == 20:
                    break
            result[key] = entries
        return result

    @classmethod
    def _entry_id(cls, user_id, category, content):
        canonical = cls._normalized_text(content)
        return 'entry-' + hashlib.sha256(
            _encoded([str(user_id), category, canonical]).encode('utf-8')).hexdigest()

    @classmethod
    def _legacy_entries(cls, user_id, data, metadata):
        now = metadata.get('updated_at') or datetime.now(timezone.utc).isoformat()
        entries = []
        for category, values in cls.normalize_profile(data).items():
            for content in values:
                entries.append({
                    'id': cls._entry_id(user_id, category, content), 'category': category,
                    'content': content, 'status': 'active', 'created_at': now,
                    'updated_at': now,
                    'source_conversation_id': metadata.get('source_conversation_id', ''),
                    'source_start_sequence': 0,
                    'source_end_sequence': metadata.get('source_end_sequence', 0),
                    'superseded_by': None,
                })
        return entries

    @classmethod
    def _valid_entries(cls, user_id, values):
        result = []
        if not isinstance(values, list):
            return result
        for value in values:
            try:
                content = cls.normalize_profile({
                    value['category']: [value['content']]})[value['category']]
                valid = (value['category'] in PROFILE_FIELDS and len(content) == 1
                         and value['status'] in {'active', 'superseded', 'uncertain'}
                         and isinstance(value['id'], str) and value['id']
                         and isinstance(value['created_at'], str)
                         and isinstance(value['updated_at'], str)
                         and isinstance(value['source_conversation_id'], str)
                         and type(value['source_start_sequence']) is int
                         and type(value['source_end_sequence']) is int
                         and (value.get('superseded_by') is None
                              or isinstance(value.get('superseded_by'), str)))
                if valid:
                    result.append({**value, 'content': content[0]})
            except (KeyError, TypeError):
                continue
        return result

    def _profile_state(self, user_id):
        result = self._collection(PROFILE_COLLECTION).get(
            ids=[self._profile_id(user_id)], include=['documents', 'metadatas'])
        documents, metadatas = result.get('documents') or [], result.get('metadatas') or []
        if len(documents) != 1 or len(metadatas) != 1:
            return None
        metadata = metadatas[0]
        if (metadata.get('kind') != 'profile' or metadata.get('user_id') != str(user_id)
                or type(metadata.get('version')) is not int or metadata['version'] < 1
                or not isinstance(metadata.get('updated_at'), str)):
            raise ArchiveUnavailable()
        raw = json.loads(documents[0])
        if isinstance(raw, dict) and raw.get('schema') == 2:
            entries = self._valid_entries(user_id, raw.get('entries'))
            if not isinstance(raw.get('entries'), list) or len(entries) != len(raw['entries']):
                raise ArchiveUnavailable()
            watermarks = raw.get('source_watermarks') or {}
            if (not isinstance(watermarks, dict)
                    or any(not isinstance(key, str) or type(value) is not int or value < 0
                           for key, value in watermarks.items())):
                raise ArchiveUnavailable()
            generation = raw.get('generation', 1)
            deleted = raw.get('deleted', False)
            if type(generation) is not int or generation < 1 or type(deleted) is not bool:
                raise ArchiveUnavailable()
        else:
            # Schema v1 was the public three-array object. It remains readable
            # and is converted to entries on the next locked mutation.
            entries = self._legacy_entries(user_id, raw, metadata)
            watermarks, generation, deleted = {}, 1, False
        active = {key: [] for key in PROFILE_FIELDS}
        if not deleted:
            for entry in entries:
                if entry['status'] == 'active':
                    active[entry['category']].append(entry['content'])
        return UserProfile(
            active, metadata['version'], metadata['updated_at'],
            metadata.get('source_conversation_id', ''),
            metadata.get('source_end_sequence', 0), tuple(entries), generation,
            deleted, dict(watermarks), raw.get('last_source_at', '') if isinstance(raw, dict) else '',
            raw.get('manual_updated_at', '') if isinstance(raw, dict) else '')

    @serialized_profile
    def profile(self, user_id):
        try:
            state = self._profile_state(user_id)
            return None if state is not None and state.deleted else state
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None

    @serialized_profile
    def profile_state(self, user_id):
        try:
            return self._profile_state(user_id)
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None

    def _write_profile(self, user_id, entries, version, generation, watermarks,
                       source_conversation_id, source_start_sequence, source_end_sequence,
                       deleted=False, last_source_at='', manual_updated_at=''):
        updated_at = datetime.now(timezone.utc).isoformat()
        document = {
            'schema': 2, 'generation': generation, 'deleted': deleted,
            'entries': entries, 'source_watermarks': watermarks,
            'last_source_at': last_source_at, 'manual_updated_at': manual_updated_at,
        }
        metadata = {
            'kind': 'profile', 'user_id': str(user_id), 'version': version,
            'schema': 2, 'deleted': deleted, 'generation': generation,
            'updated_at': updated_at,
            'source_conversation_id': source_conversation_id or '',
            'source_start_sequence': int(source_start_sequence),
            'source_end_sequence': int(source_end_sequence),
        }
        self._collection(PROFILE_COLLECTION).upsert(
            ids=[self._profile_id(user_id)],
            documents=[json.dumps(document, ensure_ascii=False, separators=(',', ':'))],
            metadatas=[metadata])
        active = {key: [] for key in PROFILE_FIELDS}
        if not deleted:
            for entry in entries:
                if entry['status'] == 'active':
                    active[entry['category']].append(entry['content'])
        return UserProfile(active, version, updated_at, source_conversation_id or '',
                           int(source_end_sequence), tuple(entries), generation, deleted,
                           dict(watermarks), last_source_at, manual_updated_at)

    @serialized_profile
    def reconcile_profile(self, user_id, operations, source_conversation_id,
                          source_start_sequence, source_end_sequence,
                          expected_version=None, allow_recreate=False, source_event_at=''):
        """Serialize read/check/write across local embedded Chroma workers."""
        try:
            current = self._profile_state(user_id)
            actual_version = current.version if current else 0
            if expected_version is not None and expected_version != actual_version:
                raise ProfileVersionConflict()
            if current and current.deleted and not allow_recreate:
                return None
            if (current and source_event_at and not allow_recreate
                    and source_event_at <= max(current.last_source_at, current.manual_updated_at)):
                return current
            watermarks = dict(current.source_watermarks or {}) if current else {}
            if (source_conversation_id and not allow_recreate
                    and source_end_sequence <= watermarks.get(source_conversation_id, 0)):
                return current
            generation = current.generation if current else 1
            entries = [dict(item) for item in (current.entries if current and not current.deleted else ())]
            by_id = {entry['id']: entry for entry in entries}
            now = datetime.now(timezone.utc).isoformat()
            changed = False
            for operation in operations if isinstance(operations, list) else []:
                if not isinstance(operation, dict):
                    continue
                action = operation.get('action')
                target = by_id.get(operation.get('target_id'))
                if action in {'KEEP', 'SKIP'}:
                    continue
                if action == 'SUPERSEDE':
                    if target and target['status'] == 'active':
                        target['status'], target['updated_at'] = 'superseded', now
                        target.update(status_source_conversation_id=source_conversation_id,
                                      status_source_start_sequence=int(source_start_sequence),
                                      status_source_end_sequence=int(source_end_sequence))
                        changed = True
                    continue
                if action not in {'ADD', 'UPDATE'}:
                    continue
                category = operation.get('category') or (target and target['category'])
                normalized = self.normalize_profile({category: [operation.get('content')]})
                content = normalized.get(category, [])
                if not content:
                    continue
                content = content[0]
                active = [entry for entry in entries
                          if entry['category'] == category and entry['status'] == 'active']
                duplicate = next((entry for entry in active
                                  if self._duplicates(entry['content'], content)), None)
                if action == 'ADD' and duplicate:
                    continue
                if action == 'UPDATE' and duplicate:
                    if target and target['id'] != duplicate['id'] and target['status'] == 'active':
                        target.update(status='superseded', updated_at=now,
                                      superseded_by=duplicate['id'],
                                      status_source_conversation_id=source_conversation_id,
                                      status_source_start_sequence=int(source_start_sequence),
                                      status_source_end_sequence=int(source_end_sequence))
                        changed = True
                    continue
                if action == 'UPDATE' and (target is None or target['status'] != 'active'):
                    continue
                entry_id = self._entry_id(user_id, category, content)
                if entry_id in by_id and by_id[entry_id]['status'] == 'active':
                    continue
                if entry_id in by_id:
                    entry_id += '-v' + str(actual_version + 1)
                status = 'uncertain' if operation.get('status') == 'uncertain' else 'active'
                new_entry = {
                    'id': entry_id, 'category': category, 'content': content,
                    'status': status, 'created_at': now, 'updated_at': now,
                    'source_conversation_id': source_conversation_id or '',
                    'source_start_sequence': int(source_start_sequence),
                    'source_end_sequence': int(source_end_sequence),
                    'superseded_by': None,
                }
                if action == 'UPDATE':
                    if status == 'uncertain':
                        # Ambiguous new information never retires a known fact.
                        continue
                    target['status'], target['updated_at'] = 'superseded', now
                    target['superseded_by'] = entry_id
                    target.update(status_source_conversation_id=source_conversation_id,
                                  status_source_start_sequence=int(source_start_sequence),
                                  status_source_end_sequence=int(source_end_sequence))
                if status == 'active' and len(active) >= 20 and action != 'UPDATE':
                    continue
                entries.append(new_entry)
                by_id[entry_id] = new_entry
                changed = True
            if source_conversation_id:
                previous = watermarks.get(source_conversation_id, 0)
                watermarks[source_conversation_id] = max(previous, int(source_end_sequence))
                changed = changed or watermarks[source_conversation_id] != previous
            if not changed and current:
                return current
            # Bound inactive history while retaining all current facts.
            bounded = []
            for category in PROFILE_FIELDS:
                category_entries = [item for item in entries if item['category'] == category]
                active = [item for item in category_entries if item['status'] == 'active'][:20]
                inactive = sorted(
                    [item for item in category_entries if item['status'] != 'active'],
                    key=lambda item: item['updated_at'], reverse=True)[:20]
                bounded.extend(active + inactive)
            if current and current.deleted and allow_recreate:
                generation = current.generation + 1
                watermarks = {}
            return self._write_profile(
                user_id, bounded, actual_version + 1, generation, watermarks,
                source_conversation_id, source_start_sequence, source_end_sequence,
                last_source_at=max(current.last_source_at if current else '', source_event_at),
                manual_updated_at=(now if allow_recreate else
                                   (current.manual_updated_at if current else '')))
        except ProfileVersionConflict:
            raise
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None

    def update_profile(self, user_id, additions, source_conversation_id='',
                       source_end_sequence=0, expected_version=None):
        additions = self.normalize_profile(additions)
        operations = [
            {'action': 'ADD', 'category': category, 'content': content}
            for category in PROFILE_FIELDS for content in additions[category]]
        state = self.profile_state(user_id)
        expected_version = (state.version if state else 0) if expected_version is None else expected_version
        return self.reconcile_profile(
            user_id, operations, source_conversation_id, 0, source_end_sequence,
            expected_version, allow_recreate=True)

    @serialized_profile
    def delete_profile(self, user_id, expected_version=None):
        """Persist a tombstone so a late background task cannot resurrect data."""
        try:
            current = self._profile_state(user_id)
            actual_version = current.version if current else 0
            if expected_version is not None and expected_version != actual_version:
                raise ProfileVersionConflict()
            if current and current.deleted:
                return current
            generation = (current.generation if current else 0) + 1
            return self._write_profile(user_id, [], actual_version + 1, generation, {}, '', 0, 0, True)
        except ProfileVersionConflict:
            raise
        except ArchiveUnavailable:
            raise
        except Exception:
            raise ArchiveUnavailable() from None


@lru_cache(maxsize=1)
def get_archive_store():
    if os.getenv('INSPECTION_CHROMA_ENABLED', 'false').lower() != 'true':
        return DisabledArchive()
    try:
        return InspectionChromaArchive()
    except ArchiveUnavailable:
        logger.warning('Inspection Chroma unavailable; original MySQL messages remain authoritative')
        return DisabledArchive()
