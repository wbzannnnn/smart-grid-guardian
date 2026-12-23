"""Agent presentation shared by the current task, saved audit and Q&A."""
import html
import json

import streamlit as st

from review_agent import LABELS
from ui_helpers import status_badge, section_header


def plain(text):
    st.markdown('<div class="reading-text">' + html.escape(str(text or "—")).replace("\n", "<br>") + '</div>',
                unsafe_allow_html=True)


def badge(decision):
    tone = {"DENY": "danger", "NEEDS_INFO": "warning", "REVIEW": "info",
            "NO_EVIDENCE": "warning", "ANSWER": "success"}.get(decision, "neutral")
    return status_badge(LABELS.get(decision, "历史记录"), tone)


def show_evidence(result):
    sources = result.get("sources", {})
    cites = result.get("citations", [])
    if cites:
        section_header("原文依据", "引用来自本次查证的本地知识库快照。内置条目为演示资料。")
        for ref in cites:
            row = sources.get(ref["id"])
            if not row:
                continue
            with st.container(border=True):
                plain(f"[{row['id']}] {row['title']}  ·  " + ("内置示例" if row["source"] == "builtin" else "自定义资料"))
                plain("“" + ref["quote"] + "”")
                with st.expander("查看检索片段"):
                    plain(row["content"])
    else:
        st.info("未找到可以核验的规程原文，请补充材料或维护本地知识库。")
    with st.expander("工具调用记录 · " + str(len(result["trace"])) + " 步"):
        for i, item in enumerate(result["trace"], 1):
            plain(f"{i:02}   {item['label']}   /   {item['origin']}   ·   {item['detail']}")
            if item.get("model"):
                st.caption(f"{item['model']} · {item['tokens']} tokens")
            if item.get("result"):
                st.json(item["result"], expanded=False)


def show_result(result):
    if result["warning"]:
        st.warning(result["warning"] + " 已保留本地检查结果。")
    with st.container(border=True):
        st.markdown(badge(result["decision"]), unsafe_allow_html=True)
        plain(result["summary"])
        st.caption(f"{result['source']}  ·  {result['elapsed_seconds']:.2f} 秒  ·  "
                   f"{result['model_calls']} 次模型响应  ·  {result['tokens']} tokens")
        fields = result.get("fields", {})
        if fields:
            with st.expander("票面字段识别"):
                for key in ("设备编号候选", "初始状态", "目标状态或动作"):
                    value = fields.get(key)
                    if isinstance(value, list):
                        value = "、".join(value)
                    plain(key + " · " + (value or "未识别"))
        if result["issues"]:
            st.error("票面或规则存在冲突，需由授权人员核查原始资料。")
            signals = {s["label"]: s for s in result.get("signals", [])}
            for issue in result["issues"]:
                plain("• " + issue)
                if issue in signals:
                    item = signals[issue]
                    detail = f"（序号 {item['previous']} → {item['current']}）" if "previous" in item else ""
                    plain(f"材料第 {item['start']+1} 字起 · “{item['quote']}”" + detail)
        if result["questions"]:
            section_header("待补充资料")
            for question in result["questions"]:
                plain("• " + question)
        if result.get("suggestions"):
            section_header("可选追问")
            for question in result["suggestions"]:
                plain("• " + question)
    if result.get("delta"):
        st.info(result["delta"])
        for item in result.get("removed", []):
            plain("本轮未再命中 · " + item)
    show_evidence(result)


def show_saved(record):
    result = json.loads(record["agent_json"])
    show_result(result)
    if record.get("parent_id"):
        st.caption("上一轮预审 · " + record["parent_id"])
    if st.button("准备复核报告 PDF", key="prepare_pdf_" + record["record_id"]):
        try:
            from reports import generate_audit_report_pdf
            pdf = generate_audit_report_pdf(record, result)
        except Exception:
            st.warning("PDF 生成失败，可下载完整 JSON 查证记录。")
        else:
            st.download_button("下载复核报告 PDF", data=pdf, file_name=record["record_id"] + ".pdf",
                               mime="application/pdf", key="pdf_" + record["record_id"], on_click="ignore")
    st.download_button("下载查证记录", data=json.dumps({**record, "agent_json": result}, ensure_ascii=False, indent=2),
                       file_name=f"{record['record_id']}.json", mime="application/json",
                       key="json_" + record["record_id"])
