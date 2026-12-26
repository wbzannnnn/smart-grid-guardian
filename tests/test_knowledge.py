"""Checks for actual workspace knowledge, including first upgrade of an older local DB."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from pypdf import PdfReader
from reportlab.pdfgen import canvas

from agent_views import reference_line
from knowledge_base import KnowledgeBase
from knowledge_base_page import _filter
from knowledge_catalog import REFERENCE_DOCS, WORKSPACE_DOCS, official_url
from knowledge_import import parse_file, split_passages
from reports import generate_audit_report_pdf
from review_agent import ReviewAgent, as_record


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"

    def open(self, docs=WORKSPACE_DOCS):
        return KnowledgeBase("", "", db_path=self.path, builtin_docs=docs)

    def test_all_references_have_individual_locators(self):
        self.assertGreaterEqual(len(REFERENCE_DOCS), 160)
        self.assertGreaterEqual(len({d["category"] for d in REFERENCE_DOCS}), 14)
        self.assertEqual(len({d["content"] for d in REFERENCE_DOCS}), len(REFERENCE_DOCS))
        for row in REFERENCE_DOCS:
            with self.subTest(card=row["id"]):
                ref = row["reference"]
                self.assertTrue(official_url(ref["url"]))
                self.assertTrue(all(ref.get(k) for k in ("version", "title", "scope", "locator", "publisher")))
                self.assertTrue(row["keywords"])
                self.assertLessEqual(len(row["content"]), 140)
                if ref["url"].endswith(".pdf"):
                    self.assertGreater(ref["page"], 0)
                    self.assertIn(f"#page={ref['page']}", reference_line(row))

    def test_upgrade_preserves_user_content_and_does_not_reseed_duplicates(self):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("CREATE TABLE docs(id TEXT PRIMARY KEY, category TEXT, title TEXT, content TEXT,"
                        "source TEXT DEFAULT 'builtin', created_at TEXT)")
            con.execute("INSERT INTO docs VALUES ('u', '站内', '紫杉交接', '仅作测试的交接备注。', 'user', '2000-01-01')")
            con.execute("INSERT INTO docs VALUES ('r001','演示','保留原有记录','测试','builtin','2000-01-01')")
        kb = self.open()
        original = kb.list_docs()
        self.assertEqual(self.open().list_docs(), original)
        stats = kb.get_stats()
        self.assertEqual(stats["by_source"]["builtin"], 12)
        self.assertEqual(stats["searchable"], 1 + len(REFERENCE_DOCS))
        self.assertEqual(kb.search("紫杉交接")[0]["id"], "u")
        self.assertEqual(next(d["created_at"] for d in original if d["id"] == "u"), "2000-01-01")
        self.assertEqual(next(d["title"] for d in original if d["id"] == "r001"), "保留原有记录")
        self.assertTrue(all(d["source"] != "builtin" for d in kb.search("操作票", top_k=50)))
        kb.delete_doc("OP01")
        self.assertEqual(kb.search("OP01")[0]["id"], "OP01")

    def test_live_refresh_preserves_historical_snapshot(self):
        kb = self.open()
        old = ReviewAgent(kb).run("WK12 工作票延期", mode="qa")
        current = next(d for d in REFERENCE_DOCS if d["id"] == "WK12")
        changed = {**current, "content": "样例修订的版本，仅供测试。"}
        self.open([changed])
        self.assertEqual(kb.search("WK12")[0]["content"], changed["content"])
        self.assertEqual(old["sources"]["WK12"]["content"], current["content"])

    def test_workspace_queries_and_unrelated_questions(self):
        agent = ReviewAgent(self.open())
        for query, expected in (
            ("GB 26860-2011 第5.3.12条", "WK12"), ("7.3.4.2", "OP02"), ("3.2.2", "OP14"),
            ("两票三制是什么", "OP17"), ("操作票中设备标识需要哪些信息", "OP03"),
            ("一张操作票能写几个任务", "OP02"), ("工作票延期", "WK12"), ("五防指什么", "FP11"),
            ("闭锁解锁审批", "FP08"), ("接地线编号", "EL05"), ("雷雨天气巡视", "SA04"),
            ("SF₆", "SA06"), ("线路停送电", "LN01"), ("电缆井安全措施", "LN03"),
            ("主变停送电", "TR09"), ("电容器投切次数", "SW08"), ("ct二次回路", "RP02"),
            ("备自投", "TS10"), ("交接班", "DS08"), ("重大隐患报告时限", "HZ04"),
            ("外委作业", "HR05"), ("应急预案备案", "EM05"), ("主变压器保护", "TR10"),
        ):
            with self.subTest(query=query):
                result = agent.run(query, mode="qa")
                self.assertIn(expected, result["sources"])
                for citation in result["citations"]:
                    row = result["sources"][citation["id"]]
                    self.assertIn(citation["quote"], row["content"])
                    self.assertIn("locator", row["reference"])
                self.assertEqual(result["summary"], result["citations"][0]["quote"])
        for query in ("为什么天空是蓝色的", "开关游戏选项", "核对收款金额", "天文学红移", "手机开关价格", "书籍分类"):
            self.assertEqual(agent.run(query, mode="qa")["decision"], "NO_EVIDENCE", query)

    def test_search_by_id_and_metadata(self):
        docs = self.open().list_docs()
        self.assertEqual(_filter(docs, None, "全部分类", "op03")[0]["id"], "OP03")
        self.assertEqual(_filter(docs, None, "全部分类", "GB 26860 5.3.12")[0]["id"], "WK12")
        self.assertEqual(len(_filter(docs, "builtin", "全部分类", "")), 12)
        self.assertFalse(_filter(docs, "user", "全部分类", ""))
        self.assertEqual(len(_filter(docs, None, "全部分类", "")), len(REFERENCE_DOCS))

    def test_report_and_saved_json_reference_the_same_edition(self):
        text = "演示站 101 线路转检修，请检查票面资料。"
        result = ReviewAgent(self.open()).run(text, task_type="线路停送电")
        record = as_record(result, text=text, owner="operator", task_type="线路停送电")
        snap = json.loads(record["agent_json"])
        self.assertIn("reference", snap["sources"]["OP01"])
        pdf = PdfReader(BytesIO(generate_audit_report_pdf(record, snap)))
        body = "".join(p.extract_text() for p in pdf.pages)
        self.assertIn("OP01", body)
        self.assertIn("26860", body)
        self.assertIn("7.3.4.1", body)
        links = [ann.get_object()["/A"]["/URI"] for page in pdf.pages for ann in page.get("/Annots", [])]
        self.assertTrue(any(url.endswith("#page=108") for url in links))


class ImportTests(unittest.TestCase):
    def test_text_and_json_import_are_local_and_idempotent(self):
        text = "蓝松站材料。" * 161
        self.assertEqual("".join(split_passages(text)), text)
        items, skipped = parse_file("清单.md", text.encode(), "站内", "内部第3版")
        self.assertFalse(skipped)
        self.assertTrue(all(len(item["content"]) <= 640 for item in items))
        self.assertTrue(all("内部第3版" in item["origin"] for item in items))
        raw = json.dumps([{"title": "松桥站核对", "source": "reference", "content": "核对本地材料编号。"}]).encode()
        imported, _ = parse_file("内部.json", raw, "站内")
        with tempfile.TemporaryDirectory() as folder:
            kb = KnowledgeBase("", "", db_path=Path(folder)/"import.db")
            self.assertEqual(len(kb.add_docs(items + imported, skip_duplicates=True)), len(items) + 1)
            self.assertEqual(kb.add_docs(items + imported, skip_duplicates=True), [])
            self.assertEqual(kb.search("松桥站核对")[0]["source"], "user")

    def test_pdf_pages_are_separate_and_blank_pages_are_reported(self):
        buffer = BytesIO()
        pdf = canvas.Canvas(buffer)
        for text in ["First section", "", "Third section"]:
            if text:
                pdf.drawString(82, 720, text)
            pdf.showPage()
        pdf.save()
        items, omitted = parse_file("handbook.pdf", buffer.getvalue(), "站内")
        self.assertEqual(omitted, [2])
        self.assertEqual([d["content"] for d in items], ["First section", "Third section"])
        self.assertIn("第 3 页", items[-1]["origin"])

    def test_reject_empty_oversized_and_malformed_uploads(self):
        for name, raw in (("x.txt", b""), ("x.json", b'{}'), ("x.md", b'\xff'),
                          ("x.txt", b" " * (10 * 1024 * 1024 + 1)), ("x.bin", b"abc")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                parse_file(name, raw, "内部")


if __name__ == "__main__":
    unittest.main()
