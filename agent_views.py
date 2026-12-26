"""Agent presentation shared by the current task, saved audit and Q&A."""
import html
import json

import streamlit as st

from knowledge_catalog import KINDS, official_url
from review_agent import LABELS
from ui_helpers import status_badge, section_header


def plain(text):
    st.markdown('<div class="reading-text">' + html.escape(str(text or "—")).replace("\n", "<br>") + '</div>',
                unsafe_allow_html=True)


def badge(decision):
    tone = {"DENY": "danger", "NEEDS_INFO": "warning", "REVIEW": "info",
            "NO_EVIDENCE": "warning", "ANSWER": "success"}.get(decision, "neutral")
    return status_badge(LABELS.get(decision, "历史记录"), tone)


def live_progress(label):
    """Replace the current status with the latest real tool event, without growing the page."""
    slot = st.empty()

    def update(event):
        stage = html.escape(str(event).split(" · ", 1)[0][:60])
        slot.markdown(f'<div class="checking" role="status"><i></i>{stage}…</div>', unsafe_allow_html=True)

    update(label)
    return update


def reference_line(row, *, show_locator=True):
    """Render citation links only for packaged government references, never for imports."""
    if row.get("source") == "user":
        return ('<div class="reference-meta">' + html.escape(row["origin"]) + '</div>'
                if row.get("origin") else "")
    ref = row.get("reference")
    if row.get("source") != "reference" or not ref:
        return ""
    label = html.escape(ref["version"] + (" · " + ref["locator"] if show_locator else ""))
    title = html.escape(ref["title"])
    links = []
    for key, text in (("url", "查阅来源 ↗"), ("index", "发布信息 ↗")):
        url = ref.get(key)
        if key == "url" and url and show_locator and ref.get("page"):
            url = url.split("#")[0] + f"#page={ref['page']}"
            text = f"查看 PDF 第 {ref['page']} 页 ↗"
        if official_url(url):
            links.append(f'<a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer">{text}</a>')
    return (f'<div class="reference-meta"><strong>{title}</strong><div>{label}</div>'
            f'<div class="reference-links">{"".join(links)}</div></div>')


def show_evidence(result, trace_key=None):
    sources = result.get("sources", {})
    refs = [(sources[ref["id"]], ref) for ref in result.get("citations", []) if ref["id"] in sources]
    if refs:
        with st.container(border=True):
            section_header("查证依据", "下方引文来自本轮知识库快照。核对卡由项目整理，不是法规原文。")
            for row, ref in refs:
                origin = KINDS.get(row["source"], "历史材料")
                title = html.escape(str(row["title"]))
                number = html.escape(str(row["id"]))
                quote = html.escape(str(ref["quote"]))
                block = "" if result.get("summary") == ref["quote"] else f"<div>{quote}</div>"
                st.markdown(
                    f'<article class="source-quote"><small>{number} · {origin}</small>'
                    f'<strong>{title}</strong>{block}</article>{reference_line(row)}',
                    unsafe_allow_html=True,
                )
                if row.get("reference"):
                    st.caption(row["reference"]["scope"])
                if row["content"] != ref["quote"]:
                    with st.expander("查看检索片段", type="compact"):
                        plain(row["content"])
    else:
        st.info("未找到可以核验的规程原文，请补充材料或维护本地知识库。")
    # Tool traces can contain full document snapshots. Do not send hidden JSON on first paint.
    with st.expander("工具调用记录 · " + str(len(result["trace"])) + " 步",
                     icon=":material/route:", on_change="rerun", key=trace_key) as trace:
        if not trace.open:
            return
        for i, item in enumerate(result["trace"], 1):
            label = html.escape(str(item["label"]))
            origin = html.escape(str(item["origin"]))
            detail = html.escape(str(item["detail"]))
            st.markdown(f'<div class="tool-event"><span>{i:02}</span><b>{label}</b> · {origin}'
                        f'<div>{detail}</div></div>', unsafe_allow_html=True)
            if item.get("model"):
                st.caption(f"{item['model']} · {item['tokens']} tokens")
            if item.get("result"):
                st.json(item["result"], expanded=False)


def show_result(result, *, with_evidence=True, record_id=None):
    if result["warning"]:
        st.warning(result["warning"] + " 已保留本地检查结果。")
    with st.container(border=True):
        elapsed = result["elapsed_seconds"]
        duration = "少于 0.01 秒" if elapsed < 0.01 else f"{elapsed:.2f} 秒"
        meta = f"{result['source']}  ·  {duration}"
        if result["model_calls"]:
            meta += f"  ·  {result['model_calls']} 次模型响应  ·  {result['tokens']} tokens"
        mark = badge(result["decision"])
        if record_id:
            mark = f'<div class="review-outcome" data-result="{html.escape(record_id)}">{mark}</div>'
        st.markdown(f'<div class="outcome-heading">{mark}<small>{html.escape(meta)}</small></div>',
                    unsafe_allow_html=True)
        plain(result["summary"])
        if result["issues"]:
            st.error("票面或规则存在冲突，需由授权人员核查原始资料。")
            signals = {s["label"]: s for s in result.get("signals", [])}
            for issue in result["issues"]:
                plain("• " + issue)
                if issue in signals:
                    item = signals[issue]
                    detail = f"（序号 {item['previous']} → {item['current']}）" if "previous" in item else ""
                    plain(f"材料第 {item['start']+1} 字起 · “{item['quote']}”" + detail)
        for name, label in (("questions", "需要补齐的内容"), ("suggestions", "可选追问")):
            if result.get(name):
                questions = "".join(f'<li>{html.escape(str(q))}</li>' for q in result[name])
                st.markdown(f'<div class="result-list"><strong>{label}</strong><ol>{questions}</ol></div>',
                            unsafe_allow_html=True)
        fields = result.get("fields", {})
        if fields:
            with st.expander("票面字段识别", type="compact"):
                for key in ("设备编号候选", "初始状态", "目标状态或动作"):
                    value = fields.get(key)
                    if isinstance(value, list):
                        value = "、".join(value)
                    plain(key + " · " + (value or "未识别"))
    if result.get("delta"):
        st.info(result["delta"])
        if result.get("removed"):
            with st.expander("查看本轮未再命中的项目", type="compact"):
                for item in result["removed"]:
                    plain(item)
    if with_evidence:
        show_evidence(result)


def show_saved(record):
    result = json.loads(record["agent_json"])
    show_result(result, with_evidence=False)
    show_evidence(result, trace_key="trace_" + record["record_id"])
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
                       key="json_" + record["record_id"], on_click="ignore")
