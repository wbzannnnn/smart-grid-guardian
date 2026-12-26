import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
import storage
from review_agent import ReviewAgent

ROOT = Path(__file__).resolve().parents[1]


class UITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patcher in (patch.object(storage, '_APP_DB_DIR', self.tmp.name),
                        patch.object(storage, '_APP_DB', str(Path(self.tmp.name) / 'app.db')),
                        patch.dict(os.environ, {'SMART_GRID_DATA_DIR': self.tmp.name})):
            patcher.start()
            self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "SMART_GRID_OFFLINE": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.at = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=20)
        self.at.secrets['DEEPSEEK_API_KEY'] = ''
        self.at.run()

    def login(self, username='admin'):
        self.at.text_input[0].set_value(username)
        self.at.text_input[1].set_value(username)
        self.at.button[0].click().run()
        self.assertFalse(self.at.exception)

    def test_lookup_reuses_local_answers_and_clears_selection(self):
        self.login("operator")
        self.at.button(key="nav_规程问答").click().run()
        for key in ("qeg_0", "qeg_1"):
            self.at.button(key=key).click().run()
            self.at.button(key="qa_run").click().run()
            self.assertFalse(self.at.exception)
        first = self.at.session_state["qa_history"][0]["q"]
        with patch.object(ReviewAgent, "run") as run:
            self.at.selectbox(key="qa_selected").select(0).run()
            self.assertEqual(first, self.at.text_area(key="qa_input").value)
            self.assertFalse(self.at.exception)
            run.assert_not_called()
        next(b for b in self.at.button if b.label == "清空本次问答").click().run()
        self.assertEqual([], self.at.session_state["qa_history"])
        self.assertNotIn("qa_selected", self.at.session_state.filtered_state)

    def test_invalid_material_can_be_corrected_in_place(self):
        self.login("operator")
        self.at.button(key="nav_操作审核").click().run()
        self.at.text_area(key="audit_command_text").set_value("短")
        self.at.button(key="btn_run_audit").click().run()
        self.assertTrue(self.at.warning)
        self.assertFalse(self.at.exception)
        self.assertEqual(0, storage.get_audit_stats()["total"])
        next(b for b in self.at.button if b.label == "复核示例").click().run()
        self.at.button(key="btn_run_audit").click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual(1, storage.get_audit_stats()["total"])

    def test_demo_fill_requires_login_and_obeys_roles(self):
        self.at.button(key="demo_operator").click().run()
        self.assertFalse(self.at.session_state["authenticated"])
        self.assertEqual("operator", self.at.text_input(key="login_account").value)
        self.at.text_input(key="login_password").set_value("wrong")
        self.at.button[0].click().run()
        self.assertFalse(self.at.session_state["authenticated"])
        self.assertTrue(self.at.error)
        self.at.button(key="demo_operator").click().run()
        self.at.button[0].click().run()
        self.assertTrue(self.at.session_state["authenticated"])
        self.assertNotIn("login_password", self.at.session_state.filtered_state)
        self.assertFalse(any(b.key == "nav_用户管理" for b in self.at.button))

    def test_draft_is_local_to_this_login(self):
        self.login("operator")
        self.at.button(key="home_to_operation_audit").click().run()
        self.at.selectbox(key="audit_task_type").select("其他操作").run()
        self.at.text_area(key="audit_command_text").set_value("本次登录的待查材料").run()
        self.at.button(key="nav_规程问答").click().run()
        self.at.button(key="nav_操作审核").click().run()
        self.assertEqual("本次登录的待查材料", self.at.text_area(key="audit_command_text").value)
        self.assertEqual("其他操作", self.at.selectbox(key="audit_task_type").value)
        self.at.button(key="header_logout").click().run()
        self.assertNotIn("review_draft", self.at.session_state.filtered_state)
        self.login("admin")
        self.at.button(key="nav_操作审核").click().run()
        self.assertEqual("", self.at.text_area(key="audit_command_text").value)
        self.assertFalse(self.at.exception)

    def test_review_is_ready_before_pdf_and_queue_only_shows_latest(self):
        self.login("operator")
        self.at.button(key="home_to_operation_audit").click().run()
        next(b for b in self.at.button if b.label == "缺项示例").click().run()
        with patch("reports.generate_audit_report_pdf") as pdf:
            self.at.button(key="btn_run_audit").click().run()
            self.assertFalse(self.at.exception)
            pdf.assert_not_called()
            self.assertTrue(any(b.label == "预审报告 PDF" for b in self.at.get("download_button")))
        first = storage.get_audit_records()[0]
        self.at.text_area(key="extra_" + first["record_id"]).set_value("初始状态为运行，监护人李工。")
        self.at.button(key="continue_review").click().run()
        second = storage.get_audit_records()[0]
        self.at.button(key="nav_home").click().run()
        self.assertFalse(any(first["record_id"] in (b.key or "") for b in self.at.button))
        self.at.button(key="open_" + second["record_id"]).click().run()
        self.assertEqual(second["record_id"], self.at.session_state["focused_audit"])
        self.assertTrue(any(b.key == "parent_" + second["record_id"] for b in self.at.button))
        self.assertFalse(self.at.exception)

    def test_login_pages_logout_clear_sensitive_state(self):
        self.assertFalse(self.at.exception)
        self.login()
        for page in ('操作审核', '审核历史', '操作票管理', '告警中心', '统计分析', '系统配置', '规程问答', '知识库管理', '用户管理'):
            self.at.session_state['current_page'] = page
            self.at.run()
            self.assertFalse(self.at.exception, page)
        self.at.session_state['api_key'] = 'private-test-key'
        self.at.session_state['qa_history'] = [{'q': 'private', 'a': 'private'}]
        self.at.button(key='header_logout').click().run()
        self.assertFalse(self.at.session_state['authenticated'])
        self.assertNotIn('api_key', self.at.session_state.filtered_state)
        self.assertNotIn('qa_history', self.at.session_state.filtered_state)

    def test_missing_api_key_navigation(self):
        self.login()
        self.at.session_state['current_page'] = '操作审核'
        self.at.run()
        next(b for b in self.at.button if b.label == '前往系统配置').click().run()
        self.assertEqual('系统配置', self.at.session_state['current_page'])
        self.assertFalse(self.at.exception)

    def test_disabled_user_session_is_revoked(self):
        self.login('operator')
        operator = next(u for u in storage.get_all_users() if u['username'] == 'operator')
        storage.delete_user(operator['id'])
        self.at.run()
        self.assertFalse(self.at.session_state['authenticated'])

    def test_qa_example_replaces_existing_input(self):
        self.login()
        self.at.session_state['current_page'] = '规程问答'
        self.at.run()
        self.at.text_area(key='qa_input').set_value('旧问题').run()
        self.at.button(key='qeg_0').click().run()
        self.assertEqual('带负荷拉隔离开关会有什么后果？', self.at.text_area(key='qa_input').value)
        self.at.button(key='qa_run').click().run()
        self.assertFalse(self.at.exception)

    def test_history_next_page(self):
        self.login()
        for i in range(21):
            storage.save_audit_record({'record_id': f'UI-{i}', 'command': '测试指令', 'decision': 'DENY'})
        self.at.session_state['current_page'] = '审核历史'
        self.at.run()
        self.assertFalse(self.at.exception)
        next(b for b in self.at.button if b.label == '下一页').click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual(2, self.at.session_state['history_page'])

    def test_audit_persistence_failure_can_retry_without_model_call(self):
        self.login()
        self.at.session_state['api_key'] = 'fake-key-for-offline-tests'
        self.at.session_state['current_page'] = '操作审核'
        self.at.run()
        result = dict(decision='REVIEW', mode='audit', source='本地筛查', warning='', summary='测试审核',
                      issues=[], questions=[], citations=[], sources={}, trace=[], elapsed_seconds=0.1, model_calls=0, tokens=0)
        with patch.object(ReviewAgent, 'run', return_value=result) as debate:
            with patch.object(storage, 'save_audit_record', side_effect=OSError('disk unavailable')):
                self.at.text_area(key='audit_command_text').set_value('测试线路停电')
                self.at.button(key='btn_run_audit').click().run()
                self.assertFalse(self.at.exception)
                self.assertTrue(self.at.session_state['last_audit_full']['save_error'])
                self.assertEqual(0, storage.get_audit_stats()['total'])
            self.at.button(key='retry_save_audit').click().run()
            self.assertFalse(self.at.exception)
            self.assertEqual(1, storage.get_audit_stats()['total'])
            self.assertEqual(1, debate.call_count)
            self.assertFalse(self.at.session_state['last_audit_full']['save_error'])


    def test_offline_followup_after_logout_and_review(self):
        self.login()
        self.at.button(key="nav_操作审核").click().run()
        next(b for b in self.at.button if b.label=="缺项示例").click().run()
        self.at.button(key="btn_run_audit").click().run()
        self.assertFalse(self.at.exception)
        first = storage.get_audit_records()[0]
        self.assertEqual(first["decision"], "NEEDS_INFO")
        self.at.button(key="header_logout").click().run()
        self.login()
        self.at.button(key="resume_" + first["record_id"]).click().run()
        self.assertFalse(self.at.exception)
        self.at.text_area(key="extra_" + first["record_id"]).set_value("初始状态为运行，监护人李工。")
        self.at.button(key="continue_review").click().run()
        self.assertFalse(self.at.exception)
        latest = storage.get_audit_records()[0]
        self.assertEqual(latest["decision"], "REVIEW")
        self.assertEqual(latest["parent_id"], first["record_id"])
        self.at.button(key="nav_home").click().run()
        self.at.button(key="home_open_reviews").click().run()
        self.assertFalse(self.at.exception)
        self.assertTrue(self.at.checkbox(key="open_reviews").value)
        self.assertFalse(any(b.key == "child_" + first["record_id"] for b in self.at.button))
        self.at.text_input(key="note_" + latest["record_id"]).set_value("请补原始记录")
        next(b for b in self.at.button if b.label=="登记复核意见").click().run()
        self.assertEqual(storage.get_audit_records()[0]["reviewer"], "admin")
        self.at.checkbox(key="open_reviews").uncheck().run()
        self.at.button(key="prepare_pdf_" + latest["record_id"]).click().run()
        self.assertFalse(self.at.exception)
        self.assertTrue(any(b.label == "下载复核报告 PDF" for b in self.at.get("download_button")))
        self.at.button(key="nav_统计分析").click().run()
        self.assertFalse(self.at.exception)

    def test_manual_ticket_and_agent(self):
        self.login("operator")
        self.at.button(key="nav_操作票管理").click().run()
        self.at.text_input(key="ticket_equipment_input").set_value("线路")
        self.at.text_input(key="ticket_number_input").set_value("101")
        self.at.text_input(key="ticket_supervisor_input").set_value("李工")
        self.at.text_area(key="ticket_command_input").set_value("101线路由运行转检修")
        self.at.button(key="gen_ticket").click().run()
        self.assertFalse(self.at.exception)
        self.at.button(key="preview_agent").click().run()
        self.assertFalse(self.at.exception)
        self.at.button(key="btn_run_audit").click().run()
        self.assertFalse(self.at.exception)
        ticket = storage.get_operation_tickets()[0]
        self.assertEqual(ticket["ticket_no"], storage.get_audit_records()[0]["ticket_no"])
        self.assertEqual(ticket["status"], "草稿")
        self.at.button(key="nav_审核历史").click().run()
        self.assertFalse(self.at.exception)
        self.assertFalse(any(b.label == "登记复核意见" for b in self.at.button))

    def test_correction_retains_original_alarm(self):
        self.login("operator")
        self.at.button(key="nav_操作审核").click().run()
        next(b for b in self.at.button if b.label == "冲突示例").click().run()
        self.at.button(key="btn_run_audit").click().run()
        original = storage.get_audit_records()[0]
        self.assertEqual(original["decision"], "DENY")
        self.at.checkbox(key="revise_" + original["record_id"]).check().run()
        self.at.text_area(key="replacement_" + original["record_id"]).set_value("101线路由运行转检修，监护人李工。")
        self.at.button(key="continue_review").click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual(storage.get_audit_records()[0]["decision"], "REVIEW")
        self.assertEqual(storage.get_alarm_stats()["pending"], 1)
        self.at.button(key="nav_告警中心").click().run()
        self.assertFalse(self.at.exception)
        self.assertFalse(any(b.label == "清空所有告警" for b in self.at.button))
        self.at.button(key="all_source_AL-" + original["record_id"]).click().run()
        self.assertFalse(self.at.exception)
        self.assertEqual(self.at.session_state["focused_audit"], original["record_id"])
        self.at.button(key="child_" + original["record_id"]).click().run()
        self.assertEqual(self.at.session_state["focused_audit"], storage.get_audit_records()[0]["record_id"])
        self.assertFalse(self.at.exception)

    def test_public_material_replay_is_local_and_isolated(self):
        self.login("operator")
        self.at.session_state["api_key"] = "local-test-configured"
        with patch("model_gateway.httpx.Client") as http:
            self.at.button(key="home_to_public").click().run()
            self.assertFalse(self.at.exception)
            self.at.button(key="public_run").click().run()
            self.assertFalse(self.at.exception)
            reports = self.at.session_state["public_results"]
            self.assertEqual(len(reports), 41)
            self.assertTrue(all(r["passed"] for r in reports.values()))
            self.at.selectbox(key="public_group").select("检查表记录").run()
            self.assertFalse(self.at.exception)
            self.assertTrue(any(c.value == "是否执行" for c in self.at.caption))
            self.assertTrue(any(c.value == "存在问题" for c in self.at.caption))
            self.assertTrue(any(">有制度，未执行<" in m.value for m in self.at.markdown))
            self.at.button(key="public_one").click().run()
            self.assertFalse(self.at.exception)
            self.assertEqual(self.at.session_state["public_one_result"]["id"], "E02")
            self.assertEqual(storage.get_audit_stats()["total"], 0)
            self.assertEqual(storage.get_alarm_stats()["total"], 0)
            http.assert_not_called()
            self.at.button(key="header_logout").click().run()
            self.assertNotIn("public_results", self.at.session_state.filtered_state)

    def test_public_single_model_is_optional_and_does_not_change_batch(self):
        from model_gateway import ModelFailure
        self.login()
        self.at.button(key="nav_公开案例测试").click().run()
        self.assertFalse(self.at.exception)
        self.assertTrue(self.at.button(key="public_online").disabled)
        self.at.session_state["api_key"] = "local-fixture-only"
        self.at.button(key="public_run").click().run()
        self.assertFalse(self.at.exception)
        self.assertFalse(self.at.button(key="public_online").disabled)
        self.at.selectbox(key="public_selected").select("A07").run()
        self.assertFalse(self.at.exception)
        with patch("model_gateway.DeepSeek.complete", side_effect=ModelFailure("模拟超时")) as stub:
            self.at.button(key="public_online").click().run()
            self.assertEqual(stub.call_count, 1)
            body = stub.call_args.args[0][1]["content"]
            self.assertNotIn("expected", body)
            self.assertNotIn("A07", body)
            self.assertNotIn("https://", body)
            self.assertNotIn("local-fixture-only", body)
            self.assertIn("未签字", body)
        self.assertFalse(self.at.exception)
        single = self.at.session_state["public_one_result"]
        self.assertEqual(single["id"], "A07")
        self.assertTrue(single["online"])
        self.assertFalse(single["passed"])
        self.assertEqual(single["result"]["source"], "本地筛查")
        self.assertTrue(self.at.session_state["public_results"]["A07"]["passed"])
        self.assertEqual(storage.get_audit_stats()["total"], 0)
        self.assertEqual(storage.get_alarm_stats()["total"], 0)

    def test_key_is_never_prefilled(self):
        self.login()
        os.environ["DEEPSEEK_API_KEY"] = "secret-for-test-only"
        self.at.button(key="nav_系统配置").click().run()
        self.assertTrue(all(x.value != "secret-for-test-only" for x in self.at.text_input))
        self.assertTrue(all("secret-for-test-only" not in x.value for x in self.at.markdown))


if __name__ == "__main__":
    unittest.main()
