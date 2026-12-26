import html

import storage
from agent_views import show_saved, badge
from review_agent import LABELS

import streamlit as st

from ui_helpers import empty_state, navigate, page_header, section_header, status_badge


def _record_text(value):
    text = str(value or "暂无内容").strip()
    st.markdown(
        f'<div class="reading-text">{html.escape(text).replace(chr(10), "<br>")}</div>',
        unsafe_allow_html=True,
    )


def render_audit_history_page(*, get_audit_records, risk_label_and_color):
    page_header("审核历史", "追溯每一次操作审核，查看结论与决策依据。", "AUDIT HISTORY")

    focused = st.session_state.get("focused_audit")
    if focused:
        st.button("返回完整列表", icon=":material/arrow_back:", on_click=navigate, args=("审核历史",))
    else:
        with st.container(border=True):
            col_filter1, col_filter2, col_page = st.columns([1, 3, 1])
            with col_filter1:
                filter_result = st.selectbox(
                    "审核结果",
                    ["全部", "NEEDS_INFO", "REVIEW", "NO_EVIDENCE", "DENY", "ALLOW"],
                    format_func=lambda value: {**LABELS, "全部": "全部结果", "DENY": "规则冲突 / 历史拒绝"}[value],
                    key="hist_filter",
                )
            with col_filter2:
                search_cmd = st.text_input("搜索操作指令", placeholder="输入设备名称或指令关键词", key="hist_search")

            open_only = st.checkbox("仅看最新且未登记意见的预审", key="open_reviews")
            filters = (filter_result, search_cmd.strip(), open_only, focused)
            if st.session_state.get("history_filters") != filters:
                st.session_state.history_filters = filters
                st.session_state.history_page = 1
            with col_page:
                page = st.number_input("页码", min_value=1, step=1, key="history_page")

    try:
        rows = get_audit_records(record_id=focused, limit=1) if focused else get_audit_records(
            open_only=open_only, latest_only=open_only,
            limit=21,
            offset=(page - 1) * 20,
            filter_decision=filter_result,
            search_cmd=search_cmd.strip(),
        )
    except Exception:
        st.error("历史记录暂时读取失败，请稍后重试。")
        return

    latest = st.session_state.get("last_audit_full") or {}
    if latest.get("save_error"):
        st.warning("有一份报告尚未保存。请返回操作审核页面重试保存。")

    filtered = rows[:20]

    def previous_page():
        st.session_state.history_page = max(1, st.session_state.history_page - 1)

    def next_page():
        st.session_state.history_page += 1

    if not focused:
        list_info, previous_col, next_col = st.columns([4, 1, 1], vertical_alignment="center")
        list_info.caption(f"第 {page} 页 · 本页 {len(filtered)} 条 · 按最新审核排序")
        previous_col.button("上一页", on_click=previous_page, disabled=page <= 1, width="stretch", key="history_previous")
        next_col.button("下一页", on_click=next_page, disabled=len(rows) <= 20, width="stretch")

    if not filtered:
        empty_state("暂无符合条件的审核记录", "调整筛选条件或页码，也可以返回操作审核开始新的审核。")
    else:
        for position, record in enumerate(filtered):
            result = record.get("result") or record.get("decision", "DENY")
            allowed = result == "ALLOW"
            risk = record.get("risk_level", "MEDIUM")
            risk_name, _ = risk_label_and_color(risk)
            risk_tone = {"LOW": "success", "MEDIUM": "warning", "HIGH": "danger"}.get(risk, "neutral")
            display_time = str(record.get("created_at", "") or record.get("timestamp", ""))[:19].replace("T", " ")
            record_id = str(record.get("record_id", "") or record.get("ticket_no", ""))

            with st.container(border=True, key="archive-" + record_id):
                record_main, record_status = st.columns([4, 1])
                with record_main:
                    command = record.get("command", "") or ""
                    _record_text(command if focused or len(command) <= 140 else command[:140] + "…")
                    st.caption(" · ".join(str(value) for value in [
                        display_time or "时间未记录",
                        record.get("task_type") or "任务类型未记录",
                        record.get("operator") or "操作员未记录",
                    ]))
                with record_status:
                    if record.get("agent_json"):
                        st.markdown(badge(result), unsafe_allow_html=True)
                        st.caption("已有新版本" if record.get("child_id") else "已登记意见" if record.get("reviewer") else "未登记意见")
                    else:
                        st.markdown(status_badge("历史通过" if allowed else "历史拒绝", "neutral")
                                    + " " + status_badge(risk_name, risk_tone), unsafe_allow_html=True)
                # Prefetch the first detail only. Load other records when explicitly expanded.
                lazy = position > 0
                with st.expander("查看完整详情", expanded=bool(focused), key=("focus_" if focused else "detail_") + record_id,
                                 on_change="rerun" if lazy else "ignore") as detail:
                    if lazy and not detail.open:
                        continue
                    st.caption("审核编号 · " + record_id)
                    if not focused and len(command) > 140:
                        _record_text(command)
                    if record.get("agent_json"):
                        if record.get("parent_id") and st.button("查看上一轮", key="parent_" + record_id):
                            st.session_state.focused_audit = record["parent_id"]
                            st.rerun()
                        if record.get("ticket_no"):
                            st.text("关联票据 · " + record["ticket_no"])
                        if record.get("child_id"):
                            if st.button("查看下一轮", key="child_" + record_id):
                                st.session_state.focused_audit = record["child_id"]
                                st.rerun()
                        elif record["operator"] == st.session_state.logged_in_user:
                            if st.button("继续补充资料", key="again_" + record_id, disabled=bool(latest.get("save_error"))):
                                st.session_state.resume_agent_record = record
                                st.session_state.current_page = "操作审核"
                                st.rerun()
                        if record.get("reviewer"):
                            st.text("复核人 · " + record["reviewer"] + " · " + record["reviewed_at"][:19])
                            _record_text(record["review_note"])
                        elif not record.get("child_id") and st.session_state.user_role == "管理员":
                            with st.form("note_form_" + record_id):
                                note = st.text_input("人工复核意见", key="note_" + record_id, max_chars=1000)
                                st.caption("仅登记意见，不会改变原始预审、告警或操作票状态。")
                                if st.form_submit_button("登记复核意见"):
                                    try:
                                        storage.add_review(record_id, st.session_state.logged_in_user, note)
                                    except (ValueError, PermissionError) as error:
                                        st.error(str(error))
                                    else:
                                        st.rerun()
                        try:
                            show_saved(record)
                        except (KeyError, ValueError, TypeError, AttributeError):
                            st.warning("查证快照不可用，以下为留存的文字记录。")
                            _record_text(record["decision_text"])
                            _record_text(record["rag_context"])
                        continue
                    meta_cols = st.columns(3)
                    for col, label, value in zip(
                        meta_cols,
                        ["审核编号", "操作票号", "决策置信度"],
                        [record_id or "—", record.get("ticket_no") or "—", f"{record.get('confidence', 80)}%"],
                    ):
                        with col:
                            st.caption(label)
                            st.text(str(value))

                    summary_col, measures_col = st.columns(2)
                    with summary_col:
                        st.markdown("**违反规则**")
                        _record_text(record.get("violations", "无"))
                    with measures_col:
                        st.markdown("**建议措施**")
                        _record_text(record.get("measures", "无"))

                    section_header("多智能体审核意见")
                    agent_tabs = st.tabs(["审核员", "红队分析", "蓝队分析", "规程专家", "最终决策"])
                    for tab, field in zip(agent_tabs, ["auditor_text", "red_text", "blue_text", "expert_text", "decision_text"]):
                        with tab:
                            _record_text(record.get(field, ""))
                    if record.get("rag_context"):
                        st.markdown("**规程依据**")
                        _record_text(record["rag_context"])

    st.button("返回操作审核", on_click=navigate, args=("操作审核",))
