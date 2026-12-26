"""Isolated replay of public samples against the same pre-review pipeline as the app."""
import json

import streamlit as st

from agent_views import plain, show_result
from model_gateway import DeepSeek, has_key
from review_agent import LABELS
from ui_helpers import page_header, section_header
from verify_public import (BASELINE, derived_checks, expectation, load_catalog,
                           material, run_cases, source_link, summary)

STAGES = {"regression": "首批调试前", "challenge": "第二批首次测试", "process": "第三批首次测试"}


def _batch(catalog, state):
    try:
        with st.spinner("正在检查公开片段和构造票据…"):
            results = run_cases(catalog)
            derived = derived_checks(catalog)
    except Exception:
        st.error("本轮未完成，请检查本机临时目录和项目依赖。")
        return
    state.pop("public_one_result", None)
    state.public_results = {item["id"]: item for item in results}
    state.derived_results = derived


def _summary(catalog, reports, synthetic, baseline):
    totals = summary(catalog, list(reports.values()))
    for col, key, name in zip(st.columns(4), ("", "explicit", "control", "fields"),
                              ("本地回归通过", "缺陷类型与定位", "对照无误报", "字段与追问")):
        count = totals[key + "_passed"] if key else totals["passed"]
        total = totals[key] if key else totals["total"]
        col.metric(name, f"{count} / {total}")
    failed = [k for k, item in reports.items() if not item["passed"]]
    if failed:
        st.warning("未通过 · " + "、".join(failed))
    no_refs = [k for k, item in reports.items() if not item["result"]["citations"]]
    st.caption(f"匹配到内置规程的片段共 {totals['with_citations']} 条。" +
               ("以下片段未匹配规程，只按各自核对目标评分　" + "、".join(no_refs) if no_refs else ""))
    with st.expander("分批结果与首次表现"):
        st.caption("各批首次运行所用的规则版本不同。对照材料只评估是否误报，首次数据未记录字段提取分数。")
        rows = []
        for stage, label in STAGES.items():
            group = [c for c in catalog["cases"] if c["set"] == stage]
            positive = [c for c in group if c["expected"]]
            negative = [c for c in group if not c["expected"] and "state" not in c]
            caught = sum(bool(baseline[i["id"]]["issues"]) for i in positive)
            false_alarm = sum(bool(baseline[i["id"]]["issues"]) for i in negative)
            rows.append({"批次": label, "首次发现冲突": f"{caught} / {len(positive)}",
                         "首次误报": f"{false_alarm} / {len(negative)}",
                         "本轮通过": f"{sum(reports[i['id']]['passed'] for i in group)} / {len(group)}"})
        st.dataframe(rows, hide_index=True, width="stretch")
    with st.expander(f"另计 · 人工构造的票据比对 {sum(i['passed'] for i in synthetic)} / {len(synthetic)}"):
        st.caption("从两条公开片段构造票据，改变编号、人员或步骤序号，单独检查字段比对能力。")
        st.dataframe([{"原始片段": v["source_id"], "变化": v["name"], "判断": LABELS[v["decision"]],
                       "命中": "、".join(v["issues"]) or "无", "通过": v["passed"]} for v in synthetic],
                     hide_index=True, width="stretch")
    st.download_button("下载本地回归结果 JSON",
                       data=json.dumps({"catalog": catalog, "summary": totals, "results": reports,
                                        "synthetic": synthetic}, ensure_ascii=False, indent=2),
                       file_name="public-evaluation.json", mime="application/json", on_click="ignore")


def _case_selector(cases, reports):
    categories = list(dict.fromkeys(c["category"] for c in cases))
    left, right = st.columns([1, 2])
    group = left.selectbox("材料类型", ["全部"] + categories, key="public_group")
    eligible = {c["id"]: c for c in cases if group == "全部" or c["category"] == group}

    def label(key):
        if key not in eligible:
            return key
        sample = eligible[key]
        status = " · 需检查" if key in reports and not reports[key]["passed"] else ""
        excerpt = sample["excerpt"]
        if sample.get("format") == "table":
            excerpt = excerpt[0] + " · " + excerpt[1:]
        return key + status + "　" + excerpt[:32]

    selected = right.selectbox("案例编号与片段", list(eligible), format_func=label, key="public_selected")
    return eligible[selected]


def _run_one(catalog, case, model):
    try:
        with st.spinner("正在查证…"):
            result = run_cases(catalog, [case], model=model)[0]
    except Exception:
        st.error("本次复测未完成，请检查临时库和模型配置。")
        return
    st.session_state.public_one_result = {**result, "online": model is not None}


def render_public_cases_page(*, api_key, api_base_url, model_name, thinking):
    page_header("公开案例测试", "核对缺陷、误报和字段提取结果。测试使用临时库，不写入审核历史和告警。", "EVALUATION")
    try:
        catalog = load_catalog()
        baseline = json.loads(BASELINE.read_text(encoding="utf-8-sig"))
        if set(baseline) != {c["id"] for c in catalog["cases"]}:
            raise ValueError("缺少基线记录")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        st.error("样本、首次结果或来源校验记录不完整，请检查本机案例文件。")
        return
    cases = catalog["cases"]
    state = st.session_state
    stamp = catalog["verified_at"]
    if state.get("replay_stamp") != catalog["catalog_sha256"]:
        for key in ("public_one_result", "public_results", "derived_results"):
            state.pop(key, None)
        state.replay_stamp = catalog["catalog_sha256"]
    tables = [case for case in cases if case.get("pages")]
    raw_rows = sum(len(case["pages"]) for case in tables)
    section_header(f"{len(catalog['sources'])} 份来源 · {len(cases)} 个去重片段",
                   f"{stamp[:10]} 已核对来源。{raw_rows} 条表格记录合为 {len(tables)} 例。"
                   "这些片段已参与规则调试，本页仅展示回归表现。")
    run, note = st.columns([1, 2], vertical_alignment="center")
    if run.button("运行全部公开案例", key="public_run", type="primary", width="stretch"):
        _batch(catalog, state)
    note.caption("批量测试使用本地规则和资料核对卡，无需密钥，不会产生模型费用。")
    reports = state.get("public_results", {})
    if reports:
        _summary(catalog, reports, state.get("derived_results", []), baseline)
    st.divider()
    section_header("逐条核对", "原始来源用于核对样本。查证过程中检索的内置规程只用于演示。")
    case = _case_selector(cases, reports)
    selected = case["id"]
    source = catalog["sources"][case["source"]]
    with st.container(border=True):
        st.caption(case["category"] + " · " + source["agency"])
        if case.get("format") == "table":
            field, verdict, finding = st.columns([1.25, 0.7, 1.65])
            for col, label, value in (
                    (field, "检查项目", catalog["table"]["label"]),
                    (verdict, "是否执行", case["excerpt"][0]),
                    (finding, "存在问题", case["excerpt"][1:])):
                with col:
                    st.caption(label)
                    plain(value)
            with st.expander("查看输入原文与全部页码"):
                plain(material(catalog, case))
                st.caption("相同表述出现于 PDF 第 " + "、".join(map(str, case["pages"])) + " 页。")
        else:
            plain(material(catalog, case))
        page = f" · PDF 第 {case['page']} 页" if case.get("page") else ""
        st.caption(source["title"] + page)
        plain("核对目标 · " + expectation(case))
        old = baseline[selected]
        st.caption(f"{STAGES[case['set']]} · {LABELS.get(old['decision'], '无')} · {len(old['issues'])} 项冲突")
        local, online, link = st.columns(3)
        if local.button("单独运行此案例", key="public_one", width="stretch"):
            _run_one(catalog, case, None)
        ready = has_key(api_key)
        if online.button("用模型复测本条", key="public_online", disabled=not ready, width="stretch"):
            _run_one(catalog, case, DeepSeek(api_key, api_base_url, model_name, thinking))
        link.link_button("查看原始来源", source_link(catalog, case), width="stretch")
        st.caption(f"模型复测会将本条公开片段、检查结果和相关本地核对卡发往 DeepSeek，使用 {model_name}，按量计费。"
                   if ready else "模型复测需配置密钥并关闭强制离线开关。")
    single = state.get("public_one_result") or {}
    chosen = single if single.get("id") == selected else reports.get(selected)
    if chosen:
        if chosen.get("online"):
            st.caption("单条模型复测 · 结果单列，未改动批量测试成绩。")
            st.download_button("下载单条模型复测 JSON",
                               data=json.dumps({"source": source, "case": case, "input": material(catalog, case),
                                                "report": chosen}, ensure_ascii=False, indent=2),
                               file_name=f"{selected}-model.json", mime="application/json", on_click="ignore")
        if chosen["passed"]:
            st.success("本次输出符合该案例的核对目标。")
        else:
            st.error("、".join(chosen["problems"]))
        show_result(chosen["result"])
