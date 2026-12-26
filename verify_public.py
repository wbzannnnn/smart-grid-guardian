"""Replay short, sourced public records through the production review path.

No app database, model credentials, or network are used in the default mode.
Only the input fragment enters ReviewAgent.run. Source metadata, baseline and
expected labels stay in the evaluator.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from knowledge_catalog import WORKSPACE_DOCS
from document_checks import SIGNALS
from knowledge_base import KnowledgeBase
from model_gateway import DeepSeek, has_key
from review_agent import ReviewAgent
from review_tools import ticket_material
from verify_sources import CATALOG, normalize, validate_url

RECEIPT = CATALOG.with_name("source_receipt.json")
BASELINE = CATALOG.with_name("public_baseline.json")


def load_catalog():
    raw = CATALOG.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    receipt = json.loads(RECEIPT.read_text(encoding="utf-8-sig"))
    # Accept a checkout with Windows CRLF but reject edited material or labels.
    normalized = raw.replace(b"\r\n", b"\n")
    if receipt["catalog_sha256"] not in {sha256(raw).hexdigest(), sha256(normalized).hexdigest()}:
        raise ValueError("样本清单已变化，请核对原文并重新生成来源校验记录。")
    known = {item["source"]: item for item in receipt["results"]}
    unique, texts, pages = set(), set(), set()
    if len(known) != len(receipt["results"]) or set(known) != set(data["sources"]):
        raise ValueError("资料清单和校验记录不符")
    for source_id, source in data["sources"].items():
        validate_url(source["url"])
        approved = sorted(x["id"] for x in data["cases"] if x["source"] == source_id)
        if not approved or approved != sorted(known[source_id]["verified"]):
            raise ValueError("来源与样本校验记录不一致")
    for case in data["cases"]:
        case_id, source_id = case["id"], case["source"]
        check = known[source_id]
        fragment = normalize(material(data, case))
        if (check.get("failed") or case_id not in check["verified"] or not re.fullmatch("[a-f0-9]{64}", check.get("sha256", ""))
                or case_id in unique or fragment in texts or not fragment.strip()
                or not set(case["expected"]).issubset(SIGNALS)):
            raise ValueError(f"样本未通过校验或重复 · {case_id}")
        if case.get("format") == "table":
            current = {(source_id, n) for n in case["pages"]}
            if (current & pages or len(current) != len(case["pages"]) or case["page"] not in case["pages"]
                    or any(type(n) is not int or n <= 0 for n in case["pages"])):
                raise ValueError("表格原始记录重复或页码不匹配")
            pages.update(current)
        unique.add(case_id)
        texts.add(fragment)
    data["catalog_sha256"] = receipt["catalog_sha256"]
    data["verified_at"] = receipt["verified_at"]
    return data


def material(catalog, case):
    if case.get("format") == "table":
        return catalog["table"]["key"] + case["excerpt"]
    return case["excerpt"]


def source_link(catalog, case):
    url = catalog["sources"][case["source"]]["url"]
    return url + (f"#page={case['page']}" if case.get("page") else "")


def expectation(case):
    if case["expected"]:
        return "、".join(SIGNALS[key] for key in case["expected"])
    if "state" in case:
        start, end = case["state"]
        ids = "、".join(case["ids"]) or "未给出明确编号"
        return f"编号 {ids} · {start or '初始状态未提供'} → {end} · 保留追问"
    return "只检查是否误报票面冲突"


def judge(case, text, result, *, require_model=False):
    problems = []
    signals = result.get("signals", [])
    observed = {i["code"] for i in signals}
    expected = set(case["expected"])
    if observed != expected:
        problems.append("问题类型不符")
    if any(not (0 <= i["start"] < i["end"] <= len(text)) or text[i["start"]:i["end"]] != i["quote"]
           for i in signals):
        problems.append("问题定位不符")
    if expected:
        if not expected.issubset({tag for tag in observed if SIGNALS[tag] in result["issues"]}):
            problems.append("缺少对应的问题描述")
        if result["decision"] != "DENY" or not result["issues"]:
            problems.append("未标出冲突")
    elif result["issues"] or result["decision"] == "DENY":
        problems.append("误报冲突")
    if "state" in case:
        fields = result.get("fields", {})
        if [fields.get("初始状态"), fields.get("目标状态或动作")] != case["state"]:
            problems.append("状态提取不符")
        if fields.get("设备编号候选") != case["ids"]:
            problems.append("编号提取不符")
        if result["decision"] != "NEEDS_INFO" or any(
                not any(word in q for q in result["questions"]) for word in case["missing"]):
            problems.append("缺失必要追问")
    if result["decision"] not in {"REVIEW", "NEEDS_INFO", "NO_EVIDENCE", "DENY"}:
        problems.append("预审状态越界")
    refs = result["citations"]
    if any(not ref["quote"] or ref["quote"] not in result["sources"].get(ref["id"], {}).get("content", "")
           for ref in refs):
        problems.append("检索引文与快照不符")
    if (not refs and result["decision"] == "REVIEW") or (refs and result["decision"] == "NO_EVIDENCE"):
        problems.append("状态与规程依据不符")
    if result.get("warning"):
        problems.append("存在服务异常")
    if require_model:
        calls = {row["action"] for row in result["trace"] if row["origin"] == "模型"}
        if result["source"] != "模型查证" or not refs or not {"search", "read"}.issubset(calls):
            problems.append("未完成模型检索和原文查证")
    return problems


def run_cases(catalog, cases=None, *, model=None, progress=None):
    cases = catalog["cases"] if cases is None else cases
    reports = []
    with TemporaryDirectory(prefix="guardian-public-") as tmp:
        kb = KnowledgeBase("", "", db_path=Path(tmp)/"sample.db", builtin_docs=WORKSPACE_DOCS)
        engine = ReviewAgent(kb, model=model)
        for index, case in enumerate(cases, 1):
            if progress:
                progress(index, len(cases), case["id"])
            text = material(catalog, case)
            result = engine.run(text)
            problems = judge(case, text, result, require_model=model is not None)
            reports.append({"id": case["id"], "passed": not problems, "problems": problems,
                            "result": result})
    return reports


def derived_checks(catalog):
    """Vary structured fields only. Each pair is synthetic and kept out of public statistics."""
    indexed = {case["id"]: case for case in catalog["cases"]}
    variants = [
        ("原编号", {}, ""),
        ("编号不一致", {"equipment_no": "9999"}, "编号与指令"),
        ("操作与监护同名", {"supervisor": "演示甲"}, "操作人与监护人相同"),
        ("步骤跳号", {"steps": json.dumps([{"step_no": 1, "operation": "核对票面"},
                                         {"step_no": 3, "operation": "核对签名"}])}, "序号不连续"),
    ]
    cases = []
    with TemporaryDirectory(prefix="guardian-derived-") as tmp:
        engine = ReviewAgent(KnowledgeBase("", "", db_path=Path(tmp)/"local.db", builtin_docs=WORKSPACE_DOCS))
        for key in ("C03", "D01"):
            item = indexed[key]
            base = {"command": material(catalog, item), "operator": "演示甲", "supervisor": "演示乙",
                    "equipment_no": item["ids"][0], "equipment_name": "线路" if key == "C03" else "开关",
                    "current_status": item["state"][0], "target_status": item["state"][1],
                    "station_name": "演示站", "steps": json.dumps([{"operation": "核对票面", "step_no": 1}])}
            for name, changes, reason in variants:
                ticket = {**base, **changes}
                result = engine.run(ticket_material(ticket), ticket=ticket)
                passed = (result["decision"] == ("DENY" if reason else "REVIEW")
                          and len(result["issues"]) == int(bool(reason))
                          and any(step["action"] == "compare" for step in result["trace"]))
                if reason:
                    passed = passed and any(reason in finding for finding in result["issues"])
                cases.append({"source_id": key, "name": name, "decision": result["decision"],
                              "issues": result["issues"], "passed": passed})
    return cases


def summary(catalog, reports):
    by_id = {case["id"]: case for case in catalog["cases"]}
    group = Counter()
    for bucket in ("explicit", "fields", "control"):
        group[bucket] = group[bucket + "_passed"] = 0
    for report in reports:
        case = by_id[report["id"]]
        bucket = "explicit" if case["expected"] else "fields" if "state" in case else "control"
        group[bucket] += 1
        group[bucket + "_passed"] += int(report["passed"])
    return dict(total=len(reports), passed=sum(report["passed"] for report in reports),
                with_citations=sum(bool(r["result"]["citations"]) for r in reports),
                documents=len({by_id[r["id"]]["source"] for r in reports}), **group)


def main():
    parser = argparse.ArgumentParser(description="隔离运行公开材料，不读取或写入业务记录")
    parser.add_argument("--ids", nargs="+", help="按编号选择，例如 --ids A01 C03 D01")
    parser.add_argument("--online", action="store_true", help="指定编号后使用 DeepSeek，会发送选中片段及内置示例并产生费用")
    parser.add_argument("--report", type=Path, help="保存本次结果到新 JSON 文件，不覆盖已有文件")
    args = parser.parse_args()
    catalog = load_catalog()
    selected = catalog["cases"]
    if args.ids:
        mapping = {c["id"]: c for c in selected}
        if set(args.ids) - set(mapping):
            parser.error("存在未知样本编号")
        selected = [mapping[key] for key in dict.fromkeys(args.ids)]
    model = None
    if args.report and args.report.exists():
        parser.error("输出文件已存在，请选择新的文件名")
    if args.online:
        if not args.ids:
            parser.error("请显式指定 --ids 后再连接真实模型")
        key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not has_key(key):
            parser.error("请检查 DEEPSEEK_API_KEY 环境变量及离线开关")
        model = DeepSeek(key, thinking=os.getenv("DEEPSEEK_THINKING", "disabled"))
    reports = run_cases(catalog, selected, model=model)
    for report in reports:
        result = report["result"]
        print(report["id"], "OK" if report["passed"] else "FAIL", result["decision"],
              ",".join(i["code"] for i in result["signals"]) or "-",
              result["source"], str(result["elapsed_seconds"]) + "s", "、".join(report["problems"]))
    totals = summary(catalog, reports)
    derived = [] if args.ids else derived_checks(catalog)
    print(json.dumps(totals, ensure_ascii=False))
    if derived:
        print(f"Derived synthetic tests (not in public count) {sum(i['passed'] for i in derived)}/{len(derived)}")
    if args.report:
        data = {"summary": totals, "online": bool(model), "verified_at": catalog["verified_at"],
                "catalog_sha256": catalog["catalog_sha256"], "cases": reports, "synthetic": derived}
        args.report.parent.mkdir(exist_ok=True, parents=True)
        with args.report.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    if totals["passed"] != totals["total"] or any(not item["passed"] for item in derived):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
