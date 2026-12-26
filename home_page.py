"""The workspace keeps the main action and the user's outstanding work in view."""
from datetime import datetime
import html

import streamlit as st

from agent_views import badge
from ui_helpers import empty_state, navigate, section_header, status_badge


def _begin():
    state = st.session_state
    if not (state.get("last_audit_full") or {}).get("save_error"):
        state.last_audit_full = None
        state.pop("selected_ticket_no", None)
    navigate("操作审核")


def _pending_reviews():
    st.session_state.update(open_reviews=True, hist_search="", hist_filter="全部", history_page=1)
    navigate("审核历史")


def _resume(record):
    st.session_state.resume_agent_record = record
    navigate("操作审核")


def _welcome(stats):
    hour = datetime.now().hour
    greeting = "早上好" if 5 <= hour < 12 else "下午好" if 12 <= hour < 18 else "晚上好"
    state = st.session_state
    name = html.escape(str(state.display_name or state.logged_in_user))
    needs_save = (state.get("last_audit_full") or {}).get("save_error")
    if needs_save:
        message = "有一份预审报告尚未保存，请先返回报告重试。"
    elif stats and stats["pending"]:
        message = f'有 {stats["pending"]} 份预审尚未登记复核意见。'
    else:
        message = "提交操作票，核对缺项与冲突，查阅每条结论的原文依据。"
    with st.container(key="welcome"):
        st.markdown(
            f'<div class="welcome-title"><h1>{greeting}，{name}</h1><p>{message}</p></div>',
            unsafe_allow_html=True,
        )
        with st.container(horizontal=True, key="hero-actions"):
            st.button("返回报告" if needs_save else "开始预审", icon=":material/arrow_forward:",
                      icon_position="right", key="home_to_operation_audit", on_click=_begin, type="primary")
            if stats and stats["pending"]:
                st.button("查看待复核任务", key="home_open_reviews", on_click=_pending_reviews)
            else:
                st.button("查看审核历史", key="hero_history", on_click=navigate, args=("审核历史",))


_ICONS = {
    "today": '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4m8-4v4M9 15l2 2 4-4"/>',
    "total": '<path d="m12 2 10 5-10 5L2 7zM2 12l10 5 10-5M2 17l10 5 10-5"/>',
    "pending": '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
    "deny": '<path d="M10.2 4a2.1 2.1 0 0 1 3.6 0l8 14A2 2 0 0 1 20 21H4a2 2 0 0 1-1.8-3ZM12 9v4m0 4h.01"/>',
}


def _metrics(stats):
    metrics = (
        ("今日预审", "today"),
        ("累计预审", "total"),
        ("待复核任务", "pending"),
        ("冲突及历史拒绝", "deny"),
    )
    with st.container(key="home-stats"):
        for col, (label, key) in zip(st.columns(4), metrics):
            with col:
                value = f"{stats[key]:,}" if stats else "—"
                st.markdown(
                    f'<div class="stat stat-{key}"><span class="stat-icon"><svg viewBox="0 0 24 24">{_ICONS[key]}</svg></span>'
                    f'<div><div class="stat-label">{label}</div><div class="stat-count">{value}</div></div></div>',
                    unsafe_allow_html=True,
                )


def _shortcuts():
    with st.container(key="shortcuts", border=True):
        section_header("快捷入口")
        for label, icon, key, page in (
            ("操作票管理", "description", "home_to_ticket", "操作票管理"),
            ("规程问答", "forum", "home_to_qa", "规程问答"),
            ("公开案例测试", "science", "home_to_public", "公开案例测试"),
            ("系统配置", "tune", "home_to_system_config", "系统配置"),
        ):
            st.button(label, icon=f":material/{icon}:", key=key, on_click=navigate, args=(page,),
                      width="stretch", type="tertiary")


def _queue(records, unfinished):
    """Pin open tasks above recent work. A task is listed only once."""
    pinned = {row["record_id"] for row in unfinished}
    others = [r for r in records or [] if r["record_id"] not in pinned]
    with st.container(key="recent-audits", border=True):
        with st.container(horizontal=True, vertical_alignment="center", key="recent-heading"):
            section_header("待办与最近预审" if unfinished else "最近预审")
            st.button("查看全部", key="home_to_audit_history", icon=":material/arrow_forward:",
                      icon_position="right", type="tertiary", on_click=navigate, args=("审核历史",))
        if records is None:
            st.warning("近期记录暂时无法加载。")
        elif not records and not unfinished:
            empty_state("还没有预审记录", "提交材料后，预审结果和复核进度会显示在这里。")
        for row in (unfinished + others)[:5]:
            rid = row["record_id"]
            decision = row.get("decision")
            mine = row.get("operator") == st.session_state.logged_in_user
            resume = rid in pinned and mine
            mark = badge(decision) if row.get("agent_json") else status_badge(
                "历史通过" if decision == "ALLOW" else "历史拒绝")
            if row.get("reviewer"):
                mark = status_badge("已登记意见", "success") if decision == "REVIEW" else mark
            command = html.escape(" ".join(str(row.get("command") or "未填写指令").split())[:100])
            time = str(row.get("created_at") or row.get("timestamp") or "")[5:16].replace("T", " ")
            info = html.escape(" · ".join(s for s in (time, row.get("task_type"), row.get("operator")) if s))
            with st.container(horizontal=True, vertical_alignment="center", key="recent-" + rid):
                st.markdown(
                    f'<div class="recent-line"><div><div class="recent-command">{command}</div>'
                    f'<small>{info}</small></div>{"" if resume else mark}</div>', unsafe_allow_html=True,
                )
                if resume:
                    st.button("继续补充", key="resume_" + rid, on_click=_resume, args=(row,),
                              icon=":material/edit_note:", type="tertiary",
                              disabled=bool((st.session_state.get("last_audit_full") or {}).get("save_error")))
                else:
                    st.button("查看详情", key="open_" + rid, type="tertiary", icon=":material/chevron_right:",
                              on_click=navigate, args=("审核历史",), kwargs={"focus": rid})


def render_home_page(*, get_audit_stats, get_audit_records):
    try:
        stats = get_audit_stats()
    except Exception:
        stats = None
    _welcome(stats)
    _metrics(stats)
    if stats is None:
        st.warning("审核统计暂时无法加载，请稍后重试。")
    try:
        unfinished = get_audit_records(limit=4, filter_decision="NEEDS_INFO", latest_only=True, open_only=True)
    except Exception:
        unfinished = []
        st.warning("待补任务暂时无法读取。")
    try:
        records = get_audit_records(limit=5, latest_only=True)
    except Exception:
        records = None
    recent, entries = st.columns([1.95, 1])
    with recent:
        _queue(records, unfinished)
    with entries:
        _shortcuts()
