"""The sign-in surface uses the same form and authentication service as the workspace."""
import streamlit as st

from ui_helpers import brand, inject_css_file


def _fill_demo(username):
    # These are the existing local demonstration accounts. Filling never submits.
    st.session_state.update(login_account=username, login_password=username)
    st.session_state.pop("login_error", None)


def _authenticate(verify_user, update_last_login):
    state = st.session_state
    username = state.login_account.strip()
    password = state.pop("login_password", "")
    if not username or not password:
        state.login_error = "请输入用户名和密码。"
        return
    user = verify_user(username, password)
    if not user:
        state.login_error = "用户名或密码错误，请重新输入。"
        return
    update_last_login(user["username"])
    state.pop("login_error", None)
    state.update(authenticated=True, logged_in_user=user["username"], user_role=user["role"],
                 display_name=user.get("display_name") or user["username"])


def render_login_page(*, verify_user, update_last_login):
    inject_css_file("assets/login_page.css")
    with st.container(key="auth-layout"):
        st.markdown(
            '<div class="auth-brand">' + brand() + '</div>'
            '<div class="auth-story"><div class="auth-eyebrow">OPERATION TICKET REVIEW</div>'
            '<h1>操作票智能预审</h1><p>核对票面信息，查阅规程原文，追溯每一轮复核。</p></div>',
            unsafe_allow_html=True,
        )
        with st.container(key="sign-in"):
            st.markdown(
                '<div class="auth-form-heading"><h2>欢迎回来</h2>'
                '<p>登录智电卫士工作台</p></div>', unsafe_allow_html=True,
            )
            with st.form("login_form", border=False):
                st.text_input("用户名", placeholder="请输入用户名", icon=":material/person:",
                              key="login_account", autocomplete="username")
                st.text_input("密码", placeholder="请输入密码", type="password", icon=":material/lock:",
                              key="login_password", autocomplete="current-password")
                if st.session_state.get("login_error"):
                    st.error(st.session_state.login_error)
                st.form_submit_button("登录工作台", type="primary", icon=":material/arrow_forward:",
                                      icon_position="right", width="stretch",
                                      on_click=_authenticate, args=(verify_user, update_last_login))
            st.markdown('<div class="auth-demo-label">填入演示账号</div>', unsafe_allow_html=True)
            with st.container(key="auth-demo", horizontal=True):
                for account, role, icon in (("operator", "操作员", "engineering"), ("admin", "管理员", "admin_panel_settings")):
                    st.button(role, key="demo_" + account, icon=f":material/{icon}:", width="stretch",
                              on_click=_fill_demo, args=(account,))
            st.markdown('<div class="auth-form-note">仅供资料预审与人工复核，不连接现场设备</div>',
                        unsafe_allow_html=True)
    st.stop()
