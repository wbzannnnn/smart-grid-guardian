"""Reproducible agent acceptance checks with synthetic fixtures and no business data."""
import argparse
import json
import os
import tempfile
from pathlib import Path

from knowledge_catalog import WORKSPACE_DOCS
from knowledge_base import KnowledgeBase
from model_gateway import DeepSeek, has_key
from review_agent import ReviewAgent
from review_tools import ticket_material


def verify(online=False):
    client = None
    if online:
        key = os.getenv("DEEPSEEK_API_KEY", "")
        if not has_key(key):
            raise SystemExit("请通过环境变量 DEEPSEEK_API_KEY 提供密钥，在线验收不会读取本地配置文件。")
        client = DeepSeek(key, thinking=os.getenv("DEEPSEEK_THINKING", "disabled"))
    ticket = dict(ticket_no="T-DEMO", command="演示站 101 线路由运行转检修，核对操作票编号。",
                  station_name="演示站", equipment_name="线路", equipment_no="102",
                  current_status="运行", target_status="检修", operator="甲", supervisor="乙",
                  steps=json.dumps([{"operation": "核对票面字段"}]))
    cases = [
        ("缺项追问", "演示站 101 线路转检修，请检查票面资料。", "NEEDS_INFO", {"task_type": "线路停送电"}),
        ("补充材料", "演示站 101 线路转检修，初始状态为运行，监护人李工。", "REVIEW", {}),
        ("原票冲突", ticket_material(ticket), "DENY", {"ticket": ticket}),
        ("文本冲突", "演示站 101 线路无票操作断路器。", "DENY", {}),
        ("规程来源", "操作票中设备标识需要哪些信息？", "ANSWER", {"mode": "qa"}),
        ("无关问题", "天文学中的红移是什么？", "NO_EVIDENCE", {"mode": "qa"}),
    ]
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        kb = KnowledgeBase("", "", db_path=Path(tmp) / "demo.db", builtin_docs=WORKSPACE_DOCS)
        engine = ReviewAgent(kb, client)
        for name, text, expected, options in cases:
            r = engine.run(text, **options)
            calls = [i["action"] for i in r["trace"] if i["origin"] == "模型"]
            checked = all(c["quote"] in r["sources"][c["id"]]["content"] for c in r["citations"])
            passed = r["decision"] == expected and checked
            if name == "缺项追问":
                passed = passed and len(r["questions"]) == 2 and any(
                    "监护" in r["sources"][ref["id"]]["content"] for ref in r["citations"])
            if expected != "NO_EVIDENCE":
                passed = passed and bool(r["citations"])
                if online:
                    passed = passed and r["source"] == "模型查证" and "read" in calls and "search" in calls
                    if "ticket" in options:
                        passed = passed and "compare" in calls
            else:
                passed = passed and not r["citations"] and not r["warning"]
                if online:
                    passed = passed and calls.count("search") >= 2
            if not passed:
                failures.append(name)
            print(json.dumps(dict(case=name, passed=passed, result=r["decision"], source=r["source"],
                                  seconds=r["elapsed_seconds"], tokens=r["tokens"], calls=calls,
                                  documents=[c["id"] for c in r["citations"]], warning=r["warning"]),
                             ensure_ascii=False))
    if failures:
        raise SystemExit("未通过：" + "、".join(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--online", action="store_true", help="使用真实模型，仅发送六组虚构材料及演示规程")
    verify(parser.parse_args().online)
