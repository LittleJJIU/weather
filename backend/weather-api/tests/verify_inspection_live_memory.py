"""Opt-in memory recovery on this run's dedicated browser test conversation.

Never expires arbitrary user keys. Requires the private credentials manifest
created by verify_inspection_business.py and an explicit browser gate file.
"""
import argparse
import json
import time
from pathlib import Path

from app.core.database import SessionLocal
from app.models.inspection import InspectionConversation, InspectionMessage
from app.models.models import User
from app.services.inspection_agent.memory.conversations import ConversationRepository
from app.services.inspection_agent.memory import InspectionMemoryManager, get_memory_store, memory_keys
from app.services.inspection_agent.memory.chroma_memory import get_archive_store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--credentials', type=Path, required=True)
    parser.add_argument('--gate', type=Path, required=True)
    parser.add_argument('--seed-pagination', action='store_true', help='append clearly labelled synthetic pagination fixture turns')
    args = parser.parse_args()
    if not args.run: return 2
    if args.gate.exists() or args.gate.with_name(args.gate.name + '.done').exists():
        print('未执行：每次运行请使用新的 gate 文件路径，避免复用旧验收回执。')
        return 2
    ok = False
    try:
        assert args.credentials.stat().st_mode & 0o077 == 0
        account = json.loads(args.credentials.read_text())['accounts'][0]
        assert account['username'].startswith('inspection_e2e_')
        deadline = time.monotonic() + 120
        while not args.gate.exists() and time.monotonic() < deadline:
            time.sleep(.2)
        cid = json.loads(args.gate.read_text())['conversationId']
        archive, store = get_archive_store(), get_memory_store()
        while time.monotonic() < deadline:
            with SessionLocal() as db:
                owner = db.query(User).filter_by(id=account['id'], username=account['username'], role='user').one()
                row = ConversationRepository(db, owner.id).owned(cid)
                assert row.message_count == 16
                keys = memory_keys(owner.id, cid)
                raw = store.client.get(keys['state'])
                if not raw or json.loads(raw)['summary']['covered_sequence'] < 8:
                    time.sleep(.3); continue
                assert row.active_request_id is None and store.client.get(keys['lock']) is None
                checkpoint = archive.latest_checkpoint(owner.id, cid)
                assert checkpoint and checkpoint.end_sequence >= 8
                count = db.query(InspectionMessage).filter_by(conversation_id=cid).count()
                print('PASS: real MySQL messages=', count, 'Chroma covered_sequence=', checkpoint.end_sequence, flush=True)
                for name in ('state', 'summary', 'messages', 'version'):
                    store.client.pexpire(keys[name], 1)  # Only this dedicated test user's keys.
                time.sleep(.03)
                assert store.client.get(keys['summary']) is None
                manager = InspectionMemoryManager(ConversationRepository(db, owner.id), store, archive)
                with manager.session(owner.id, cid):
                    context = manager.get_context(owner.id, cid, '危险的呢')
                assert manager.covered_sequence == checkpoint.end_sequence
                assert manager.summary == checkpoint.summary
                assert context.query_resolution.time_range == {'days': 3}
                assert context.query_resolution.alarm_type == 'DANGER'
                assert sum(getattr(item, 'kind', '') == 'recent' for item in context) <= 8
                assert len(context.relevant_history) <= 3
                assert db.query(InspectionMessage).filter_by(conversation_id=cid).count() == count
                print('PASS: scoped TTL recovery uses Chroma checkpoint + SQL tail; Python days=3/type=DANGER preserved', flush=True)
                profile = archive.profile(owner.id)
                assert profile and any(profile.data.values())
                print('PASS: real active profile available; recent<=8 and historical<=3; SQL originals unchanged', flush=True)
                other = json.loads(args.credentials.read_text())['accounts'][1]['id']
                assert not archive.search(other, cid, '阶段七独立验收巡检项目')
                print('PASS: real Chroma semantic search isolates the other test user', flush=True)
                expected = count
                if args.seed_pagination:
                    from uuid import uuid4
                    repo = ConversationRepository(db, owner.id)
                    for index in range(20):
                        rid = uuid4().hex
                        turn, _ = repo.reserve(cid, rid, '合成分页夹具问题 ' + str(index))
                        repo.complete(cid, turn, {'message': '合成分页夹具回答 ' + str(index),
                            'model': 'synthetic-pagination-fixture', 'requestId': rid, 'conversationId': cid})
                    expected += 40
                    print('PASS: appended 40 labelled SQL pagination fixture messages (no LLM execution claimed)', flush=True)
                ok = True
                args.gate.with_name(args.gate.name + '.done').write_text(json.dumps({'ok': True, 'expectedMessages': expected}))
                return 0
        raise RuntimeError('Summary checkpoint not ready before deadline')
    except Exception as failure:
        print('Memory acceptance incomplete:', type(failure).__name__, flush=True)
        return 1
    finally:
        if not ok:
            args.gate.with_name(args.gate.name + '.done').write_text(json.dumps({'ok': False}))


if __name__ == '__main__':
    raise SystemExit(main())
