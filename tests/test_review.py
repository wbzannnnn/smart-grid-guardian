import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import storage
from builtin_regulations import BUILTIN_DOCS
from knowledge_base import KnowledgeBase
from model_gateway import DeepSeek, ModelFailure, effective_model
from review_agent import ReviewAgent, as_record, validate_answer
from review_tools import check_rules, equipment_ids, inspect_material, ticket_material
from reports import generate_audit_report_pdf


TEXT = "演示站 101 线路由运行转检修，监护人李工。核查操作票填写要求。"
QUOTE = "操作票应使用统一格式"


def call(name, **kwargs):
    return {"tool_calls": [{"id": name + "1", "type": "function",
            "function": {"name": name, "arguments": json.dumps(kwargs)}}]}


def finish(quote=QUOTE, summary="请核对票面格式。"):
    return {"content": json.dumps({"summary": summary, "citations": [
        {"id": "r004", "quote": quote}], "questions": []})}


class Model:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.inputs = []

    def complete(self, messages, tools, **kwargs):
        self.inputs.append(json.loads(json.dumps(messages)))
        return next(self.answers), {"model": "fixture", "tokens": 20, "ms": 4}


class AgentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kb = KnowledgeBase("", "", db_path=Path(tmp.name)/'kb.db', builtin_docs=BUILTIN_DOCS)

    def test_lookup_uses_previous_observations_after_zero_hits(self):
        model = Model(call("search", query="zzzzzz"), call("search", query="操作票填写规范"),
                      call("read", doc_id="r004"), finish())
        r = ReviewAgent(self.kb, model).run(TEXT)
        self.assertEqual(r["source"], "模型查证")
        self.assertEqual(r["decision"], "REVIEW")
        self.assertEqual(len(model.inputs), 4)
        self.assertEqual(json.loads(model.inputs[1][-1]["content"])["匹配"], [])
        self.assertIn("r004", model.inputs[2][-1]["content"])
        self.assertIn(QUOTE, model.inputs[3][-1]["content"])
        self.assertEqual(r["tokens"], 80)
        self.assertEqual(r["citations"][0]["quote"], QUOTE)

    def test_forged_citation_or_license_is_not_displayed(self):
        for invalid in (finish("知识库根本不存在的句子"), finish(summary="允许执行"), {"content": "ALLOW"}):
            with self.subTest(invalid=invalid):
                model = Model(call("search", query="操作票填写规范"), call("read", doc_id="r004"), invalid)
                r = ReviewAgent(self.kb, model, max_rounds=3).run(TEXT)
                self.assertEqual(r["source"], "本地筛查")
                self.assertTrue(r["warning"])
                self.assertNotIn("允许执行", r["summary"])
                self.assertNotIn("知识库根本不存在", str(r))

    def test_unsafe_tool_and_repetition_cannot_escape_budget(self):
        model = Model(call("approve", ticket_no="T-1"), call("read", doc_id="r004"),
                      call("search", query="操作票"), call("search", query="操作票"))
        r = ReviewAgent(self.kb, model, max_calls=3).run(TEXT)
        self.assertIn("次数上限", r["warning"])
        self.assertEqual(len(model.inputs), 4)
        self.assertEqual(r["source"], "本地筛查")
        self.assertFalse(any(step["action"] == "approve" for step in r["trace"]))

    def test_role_output_cannot_remove_rule_hit(self):
        model = Model(call("search", query="操作票填写规范"), call("read", doc_id="r004"), finish())
        r = ReviewAgent(self.kb, model).run(TEXT + "无票操作断路器。")
        self.assertEqual(r["decision"], "DENY")
        self.assertTrue(r["issues"])

    def test_model_draft_cannot_silently_change_ticket_operations(self):
        from ticket_service import parse_ticket_steps
        text = "核对票号\n检查签名"
        valid = json.dumps({"steps": [{"operation":"核对票号"}, {"operation":"检查签名"}]})
        self.assertEqual(len(parse_ticket_steps(valid, original=text)), 2)
        for operations in (["核对票号"], ["检查签名", "核对票号"], ["核对票号", "新内容", "检查签名"]):
            with self.assertRaises(ValueError):
                parse_ticket_steps(json.dumps({"steps":[{"operation":op} for op in operations]}), original=text)

    def test_model_failure_and_missing_evidence(self):
        model = Mock()
        model.complete.side_effect = RuntimeError("token must not leak")
        report = ReviewAgent(self.kb, model).run("没有相关文档xyzq", mode="qa")
        self.assertNotIn("token must not leak", str(report))
        self.assertEqual(report["decision"], "NO_EVIDENCE")
        self.assertEqual(report["citations"], [])
        self.assertTrue(report["warning"])

    def test_links_and_personal_data_do_not_enter_model_context(self):
        ticket = dict(command=TEXT, ticket_no="T-001", supervisor="private-name", operator="private-name",
                      station_name="private-station", equipment_no="101", equipment_name="线路",
                      steps=json.dumps([{"operation": "票面核对"}]))
        model = Model(call("compare"), call("search", query="操作票填写规范"), call("read", doc_id="r004"), finish())
        result = ReviewAgent(self.kb, model).run(ticket_material(ticket), ticket=ticket)
        self.assertEqual(result["decision"], "DENY")
        self.assertIn("原票操作人与监护人相同", result["issues"])
        self.assertNotIn("private-name", str(model.inputs))
        self.assertNotIn("private-station", str(model.inputs))

    def test_offline_checks_missing_fields_and_no_voltage_as_id(self):
        missing = inspect_material("10kV 线路转检修，监护人未填写", {})["缺项"]
        self.assertTrue(any("编号" in s for s in missing))
        self.assertTrue(any("监护人" in s for s in missing))
        r = ReviewAgent(self.kb).run("10kV 线路转检修")
        self.assertEqual(r["decision"], "NEEDS_INFO")
        self.assertEqual(r["model_calls"], 0)

    def test_dates_times_and_ticket_numbers_are_not_device_identifiers(self):
        for text in ("日期 2026-10-09 14:30，10kV 线路", "2026年10月19日 10时30分，线路",
                     "操作票号：OP-73564，110kV线路", "票号123456789 线路"):
            self.assertEqual(equipment_ids(text), [], text)
        self.assertEqual(equipment_ids("110kV 101A 线路 2026/10/09"), ["101A"])
        self.assertEqual(equipment_ids("10kV 线路 AB-123 设备"), ["AB-123"])

    def test_missing_material_search_includes_form_fields_but_qa_stays_scoped(self):
        text = "演示站 101 线路转检修，请检查票面资料。"
        local = ReviewAgent(self.kb).run(text, task_type="线路停送电")
        self.assertIn("r004", local["sources"])
        searched = next(i for i in local["trace"] if i["action"] == "search")
        self.assertIn("监护人", searched["keywords"])
        model = Model(call("search", query="线路转检修 操作票"), call("read", doc_id="r004"), finish())
        result = ReviewAgent(self.kb, model).run(text)
        self.assertEqual(result["source"], "模型查证")
        self.assertEqual(result["decision"], "NEEDS_INFO")
        self.assertEqual(ReviewAgent(self.kb).run("天文学红移", task_type="线路停送电")["sources"], {})
        self.assertEqual(ReviewAgent(self.kb).run("今天吃什么", mode="qa")["sources"], {})

    def test_quoted_prohibition_is_not_a_positive_command(self):
        self.assertEqual(check_rules("票面注意事项，严禁无票操作断路器。"), [])
        self.assertTrue(check_rules("严禁无票操作，但本票写有无票操作断路器。"))
        self.assertTrue(check_rules("无票操作断路器，禁止改动记录。"))

    def test_placeholder_and_withdrawn_supervisor_do_not_complete_a_field(self):
        for value in ("监护人暂未指定", "监护记录不详", "监护人：未知", "没有监护人信息",
                      "未提供监护人资料", "监护人张工，监护人暂未确定"):
            result = inspect_material("101线路由运行转检修，" + value, {})
            self.assertTrue(any("监护" in q for q in result["缺项"]), value)
        assert_text = "101线路由运行转检修，监护人待定。补充材料：监护人李工。"
        self.assertEqual(inspect_material(assert_text, {})["缺项"], [])

    def test_ambiguous_generic_terms_do_not_force_an_answer(self):
        for text in ("开关游戏选项", "空调开关价格", "书籍分类", "核对收款金额"):
            self.assertEqual(ReviewAgent(self.kb).run(text, mode="qa")["decision"], "NO_EVIDENCE", text)

    def test_qa_retrieves_late_passage_from_custom_document(self):
        doc = self.kb.add_doc("演示", "星桥流程", "说明。" * 350 + "星桥流程凭证须留存到月底。" + "尾注。" * 350)
        answer = ReviewAgent(self.kb).run("星桥流程", mode="qa")
        self.assertIn("凭证", answer["sources"][doc]["content"])
        self.assertIn("凭证", answer["citations"][0]["quote"])
        self.assertIn(answer["citations"][0]["quote"], answer["sources"][doc]["content"])

    def test_http_payload_uses_model_and_optional_high_thinking(self):
        for thinking in ("enabled", "disabled"):
            with self.subTest(thinking=thinking), patch("model_gateway.httpx.Client") as factory, \
                    patch.dict("os.environ", {"SMART_GRID_OFFLINE": "0"}):
                post = factory.return_value.__enter__.return_value.post
                post.return_value.status_code = 200
                post.return_value.json.return_value = {"choices": [
                    {"message": {"content": "OK"}, "finish_reason": "stop"}], "usage": {"total_tokens": 11}}
                info = DeepSeek("not-a-real-api-key", thinking=thinking).check()
                body = post.call_args.kwargs["json"]
                self.assertEqual(post.call_args.args[0], "https://api.deepseek.com/chat/completions")
                self.assertEqual(body["model"], "deepseek-flash")
                self.assertFalse(body["stream"])
                self.assertEqual(body["thinking"], {"type": thinking})
                self.assertEqual(body.get("reasoning_effort"), "high" if thinking == "enabled" else None)
                self.assertEqual(info["tokens"], 11)
                self.assertFalse(factory.call_args.kwargs["follow_redirects"])

    def test_force_offline_skips_http_even_with_configured_key(self):
        with patch.dict("os.environ", {"SMART_GRID_OFFLINE":"1"}), patch("model_gateway.httpx.Client") as client:
            from review_agent import make_agent
            answer = make_agent(self.kb, "fake-test-api-key", "https://api.deepseek.com", "deepseek-flash").run(TEXT)
            self.assertEqual(answer["model_calls"], 0)
            self.assertEqual(answer["decision"], "REVIEW")
            client.assert_not_called()

    def test_reasoning_is_scoped_to_tool_protocol_not_archive(self):
        first = {**call("search", query="操作票填写规范"), "reasoning_content":"private reasoning fixture"}
        model = Model(first, call("read", doc_id="r004"), finish())
        r = ReviewAgent(self.kb, model).run(TEXT)
        self.assertIn("private reasoning fixture", str(model.inputs[1]))
        self.assertNotIn("private reasoning fixture", str(as_record(r, text=TEXT, task_type="其他", owner="operator")))

    def test_simulated_unavailable_model_and_bad_key_are_redacted(self):
        import httpx
        for failure in ("auth", "timeout"):
            with self.subTest(failure=failure), patch("model_gateway.httpx.Client") as client, \
                    patch.dict("os.environ", {"SMART_GRID_OFFLINE": "0"}):
                post = client.return_value.__enter__.return_value.post
                if failure == "auth":
                    post.return_value.status_code = 401
                    post.return_value.text = "fixture secret in provider body"
                else:
                    post.side_effect = httpx.TimeoutException("fixture secret in transport exception")
                report = ReviewAgent(self.kb, DeepSeek("fixture secret key")).run(TEXT)
                self.assertNotIn("fixture secret", str(report))
                self.assertIn("密钥" if failure == "auth" else "超时", report["warning"])
                self.assertEqual(report["source"], "本地筛查")
                self.assertTrue(report["citations"])

    def test_configuration_is_not_forwarded_to_arbitrary_hosts(self):
        self.assertEqual(effective_model("deepseek-chat"), "deepseek-flash")
        with patch("model_gateway.httpx.Client") as client:
            with self.assertRaises(ModelFailure):
                DeepSeek("fixture-key-not-real", "http://unused").check()
            client.assert_not_called()

    def test_plan_timeout_keeps_local_findings(self):
        model = Mock()
        result = ReviewAgent(self.kb, model, seconds=0).run(TEXT)
        model.complete.assert_not_called()
        self.assertTrue(result["citations"])
        self.assertIn("时限", result["warning"])

    def test_original_quote_must_match_the_read_document(self):
        with self.assertRaises(ValueError):
            validate_answer(finish()["content"], {"r005": {"content": QUOTE}})
        r = ReviewAgent(self.kb).run(TEXT)
        record = as_record(r, text=TEXT, task_type="演示", owner="operator")
        self.assertTrue(generate_audit_report_pdf(record, r).startswith(b"%PDF-"))


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        for p in [patch.object(storage, "_APP_DB_DIR", tmp.name),
                  patch.object(storage, "_APP_DB", str(self.path/"app.db"))]:
            p.start()
            self.addCleanup(p.stop)
        storage._init_app_db()
        self.agent = ReviewAgent(KnowledgeBase("", "", db_path=self.path/"kb.db", builtin_docs=BUILTIN_DOCS))

    def record(self, text, ticket=None, **options):
        return as_record(self.agent.run(text, ticket=ticket), text=text, task_type="线路停送电",
                         owner="operator", ticket=ticket, **options)

    def test_resume_and_duplicate_protection(self):
        old = self.record("101线路转检修")
        storage.save_audit_record(old)
        new = self.record(old["command"] + "\n补充材料：初始状态为运行，监护人李工。", parent_id=old["record_id"])
        storage.save_audit_record(new)
        self.assertEqual(new["decision"], "REVIEW")
        self.assertEqual(len(storage.get_audit_records(latest_only=True)), 1)
        with self.assertRaises(ValueError):
            storage.save_audit_record({**new, "record_id": "duplicate"})
        self.assertEqual(storage.get_audit_stats(owner="admin")["total"], 0)
        self.assertEqual(storage.get_audit_stats(owner="operator")["pending"], 1)
        with self.assertRaises(PermissionError):
            storage.add_review(new["record_id"], "operator", "已核对")
        with self.assertRaises(ValueError):
            storage.add_review(old["record_id"], "admin", "旧版本")
        storage.add_review(new["record_id"], "admin", "请补充原始材料")
        with self.assertRaises(ValueError):
            storage.add_review(new["record_id"], "admin", "重复登记")
        self.assertEqual(storage.get_audit_records()[0]["review_note"], "请补充原始材料")
        self.assertEqual(storage.get_audit_records(latest_only=True, open_only=True), [])
        self.assertEqual(storage.get_audit_stats()["pending"], 0)
        self.assertEqual(storage.get_audit_stats()["total"], 2)
        self.assertEqual(storage.get_audit_records(record_id=old["record_id"], owner="admin"), [])

    def test_alarm_failure_rolls_back_and_retry_only_writes_once(self):
        r = self.record("无票操作断路器")
        with closing(storage._get_app_db()) as db:
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON alarms BEGIN SELECT RAISE(ABORT, 'fail'); END;")
            with self.assertRaises(sqlite3.IntegrityError):
                storage.save_audit_record(r)
            self.assertEqual(storage.get_audit_stats()["total"], 0)
            db.execute("DROP TRIGGER fail")
        storage.save_audit_record(r)
        with self.assertRaises(sqlite3.IntegrityError):
            storage.save_audit_record(r)
        self.assertEqual(storage.get_alarm_stats(owner="operator")["critical"], 1)
        self.assertEqual(storage.get_audit_stats(owner="operator")["pending"], 1)
        storage.add_review(r["record_id"], "admin", "等待原始材料")
        self.assertEqual(storage.get_audit_stats(owner="operator")["pending"], 0)
        self.assertEqual(storage.get_alarm_stats(owner="operator")["pending"], 1)
        self.assertEqual(storage.get_alarms(owner="admin"), [])
        alarm = storage.get_alarms()[0]
        with self.assertRaises(ValueError):
            storage.update_alarm_status(alarm["alarm_id"], "已处理", owner="someone-else")
        self.assertEqual(storage.get_alarms()[0]["status"], "待处理")

    def test_ticket_pre_review_never_mutates_or_approves(self):
        storage.save_operation_ticket(dict(ticket_no="T1", command=TEXT, equipment_no="999",
                                            steps='[{"operation":"核对"}]'), actor="operator")
        with self.assertRaises(PermissionError):
            storage.get_ticket("T1", "absent")
        original = storage.get_ticket("T1", "operator")
        report = self.record(ticket_material(original), ticket=original)
        self.assertTrue(any("编号" in x for x in json.loads(report["agent_json"])["issues"]))
        storage.save_audit_record(report)
        self.assertEqual(storage.get_ticket("T1", "operator"), original)
        storage.save_operation_ticket({**original,"status":"待审核"}, actor="operator")
        with self.assertRaises(ValueError):
            storage.save_audit_record({**report, "record_id":"stale"})
        with self.assertRaises(ValueError):
            storage.save_operation_ticket({**original,"command":"改写","status":"待审核"}, actor="operator")



    def test_partial_draft_update_preserves_fields_and_rejects_stale_edits(self):
        storage.save_operation_ticket({"ticket_no":"T2", "command":TEXT, "equipment_no":"101"}, actor="operator")
        draft = storage.get_ticket("T2", "operator")
        storage.save_operation_ticket({"ticket_no":"T2", "status":"待审核"}, actor="operator")
        self.assertEqual(storage.get_ticket("T2", "operator")["command"], TEXT)
        with self.assertRaises(ValueError):
            storage.save_operation_ticket({**draft, "status":"已作废"}, actor="operator")

    def test_legacy_migration_is_repeatable(self):
        with closing(storage._get_app_db()) as conn, conn:
            conn.execute("DROP TABLE agent_reviews")
            conn.execute("DROP INDEX idx_one_continuation")
            conn.execute("ALTER TABLE audit_records DROP COLUMN parent_id")
            conn.execute("ALTER TABLE audit_records DROP COLUMN agent_json")
            conn.execute("""INSERT INTO audit_records(record_id,command,operator,decision,created_at)
                            VALUES('legacy','旧记录','operator','ALLOW','2026-01-01')""")
        for _ in range(2):
            storage._initialize_app_db()
        rec = storage.get_audit_records(owner="operator")[0]
        self.assertEqual(rec["decision"], "ALLOW")
        self.assertFalse(rec["agent_json"])
        self.assertEqual(storage.get_audit_stats()["total"], 1)
        self.assertEqual(storage.get_audit_records(owner="nobody"), [])

    def test_cannot_continue_other_users_record(self):
        original = self.record("101线路转检修")
        storage.save_audit_record(original)
        child = self.record(original["command"] + "\n补充材料：监护人李工", parent_id=original["record_id"])
        with self.assertRaises(PermissionError):
            storage.save_audit_record({**child, "operator": "admin"})
