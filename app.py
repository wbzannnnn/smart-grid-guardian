import os
from functools import partial

import streamlit as st

from alarm_page import render_alarm_page
from app_shell import render_app_header, render_sidebar
from audit_history_page import render_audit_history_page
from home_page import render_home_page
from login_page import render_login_page
from operation_audit_page import render_operation_audit_page
from qa_page import render_qa_page
from public_cases_page import render_public_cases_page
from ticket_page import render_ticket_page
from ui_helpers import inject_css_file
from knowledge_base_page import render_knowledge_base_page
from system_config_page import render_system_config_page
from stats_page import render_stats_page
from user_management_page import render_user_management_page

# ===========================================================
# ================= 🗄️ 应用级数据库（审计历史 + 用户体系）=================
# ===========================================================

from storage import (
    _init_app_db, _get_app_db, verify_user, get_all_users, add_user,
    update_user_password, delete_user, update_last_login, save_audit_record,
    get_audit_records, get_audit_stats, save_operation_ticket,
    get_operation_tickets, save_alarm, get_alarms, update_alarm_status,
    get_alarm_stats,
)
_init_app_db()

from reports import generate_audit_report_pdf, generate_operation_ticket_pdf, _PDF_AVAILABLE

from knowledge_base import KnowledgeBase
from builtin_regulations import BUILTIN_DOCS
from model_gateway import effective_model, DEFAULT_MODEL, has_key

def _get_kb():
    """获取当前 session 的知识库实例（懒加载）"""
    if "kb_instance" not in st.session_state:
        st.session_state.kb_instance = KnowledgeBase("", "",
            db_path=os.path.join(os.getenv("SMART_GRID_DATA_DIR", os.path.join(os.path.dirname(__file__), "data")), "knowledge.db"),
            builtin_docs=BUILTIN_DOCS)
    return st.session_state.kb_instance


# ===========================================================
# ================= 配置区域 =================
def _read_secret(name: str, default: str = "") -> str:
    """Read deployment secrets without storing them in source control."""
    if name in os.environ:
        return os.environ[name].strip()
    value = default
    try:
        value = st.secrets.get(name, value)
    except Exception:
        pass
    return str(value or "").strip()


DEEPSEEK_BASE_URL = _read_secret("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
MODEL_NAME = effective_model(_read_secret("MODEL_NAME", DEFAULT_MODEL))
DEEPSEEK_THINKING = _read_secret("DEEPSEEK_THINKING", "disabled").lower()
DEEPSEEK_API_KEY = _read_secret("DEEPSEEK_API_KEY")
if not has_key(DEEPSEEK_API_KEY):
    DEEPSEEK_API_KEY = ""

st.set_page_config(
    page_title="智电卫士 | 操作票预审 Agent",
    layout="wide",
    page_icon="⚡",
    initial_sidebar_state="auto"
)

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

# ================= 🎨 自定义 CSS =================
inject_css_file("assets/styles.css")

# ================= 📊 初始化 Session State =================
if 'current_page' not in st.session_state:
    st.session_state.current_page = 'home'
if 'last_audit_full' not in st.session_state:
    st.session_state.last_audit_full = None
if 'logged_in_user' not in st.session_state:
    st.session_state.logged_in_user = ''
if 'user_role' not in st.session_state:
    st.session_state.user_role = ''
if 'display_name' not in st.session_state:
    st.session_state.display_name = ''

APP_VERSION = 'v3.0.0'
LAST_UPDATE = '2026-12-12'

def _risk_label_and_color(risk: str):
    return {
        'HIGH': ('高危', '#e53935'),
        'MEDIUM': ('中危', '#fb8c00'),
        'LOW': ('低危', '#43a047'),
        'UNKNOWN': ('未定级', '#64748b'),
    }.get(str(risk or '').upper(), ('未知', '#757575'))

# ================= 登录页 =================
if not st.session_state.authenticated:
    render_login_page(
        verify_user=verify_user,
        update_last_login=update_last_login,
    )

if st.session_state.authenticated:
    conn = _get_app_db()
    try:
        active_user = conn.execute("SELECT role, display_name FROM users WHERE username=? AND is_active=1",
                                   (st.session_state.get('logged_in_user', ''),)).fetchone()
    finally:
        conn.close()
    if active_user is None:
        st.session_state.clear()
        st.rerun()
    st.session_state.user_role = active_user['role']
    st.session_state.display_name = active_user['display_name']
    user = st.session_state.logged_in_user
    owner = None if active_user["role"] == "管理员" else user
    records = partial(get_audit_records, owner=owner)
    stats = partial(get_audit_stats, owner=owner)
    thinking = st.session_state.get("thinking_mode", DEEPSEEK_THINKING)
    render_app_header()
    render_sidebar(
        effective_api_key=st.session_state.get("api_key") or DEEPSEEK_API_KEY or "",
        app_version=APP_VERSION,
        last_update=LAST_UPDATE,
    )

    if st.session_state.current_page == "home":
        render_home_page(get_audit_stats=stats, get_audit_records=records)
    elif st.session_state.current_page == "系统配置":
        render_system_config_page(DEEPSEEK_API_KEY, model_name=MODEL_NAME, base_url=DEEPSEEK_BASE_URL, thinking=thinking)
    elif st.session_state.current_page == "操作审核":
        render_operation_audit_page(
            get_kb=_get_kb,
            thinking=thinking,
            api_key=st.session_state.get("api_key") or DEEPSEEK_API_KEY or "",
            api_base_url=DEEPSEEK_BASE_URL,
            model_name=MODEL_NAME,
            save_audit_record=save_audit_record,
            generate_audit_report_pdf=generate_audit_report_pdf,
        )
    elif st.session_state.current_page == "审核历史":
        render_audit_history_page(
            get_audit_records=records,
            risk_label_and_color=_risk_label_and_color,
        )
    elif st.session_state.current_page == "操作票管理":
        render_ticket_page(
            get_audit_records=records,
            thinking=thinking,
            model_name=MODEL_NAME,
            api_key=st.session_state.get("api_key") or DEEPSEEK_API_KEY,
            api_base_url=DEEPSEEK_BASE_URL,
            save_operation_ticket=lambda ticket: save_operation_ticket(ticket, actor=st.session_state.logged_in_user),
            get_operation_tickets=partial(get_operation_tickets, owner=owner),
            generate_operation_ticket_pdf=generate_operation_ticket_pdf,
            pdf_available=_PDF_AVAILABLE,
        )
    elif st.session_state.current_page == "告警中心":
        render_alarm_page(
            get_alarm_stats=partial(get_alarm_stats, owner=owner),
            get_alarms=partial(get_alarms, owner=owner),
            update_alarm_status=partial(update_alarm_status, owner=owner),
            save_alarm=save_alarm,
            get_app_db=_get_app_db,
        )
    elif st.session_state.current_page == "统计分析":
        render_stats_page(
            get_audit_stats=stats,
            get_audit_records=records,
        )
    elif st.session_state.current_page == "规程问答":
        render_qa_page(
            thinking=thinking,
            get_kb=_get_kb,
            model_name=MODEL_NAME,
            api_key=st.session_state.get("api_key") or DEEPSEEK_API_KEY,
            api_base_url=DEEPSEEK_BASE_URL,
        )
    elif st.session_state.current_page == "公开案例测试":
        render_public_cases_page(
            api_key=st.session_state.get("api_key") or DEEPSEEK_API_KEY,
            api_base_url=DEEPSEEK_BASE_URL, model_name=MODEL_NAME, thinking=thinking,
        )
    elif st.session_state.current_page == "知识库管理":
        render_knowledge_base_page(get_kb=_get_kb)
    elif st.session_state.current_page == "用户管理":
        render_user_management_page(
            get_all_users=get_all_users,
            delete_user=delete_user,
            update_user_password=update_user_password,
            add_user=add_user,
            verify_user=verify_user,
            get_app_db=_get_app_db,
        )

st.markdown(
    f'<div class="app-footer"><span>智电卫士 · 操作安全工作台</span><span>{APP_VERSION} · 演示环境</span></div>',
    unsafe_allow_html=True,
)
