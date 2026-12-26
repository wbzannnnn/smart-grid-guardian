"""Shared, role-aware navigation. Page transitions happen in the widget callback."""
from datetime import datetime
import html
import os
from pathlib import Path

import streamlit as st

from model_gateway import has_key
from ui_helpers import brand, navigate

_GROUPS = (
    ("工作空间", (
        ("home", "工作台", "space_dashboard"),
        ("操作审核", "预审 Agent", "fact_check"),
        ("审核历史", "审核历史", "history"),
        ("操作票管理", "操作票管理", "description"),
        ("规程问答", "规程问答", "forum"),
    )),
    ("数据与知识", (
        ("告警中心", "告警中心", "notifications_none"),
        ("统计分析", "统计分析", "bar_chart"),
        ("知识库管理", "知识库管理", "menu_book"),
        ("公开案例测试", "公开案例测试", "science"),
    )),
    ("系统", (
        ("系统配置", "系统配置", "tune"),
        ("用户管理", "用户管理", "group"),
    )),
)
_PAGES = {key: (group, label) for group, items in _GROUPS for key, label, _ in items}


def view_key():
    # Streamlit collapses non-ASCII characters in generated CSS classes.
    return "view-" + next((icon for _, items in _GROUPS for key, _, icon in items
                           if key == st.session_state.current_page), "other")


def render_app_header():
    group, title = _PAGES.get(st.session_state.current_page, ("工作空间", "工作台"))
    date = datetime.now()
    if os.getenv("SMART_GRID_DEMO") == "1":
        group = "演示空间"
    weekday = "一二三四五六日"[date.weekday()]
    st.markdown(
        f'<div class="workspace-topbar"><div class="workspace-breadcrumb">{group}'
        f'<span>／</span><strong>{title}</strong></div>'
        '<div class="workspace-tools">'
        '<button class="jump-button" type="button" aria-haspopup="dialog" aria-label="快速跳转">'
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">'
        '<circle cx="10" cy="10" r="6.8"/><path d="m15 15 6 6"/></svg>快速跳转<kbd>Ctrl K</kbd></button>'
        f'<time datetime="{date:%Y-%m-%d}">{date.month}月{date.day}日&nbsp; 星期{weekday}</time>'
        '</div></div>', unsafe_allow_html=True,
    )


def render_sidebar(*, effective_api_key: str, app_version: str):
    state = st.session_state
    with st.sidebar:
        st.markdown(f'<div class="sidebar-brand">{brand()}</div>', unsafe_allow_html=True)
        for group, items in _GROUPS:
            st.markdown(f'<div class="nav-section-label">{group}</div>', unsafe_allow_html=True)
            for key, label, icon in items:
                if key == "用户管理" and state.user_role != "管理员":
                    continue
                st.button(label, icon=f":material/{icon}:", width="stretch", key="nav_" + key,
                          type="primary" if state.current_page == key else "secondary",
                          on_click=navigate, args=(key,))
        status = "模型已配置" if has_key(effective_api_key) else "本地筛查模式"
        name = str(state.display_name or state.logged_in_user or "用户")
        workspace = "本机演示数据" if os.getenv("SMART_GRID_DEMO") == "1" else "本机工作空间"
        station = html.escape(str(state.get("station_name") or workspace))
        st.markdown(
            f'<div class="sidebar-environment"><span class="mode-dot"></span>{status}'
            f'<small>{station} · {html.escape(app_version)}</small></div>', unsafe_allow_html=True,
        )
        with st.container(key="account", horizontal=True, vertical_alignment="center", gap="small"):
            st.markdown(
                f'<div class="sidebar-account"><span class="account-avatar">{html.escape(name[:1])}</span>'
                f'<div><div class="account-name">{html.escape(name)}</div>'
                f'<div class="account-role">{html.escape(state.user_role)}</div></div></div>',
                unsafe_allow_html=True,
            )
            st.button("退出登录", icon=":material/logout:", key="header_logout", help="退出登录",
                      on_click=st.session_state.clear, type="tertiary")


def render_interactions():
    # This local script receives no content from tickets, models or user input.
    script = Path(__file__).with_name("assets") / "workspace.js"
    st.html('<span hidden class="workspace-hooks"></span><script>' + script.read_text(encoding="utf-8") + "</script>", unsafe_allow_javascript=True)
