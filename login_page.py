import streamlit as st

from ui_helpers import BRAND_MARK, grid_scene, inject_css_file


BRAND_PANEL = """
<section class="auth-brand" aria-label="智电卫士介绍">
  <div class="auth-brand-heading">
    <div class="brand-icon">{mark}</div>
    <div><div class="brand-name">智电卫士</div><div class="brand-sub">SMART GRID GUARDIAN</div></div>
  </div>
  <div class="auth-story">
    <h1>变电站防误操作<br>智能审核 <span class="auth-accent">Agent</span></h1>
    <p>核对票面与规程，标记缺项和冲突。<br>保留每一轮查证记录，供人工复核。</p>
  </div>
  {scene}
  <div class="auth-capabilities"><span>工具查证</span><span>规程知识库</span><span>全程可追溯</span></div>
</section>
"""


def render_login_page(*, verify_user, update_last_login):
    inject_css_file('assets/login_page.css')
    with st.container(key='auth-layout'):
        brand, account = st.columns([1.08, 1], gap='small')
        with brand:
            st.markdown(BRAND_PANEL.format(mark=BRAND_MARK, scene=grid_scene()), unsafe_allow_html=True)
        with account:
            st.markdown('<div class="auth-form-heading"><h2>欢迎回来</h2><p>登录后继续预审或查看复核意见。</p></div>', unsafe_allow_html=True)
            with st.form('login_form', clear_on_submit=False):
                login_user = st.text_input('用户名', placeholder='请输入用户名', icon=':material/person_outline:')
                login_pwd = st.text_input('密码', placeholder='请输入密码', type='password', icon=':material/lock_outline:')
                submitted = st.form_submit_button('登录工作台', type='primary', icon=':material/arrow_forward:', icon_position='right', width="stretch")
                if submitted:
                    if login_user.strip() and login_pwd:
                        user = verify_user(login_user.strip(), login_pwd)
                        if user:
                            update_last_login(user['username'])
                            st.session_state.authenticated = True
                            st.session_state.logged_in_user = user['username']
                            st.session_state.user_role = user['role']
                            st.session_state.display_name = user.get('display_name') or user['username']
                            st.rerun()
                        else:
                            st.error('用户名或密码错误，请重新输入。')
                    else:
                        st.warning('请输入用户名和密码。')
            with st.expander('查看演示账号', expanded=False, icon=':material/badge:'):
                st.markdown('<div class="auth-demo-row"><span>管理员</span><code>admin / admin</code></div><div class="auth-demo-row"><span>操作员</span><code>operator / operator</code></div>', unsafe_allow_html=True)
            st.markdown(f'<div class="auth-form-note">{BRAND_MARK} 资料预审仅供人工复核，不连接现场设备</div>', unsafe_allow_html=True)
    st.stop()
