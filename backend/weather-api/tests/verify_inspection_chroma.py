"""Opt-in real embedded ChromaDB archive verification.

Uses a temporary directory and deterministic test embeddings. It never opens,
queries or deletes the configured business Chroma path.
"""
import argparse
import tempfile
import multiprocessing
from pathlib import Path

import chromadb
from chromadb.config import Settings
from dotenv import load_dotenv

from app.services.inspection_agent.memory.chroma_memory import InspectionChromaArchive, ProfileVersionConflict


class TestEmbedding:
    def __call__(self, input):
        return [[float(len(text) % 7), float(sum(map(ord, text)) % 11), 1.0] for text in input]


def profile_race_worker(folder, index, barrier, outcomes):
    try:
        client = chromadb.PersistentClient(path=folder, settings=Settings(anonymized_telemetry=False))
        archive = InspectionChromaArchive(client=client, embedding_function=TestEmbedding())
        snapshot = archive.profile_state(303)
        barrier.wait(timeout=15)
        archive.update_profile(303, {'preferences': ['并发偏好' + str(index)]},
                               expected_version=snapshot.version)
        outcomes.put('committed')
    except ProfileVersionConflict:
        outcomes.put('conflict')
    except Exception:
        outcomes.put('error')


def verify_profile_race():
    with tempfile.TemporaryDirectory(prefix='inspection-profile-race-') as folder:
        archive = InspectionChromaArchive(client=chromadb.PersistentClient(
            path=folder, settings=Settings(anonymized_telemetry=False)), embedding_function=TestEmbedding())
        archive.update_profile(303, {'preferences': ['初始偏好']})
        ctx = multiprocessing.get_context('spawn')
        barrier, outcomes = ctx.Barrier(2), ctx.Queue()
        workers = [ctx.Process(target=profile_race_worker, args=(folder, index, barrier, outcomes))
                   for index in range(2)]
        for worker in workers:
            worker.start()
        result = [outcomes.get(timeout=30) for _ in workers]
        for worker in workers:
            worker.join(timeout=5)
            assert worker.exitcode == 0
        assert sorted(result) == ['committed', 'conflict'], result
        current = archive.profile(303)
        assert current.version == 2 and len(current.data['preferences']) == 2
        # A caller can reread and retry its merge without losing either update.
        final = archive.update_profile(303, {'preferences': ['并发偏好0', '并发偏好1']})
        assert final.version == 3 and len(final.data['preferences']) == 3
    print('PASS: independent Chroma processes serialize profile writes and reject stale revision')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='run against a temporary embedded ChromaDB')
    parser.add_argument('--real-embedding', action='store_true',
                        help='use configured local Chinese embedding instead of deterministic test vectors')
    parser.add_argument('--profile-race', action='store_true', help='also test independent profile writer processes')
    args = parser.parse_args()
    if not args.run:
        print('未执行：添加 --run 才会创建临时 ChromaDB。')
        return 2
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    with tempfile.TemporaryDirectory(prefix='inspection-chroma-verify-') as folder:
        client = chromadb.PersistentClient(
            path=folder, settings=Settings(anonymized_telemetry=False))
        archive = InspectionChromaArchive(
            client=client, embedding_function=None if args.real_embedding else TestEmbedding())
        assert archive.store(101, 'conversation-a', 1, 8, 8, '第一段摘要', '第一版累积摘要')
        assert archive.store(101, 'conversation-a', 9, 16, 16, '第二段摘要', '第二版累积摘要')
        assert archive.store(101, 'conversation-b', 1, 8, 8, '同一用户另一会话', '跨会话摘要')
        assert archive.store(202, 'conversation-a', 1, 8, 8, '另一用户片段', '另一用户摘要')
        assert archive.latest_checkpoint(101, 'conversation-a').summary == '第二版累积摘要'
        assert archive.checkpoint(101, 'conversation-a', 8, 8).summary == '第一版累积摘要'
        assert archive.store(101, 'conversation-a', 1, 8, 8, '过期片段', '过期摘要') is False
        hits = archive.search(101, 'conversation-a', '第二段', max_distance=2)
        assert hits and all(item.conversation_id in {'conversation-a', 'conversation-b'} for item in hits)
        assert all('另一用户' not in item.text for item in hits)
        profile = archive.update_profile(101, {
            'preferences': ['偏好中文报告'], 'project_context': ['北桥项目'],
            'long_term_needs': ['每周查看趋势']}, 'conversation-a', 16)
        assert profile.version == 1 and archive.profile(202) is None
        archive.delete_conversation(101, 'conversation-a')
        assert archive.latest_checkpoint(101, 'conversation-a') is None
        assert archive.latest_checkpoint(202, 'conversation-a').summary == '另一用户摘要'
        assert archive.profile(101).data['preferences'] == ['偏好中文报告']
        archive.delete_profile(101)
        assert archive.profile(101) is None
    print('PASS: real Chroma archive/search/profile/checkpoint/version/user isolation/delete'
          + (' with local Chinese embedding' if args.real_embedding else ''))
    if args.profile_race:
        verify_profile_race()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
