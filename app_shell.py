import html
import os

import streamlit as st

from ui_helpers import BRAND_MARK

PAGE_TITLE_MAP = {'home': '概览', '操作审核': '预审 Agent', **{name: name for name in (
    '审核历史', '操作票管理', '规程问答', '告警中心', '统计分析', '知识库管理', '公开案例测试', '系统配置', '用户管理')}}


def _sidebar_nav_btn(label: str, page_key: str, icon: str):
    if st.button(label, icon=f':material/{icon}:', type='primary' if st.session_state.current_page == page_key else 'secondary',
                 width="stretch", key=f'nav_{page_key}'):
        st.session_state.pop("focused_audit", None)
        st.session_state.current_page = page_key
        st.rerun()


def render_app_header():
    title = html.escape(PAGE_TITLE_MAP.get(st.session_state.current_page, '工作台'))
    st.markdown(f'<div class="workspace-topbar"><div class="workspace-breadcrumb">工作空间<span>›</span><strong>{title}</strong></div><div class="workspace-environment">{BRAND_MARK}资料预审 · 不连接现场设备</div></div>', unsafe_allow_html=True)


def render_sidebar(*, effective_api_key: str, app_version: str, last_update: str):
    with st.sidebar:
        st.markdown(f'<div class="sidebar-brand"><div class="brand-icon">{BRAND_MARK}</div><div><div class="brand-name">智电卫士</div><div class="brand-sub">SMART GRID GUARDIAN</div></div></div>', unsafe_allow_html=True)
        _sidebar_nav_btn('工作台', 'home', 'space_dashboard')
        st.markdown('<div class="nav-section-label">工作空间</div>', unsafe_allow_html=True)
        for label, icon in [('操作审核', 'fact_check'), ('审核历史', 'history'), ('操作票管理', 'description'), ('规程问答', 'chat_bubble_outline')]:
            _sidebar_nav_btn('预审 Agent' if label == '操作审核' else label, label, icon)
        st.markdown('<div class="nav-section-label">数据与知识</div>', unsafe_allow_html=True)
        for label, icon in [('告警中心', 'notifications_none'), ('统计分析', 'bar_chart'), ('知识库管理', 'menu_book'), ('公开案例测试', 'science')]:
            _sidebar_nav_btn(label, label, icon)
        st.markdown('<div class="nav-section-label">管理</div>', unsafe_allow_html=True)
        _sidebar_nav_btn('系统配置', '系统配置', 'tune')
        if st.session_state.get('user_role') == '管理员':
            _sidebar_nav_btn('用户管理', '用户管理', 'group')
        api_status = ('已强制离线' if os.getenv('SMART_GRID_OFFLINE') == '1' else
                      '模型接口已配置' if effective_api_key else '本地筛查模式')
        station = html.escape(str(st.session_state.get('station_name') or '电站信息待配置'))
        st.markdown(f'<div class="sidebar-environment"><div class="sidebar-env-title"><i></i>{api_status}</div><div class="sidebar-env-sub">{station}<br/>{html.escape(app_version)} · 本地工作空间</div></div>', unsafe_allow_html=True)
        display_name = str(st.session_state.get('display_name') or st.session_state.get('logged_in_user') or '用户')
        role = str(st.session_state.get('user_role') or '')
        initial = html.escape(display_name[:1])
        st.markdown(f'<div class="sidebar-account"><div class="account-avatar">{initial}</div><div><div class="account-name">{html.escape(display_name)}</div><div class="account-role">{html.escape(role)}</div></div></div>', unsafe_allow_html=True)
        if st.button('退出登录', icon=':material/logout:', key='header_logout', width="stretch"):
            st.session_state.clear()
            st.rerun()
