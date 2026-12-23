from review_agent import LABELS

import pandas as pd
import streamlit as st

from ui_helpers import grid_scene, section_header, empty_state


_ICONS = {
    'audit': '<path d="M9 5H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-4M9 3h6v4H9V3Zm-1 11 3 3 5-6"/>',
    'ticket': '<path d="M6 3h8l4 4v14H6V3Zm8 0v5h4M9 12h6m-6 4h6"/>',
    'qa': '<path d="M4 4h16v12H9l-5 4V4Zm4 5h8m-8 3h5"/>',
}


def navigate(page):
    st.session_state.pop("focused_audit", None)
    st.session_state.current_page = page
    st.rerun()


def render_home_page(*, get_audit_stats=None, get_audit_records=None):
    st.markdown(
        f'<div class="home-banner">{grid_scene()}<div><h1>工作台</h1>'
        '<p>导入已有票据或提交文本，查阅依据、补齐资料并留存复核意见。</p></div></div>',
        unsafe_allow_html=True,
    )
    if get_audit_stats:
        try:
            stats = get_audit_stats()
        except Exception:
            st.warning('审核统计暂时无法加载，请稍后重试。')
        else:
            with st.container(key="home-stats"):
                for col, label, value in zip(st.columns(4), ['今日审核', '累计审核', '待复核任务', '冲突 / 历史拒绝'],
                                             [stats['today'], stats['total'], stats['pending'], stats['deny']]):
                    col.metric(label, value)
            if stats["pending"] and st.button("查看待复核任务", key="home_open_reviews", icon=":material/pending_actions:"):
                st.session_state.update(open_reviews=True, hist_search="", hist_filter="全部", history_page=1)
                navigate("审核历史")
    if get_audit_records:
        try:
            unfinished = get_audit_records(limit=4, filter_decision="NEEDS_INFO", latest_only=True, open_only=True)
        except Exception:
            st.warning("待补任务暂时无法读取。")
        else:
            if unfinished:
                with st.container(border=True, key="unfinished"):
                    section_header("待补充的预审", "继续上次任务，保留每轮查证记录。")
                    for row in unfinished:
                        left, right = st.columns([4, 1], vertical_alignment="center")
                        left.text(row['command'][:65])
                        if row['operator'] == st.session_state.logged_in_user:
                            if right.button("继续补充", key="resume_" + row["record_id"], width="stretch",
                                            disabled=bool((st.session_state.get('last_audit_full') or {}).get('save_error'))):
                                st.session_state.resume_agent_record = row
                                navigate("操作审核")
                        else:
                            right.caption(row['operator'])
    section_header('开始工作')
    entries = [
        ('audit', '操作票预审 Agent', '发现票面缺项和冲突，逐字核对引用，补充材料后继续预审。', '开始预审', '操作审核', 'home_to_operation_audit'),
        ('ticket', '操作票管理', '按原文保存草稿，关联预审记录，跟踪人工审批进度。', '管理操作票', '操作票管理', 'home_to_ticket'),
        ('qa', '规程问答', '从知识库检索相关条款，为操作问题找到有据可依的答案。', '查询规程', '规程问答', 'home_to_qa'),
    ]
    for col, (icon, title, description, label, page, key) in zip(st.columns(3), entries):
        with col, st.container(border=True, key=f"entry-{icon}"):
            svg = f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{_ICONS[icon]}</svg>'
            st.markdown(f'<div class="home-module-icon">{svg}</div><div class="home-module-name">{title}</div><p class="home-action-description">{description}</p>', unsafe_allow_html=True)
            if st.button(label, type='primary' if icon == 'audit' else 'secondary', key=key, width="stretch",
                         icon=":material/arrow_forward:", icon_position="right"):
                if icon == "audit" and not (st.session_state.get("last_audit_full") or {}).get("save_error"):
                    st.session_state.last_audit_full = None
                    st.session_state.pop("selected_ticket_no", None)
                navigate(page)
    recent_col, guide_col = st.columns([1.65, 1])
    with recent_col, st.container(border=True, key="recent-audits"):
        section_header('最近审核', '近期操作指令及其审核结果。')
        load_failed = False
        try:
            records = get_audit_records(limit=5) if get_audit_records else []
        except Exception:
            st.warning('近期记录暂时无法加载。')
            records = []
            load_failed = True
        if records:
            rows = [{'操作指令': r.get('command', ''), '结果': LABELS.get(r.get('decision'), '历史记录') if r.get('agent_json') else ('历史通过' if r.get('decision') == 'ALLOW' else '历史拒绝'),
                     '审核时间': str(r.get('created_at', '')).replace('T', ' ')[:16]} for r in records]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                         column_config={'操作指令': st.column_config.TextColumn(width='stretch')})
        elif not load_failed:
            empty_state('还没有审核记录', '完成第一条操作审核后，记录会显示在这里。')
        if st.button('查看全部记录', key='home_to_audit_history', width="stretch"):
            navigate('审核历史')
    with guide_col, st.container(border=True, key="home-guide"):
        section_header('使用指南')
        st.markdown('<div class="home-checklist"><div class="home-checklist-row"><b><span class="home-step">01</span>提交材料</b><p>粘贴票面文本或从操作票记录发起。</p></div><div class="home-checklist-row"><b><span class="home-step">02</span>按需查证</b><p>展开工具调用，核查原文并补充缺项。</p></div><div class="home-checklist-row"><b><span class="home-step">03</span>复核与记录</b><p>在审核历史中登记复核意见。</p></div></div>', unsafe_allow_html=True)
        with st.container(horizontal=True, gap="small"):
            if st.button("公开案例测试", key="home_to_public", width="stretch"):
                navigate("公开案例测试")
            if st.button('打开系统配置', key='home_to_system_config', width="stretch"):
                navigate('系统配置')
