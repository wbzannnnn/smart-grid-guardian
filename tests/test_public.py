"""Offline regression for case provenance, score isolation and document signals."""
import contextlib
from hashlib import sha256
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from document_checks import document_signals
import verify_public as bench
from verify_sources import verify, html_text, fetch


class PublicReplayTests(unittest.TestCase):
    def test_all_sources_have_verified_snippets_and_no_duplicate_rows(self):
        data = bench.load_catalog()
        self.assertEqual(len(data["sources"]), 36)
        self.assertEqual(len(data["cases"]), 41)
        self.assertEqual(set(json.loads(bench.BASELINE.read_text(encoding="utf-8"))),
                         {c["id"] for c in data["cases"]})
        seen = [n for c in data["cases"] for n in c.get("pages", [])]
        self.assertEqual(len(seen), 38)
        self.assertEqual(len(set(seen)), 38)
        self.assertTrue(all(bench.source_link(data, c).startswith("https://") for c in data["cases"]))

    def test_recorded_online_samples_match_current_inputs(self):
        data = bench.load_catalog()
        by_id = {c["id"]: c for c in data["cases"]}
        audit = json.loads(bench.CATALOG.with_name("public_online_checks.json").read_text(encoding="utf-8"))
        self.assertEqual({row["id"] for row in audit["cases"]}, {"A07", "A11", "C03", "D01", "E03", "F01"})
        for row in audit["cases"]:
            case = by_id[row["id"]]
            raw = bench.material(data, case)
            self.assertEqual(sha256(raw.encode()).hexdigest(), row["input_sha256"])
            self.assertEqual(row["model"], "deepseek-flash")
            self.assertEqual(row["decision"], "DENY" if case["expected"] else "NEEDS_INFO")
            self.assertTrue({"search", "read"}.issubset(row["tools"]))
            self.assertGreater(row["checked_quotes"], 0)
            self.assertEqual(row["checked_quotes"], len(row["citation_ids"]))
            self.assertEqual(row["evidence_spans"], [
                {key: item[key] for key in ("start", "end", "code")} for item in document_signals(raw)])

    def test_changed_text_or_label_invalidates_local_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            altered = Path(tmp)/"catalog.json"
            altered.write_bytes(bench.CATALOG.read_bytes().replace(b'"A01"', b'"X99"'))
            with patch.object(bench, "CATALOG", altered), self.assertRaises(ValueError):
                bench.load_catalog()

    def test_public_cases_cannot_use_model_or_write_business_db_by_default(self):
        data = bench.load_catalog()
        with patch("model_gateway.httpx.Client") as http, patch("storage._get_app_db") as db:
            reports = bench.run_cases(data)
            self.assertTrue(all(row["passed"] for row in reports), [r["id"] for r in reports if not r["passed"]])
            metrics = bench.summary(data, reports)
            self.assertEqual(metrics["explicit_passed"], 24)
            self.assertEqual(metrics["control_passed"], 13)
            self.assertEqual(metrics["fields_passed"], 4)
            derived = bench.derived_checks(data)
            self.assertEqual(len(derived), 8)
            self.assertTrue(all(row["passed"] for row in derived))
            self.assertEqual(metrics["total"], 41)
            http.assert_not_called()
            db.assert_not_called()

    def test_benchmark_labels_not_in_agent_input(self):
        data = bench.load_catalog()
        bad = {**data["cases"][0], "expected": ["alteration"]}
        one = bench.run_cases(data, [bad])[0]
        self.assertFalse(one["passed"])
        self.assertEqual(one["result"]["signals"][0]["code"], "signature")
        raw = bench.material(data, bad)
        self.assertIn("问题类型不符", bench.judge(bad, raw, one["result"]))
        one["result"]["signals"][0]["start"] += 1
        self.assertIn("问题定位不符", bench.judge(bad, raw, one["result"]))
        self.assertIn("未完成模型检索和原文查证", bench.judge(bad, raw, one["result"], require_model=True))

    def test_failed_webpage_is_not_counted(self):
        data = {"sources": {"x": {"url": "https://none.invalid"}},
                "cases": [{"id":"1", "source":"x", "excerpt":"目标片段"}]}
        with contextlib.redirect_stdout(io.StringIO()):
            result = verify(data, download=lambda _: b"<div>no</div>", delay=0)
            self.assertEqual(result[0]["verified"], [])
            self.assertEqual(result[0]["failed"], ["1"])
            result = verify(data, download=lambda _: (_ for _ in ()).throw(TimeoutError()), delay=0)
            self.assertEqual(result[0]["error"], "TimeoutError")
            self.assertEqual(result[0]["failed"], ["1"])
            with self.assertRaises(ValueError):
                fetch("https://other.invalid")
        self.assertEqual(html_text("<script>忽略</script><p>监 护人 <span>签名</span></p>".encode()), "监护人签名")


class DocumentSignalTests(unittest.TestCase):
    def test_positive_negative_and_conditional_phrasing(self):
        for text in ("票面无涂改", "未发现监护人未签名", "未发现设备编号不一致",
                     "若操作人未签字，须退回补充", "操作票未填写？", "是否存在未办操作票的问题",
                     "禁止擅自修改操作票", "签字已完成，操作票无遗漏", "无操作票问题", "操作票无代签"):
            self.assertFalse(document_signals(text), text)
        for text, code in (("监护人陈工尚未签名", "signature"), ("没有办理电气倒闸操作票", "missing_ticket"),
                           ("检查发现设备编号填写错误", "identifier"), ("操作票有明显涂改", "alteration"),
                           ("操作票未及时检查", "review"), ("票面存在漏项", "steps"),
                           ("操作票未执行", "process"), ("票面未注明结束时间", "fields")):
            self.assertIn(code, {i["code"] for i in document_signals(text)}, text)

    def test_offsets_and_multi_clause_text(self):
        text = "注意事项：严禁擅自修改操作票。但原票监护人未签字。\n1. 核对栏位\n3. 核对数量"
        hits = document_signals(text)
        self.assertEqual({item["code"] for item in hits}, {"signature", "sequence"})
        for item in hits:
            self.assertEqual(item["quote"], text[item["start"]:item["end"]])
        self.assertFalse(document_signals("1. 核对栏位\n2. 核对数量"))
        self.assertFalse(document_signals("2026.01.01\n35.5 kV\n1.5 kV"))

    def test_table_requires_answer_not_question(self):
        self.assertFalse(document_signals("两票是否执行？"))
        self.assertFalse(document_signals("操作票是否执行 | 是 | 已执行"))
        self.assertFalse(document_signals("两票是否执行 否？"))
        self.assertTrue(document_signals("两票是否执行 | 否 | 未落实"))
        self.assertTrue(document_signals("操作票是否执行 | 是 | 执行不规范"))

    def test_process_language_has_scope(self):
        for text in ("两票三制执行到位", "操作票管理严格", "是否存在两票执行不到位", "未发现两票制度落实不到位",
                     "防止操作票执行不规范", "执行不规范的，每人扣2分"):
            self.assertFalse(document_signals(text), text)
        for text in ("两票制度未按规定落实", "操作票管理不到位", "“两票、三制”未能贯彻"):
            self.assertIn("process", {i["code"] for i in document_signals(text)}, text)

    def test_scope_in_mixed_sentences(self):
        from review_tools import check_rules
        for text, expected in (("操作票无涂改，监护人未签字。", ["signature"]),
                               ("操作票无代签，设备编号有误。", ["identifier"]),
                               ("未执行操作票制度", ["process"]),
                               ("操作人张工，监护人未签字，请检查设备编号。", ["signature"]),
                               ("票面无票号", ["fields"]),
                               ("操作人：张工，监护人：张工。", ["same_person"]),
                               ("操作人待填写，监护人待填写", []),
                               ("监护人签字栏：____", ["signature"]),
                               ("未发现操作票编号不一致，检查发现操作票漏项。", ["steps"]),
                               ("监护人未签字，扣2分。", ["signature"])):
            hits = document_signals(text)
            self.assertEqual([item["code"] for item in hits], expected, text)
            for item in hits:
                self.assertEqual(text[item["start"]:item["end"]], item["quote"])
        for text in ("已确认无票面问题。", "未发现无票操作断路器。", "票面无票号"):
            self.assertEqual(check_rules(text), [], text)
        self.assertTrue(check_rules("未发现其他问题，但有无票操作断路器。"))

    def test_explicit_condition_contrasted_with_a_real_issue(self):
        self.assertEqual([i["code"] for i in document_signals("操作票不得涂改，但本票操作人未签字")],
                         ["signature"])
