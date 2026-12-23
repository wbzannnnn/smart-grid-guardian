import hashlib
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import storage
from security import hash_password, verify_password
from knowledge_base import KnowledgeBase
from ticket_service import parse_ticket_steps
from agent_engine import (AgentDebateSystem, _set_active_scada_context,
                          _clear_active_scada_context, _query_scada_status_impl)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'knowledge.db'
        self.kb = KnowledgeBase('', '', db_path=self.path)

    def test_fresh_database_search_and_stable_ranking(self):
        self.kb.add_docs([{'title': '验电', 'content': '接地前验明设备无电'},
                          {'title': '变压器油温', 'content': '监测变压器温度和油位'}])
        first = self.kb.search('变压器油温')
        self.assertEqual(first[0]['title'], '变压器油温')
        self.assertEqual(first, self.kb.search('变压器油温'))
        restarted = KnowledgeBase('', '', db_path=self.path)
        self.assertEqual(first, restarted.search('变压器油温'))
        self.assertEqual([], self.kb.search('zzzz'))

    def test_other_session_mutation_invalidates_index(self):
        other = KnowledgeBase('', '', db_path=self.path)
        doc_id = other.add_doc('其他', '断路器', '断路器检修')
        self.assertEqual(doc_id, self.kb.search('断路器')[0]['id'])
        other.delete_doc(doc_id)
        self.assertEqual([], self.kb.search('断路器'))

    def test_batch_invalid_item_rolls_back_entire_import(self):
        with self.assertRaises(ValueError):
            self.kb.add_docs([{'title': '有效规程', 'content': '内容'}, {'title': '无效'}])
        self.assertEqual(0, self.kb.get_stats()['total'])

    def test_embedding_failure_falls_back_without_repeated_requests(self):
        self.kb.add_doc('其他', '验电', '验电规范')
        self.kb.api_key = 'fake'
        self.kb._embedder = Mock()
        self.kb._embedder.embed_documents.side_effect = RuntimeError('unavailable')
        self.assertTrue(self.kb.search('验电', use_llm_embed=True))
        self.assertTrue(self.kb.search('验电', use_llm_embed=True))
        self.assertEqual(1, self.kb._embedder.embed_documents.call_count)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch_dir = patch.object(storage, '_APP_DB_DIR', self.tmp.name)
        self.patch_db = patch.object(storage, '_APP_DB', str(Path(self.tmp.name) / 'app.db'))
        self.patch_dir.start()
        self.patch_db.start()
        self.addCleanup(self.patch_dir.stop)
        self.addCleanup(self.patch_db.stop)
        storage._init_app_db()

    def test_legacy_login_upgrade_and_no_hash_exposure(self):
        conn = storage._get_app_db()
        with conn:
            conn.execute("UPDATE users SET password_hash=? WHERE username='admin'",
                         (hashlib.sha256(b'admin').hexdigest(),))
        conn.close()
        self.assertIsNone(storage.verify_user('admin', 'wrong'))
        user = storage.verify_user('admin', 'admin')
        self.assertNotIn('password_hash', user)
        conn = storage._get_app_db()
        try:
            saved = conn.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()[0]
        finally:
            conn.close()
        self.assertTrue(saved.startswith('pbkdf2_sha256$'))

    def test_audit_duplicate_does_not_replace_history(self):
        record = {'record_id': 'A-1', 'command': 'original command', 'decision': 'DENY'}
        storage.save_audit_record(record)
        with self.assertRaises(sqlite3.IntegrityError):
            storage.save_audit_record({**record, 'command': 'replacement'})
        self.assertEqual('original command', storage.get_audit_records()[0]['command'])

    def test_ticket_approval_permission_and_identity(self):
        ticket = {'ticket_no': 'T1', 'status': '草稿', 'created_at': '2026-01-01'}
        storage.save_operation_ticket(ticket)
        first_id = storage.get_operation_tickets()[0]['id']
        ticket['status'] = '待审核'
        storage.save_operation_ticket(ticket)
        ticket['status'] = '已批准'
        with self.assertRaises(PermissionError):
            storage.save_operation_ticket(ticket, actor='operator')
        storage.save_operation_ticket(ticket, actor='admin')
        saved = storage.get_operation_tickets()[0]
        self.assertEqual(first_id, saved['id'])
        self.assertEqual('2026-01-01', saved['created_at'])
        ticket['status'] = '已完成'
        with self.assertRaises(ValueError):
            storage.save_operation_ticket(ticket, actor='admin')

    def test_last_admin_protected(self):
        with self.assertRaises(ValueError):
            storage.delete_user(storage.verify_user('admin', 'admin')['id'])

    def test_parallel_writes(self):
        def save(i):
            storage.save_audit_record({'record_id': f'A-{i}', 'command': '测试指令', 'decision': 'DENY'})
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(save, range(12)))
        self.assertEqual(12, storage.get_audit_stats()['total'])

    def test_filter_applied_before_limit_and_pagination(self):
        for i in range(25):
            storage.save_audit_record({'record_id': f'P-{i}', 'command': '旧的目标' if i == 0 else '常规指令',
                                      'decision': 'DENY'})
        self.assertEqual('P-0', storage.get_audit_records(limit=1, search_cmd='目标')[0]['record_id'])
        first = storage.get_audit_records(limit=20)
        second = storage.get_audit_records(limit=20, offset=20)
        self.assertEqual(5, len(second))
        self.assertFalse({r['id'] for r in first} & {r['id'] for r in second})


ALLOW = '决策：ALLOW\n风险等级：LOW\n置信度：90\n违反规则：[无]\n建议措施：[人工核对]'
DENY = '决策：DENY\n风险等级：MEDIUM\n置信度：90\n违反规则：[状态不确定]\n建议措施：[人工复核]'
COMMAND = '线路停电，断开断路器，再拉开线路侧隔离开关，最后拉开母线侧隔离开关'


class EngineTests(unittest.TestCase):
    def engine(self, final=True):
        engine = AgentDebateSystem('fake', 'http://unused', final_decision=final)
        for role in engine.agents:
            engine.agents[role].run = Mock(return_value=ALLOW if role == 'decision' else '需现场核对设备状态')
        return engine

    def test_scada_no_deadlock_and_context_isolation(self):
        barrier = threading.Barrier(2)
        def snapshot(audit_id):
            token = _set_active_scada_context(audit_id, '线路停电', '线路停电')
            try:
                barrier.wait(timeout=3)
                one = _query_scada_status_impl('101断路器')
                self.assertEqual(one, _query_scada_status_impl('101断路器'))
                self.assertIn('101隔离开关', _query_scada_status_impl('101隔离开关'))
                return one
            finally:
                _clear_active_scada_context(token)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(snapshot, key) for key in ('A', 'B')]
            values = [f.result(timeout=5) for f in futures]
        self.assertNotEqual(values[0], values[1])

    def test_partial_failure_never_allows(self):
        engine = self.engine()
        engine.agents['red'].run.side_effect = RuntimeError('failure')
        result = engine.run_debate(COMMAND, {'context': 'reference'})
        self.assertEqual('DENY', result['decision_parsed']['decision'])
        self.assertEqual(0, result['decision_parsed']['confidence'])
        self.assertIn('red', result['agent_errors'])
        engine.agents['decision'].run.assert_not_called()

    def test_standard_sequence_does_not_override_model_deny(self):
        engine = self.engine()
        engine.agents['decision'].run.return_value = DENY
        result = engine.run_debate(COMMAND)
        self.assertEqual('DENY', result['decision_parsed']['decision'])

    def test_rules_only_and_malformed_decision_require_review(self):
        self.assertTrue(self.engine(False).run_debate(COMMAND)['requires_review'])
        engine = self.engine()
        engine.agents['decision'].run.return_value = 'ALLOW'
        result = engine.run_debate(COMMAND)
        self.assertEqual('DENY', result['decision_parsed']['decision'])
        self.assertTrue(result['requires_review'])

    def test_complete_decision_and_rule_veto(self):
        engine = self.engine()
        messages = []
        self.assertEqual('ALLOW', engine.run_debate(COMMAND, on_progress=messages.append)['decision_parsed']['decision'])
        self.assertEqual(6, len(messages))
        self.assertEqual('DENY', engine.run_debate('带负荷拉开隔离开关')['decision_parsed']['decision'])

    def test_password_salts(self):
        a, b = hash_password('test'), hash_password('test')
        self.assertNotEqual(a, b)
        self.assertTrue(verify_password('test', a))
        self.assertFalse(verify_password('wrong', a))
        self.assertFalse(verify_password('test', 'pbkdf2_sha256$bad'))


class TicketTests(unittest.TestCase):
    def test_normalizes_valid_fenced_json(self):
        steps = parse_ticket_steps('```json\n{"steps":[{"step_no":7,"operation":"核对设备"}]}\n```')
        self.assertEqual(1, steps[0]['step_no'])
        self.assertEqual('', steps[0]['check_point'])

    def test_rejects_empty_or_unstructured_steps(self):
        for payload in ('操作失败', '{}', '{"steps":[]}', '{"steps":["操作"]}', '{"steps":[{"operation":" "}]}'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_ticket_steps(payload)


if __name__ == '__main__':
    unittest.main()
