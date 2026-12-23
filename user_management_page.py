import pandas as pd
import streamlit as st

from ui_helpers import empty_state, page_header, section_header


def render_user_management_page(
    *,
    get_all_users,
    delete_user,
    update_user_password,
    add_user,
    verify_user,
    get_app_db,
):
    if st.session_state.get("user_role") != "管理员":
        st.error("仅管理员可访问此页面")
        st.stop()

    page_header("用户管理", "管理系统账号、角色及访问权限。", "系统管理")
    tab_u_list, tab_u_add, tab_u_password = st.tabs(["用户列表", "添加用户", "我的密码"])

    with tab_u_list:
        users = get_all_users()
        if users:
            active_count = sum(1 for user in users if user.get("is_active", 1))
            st.caption(f"共 {len(users)} 个用户 · {active_count} 个已启用")
            df_users = pd.DataFrame([
                {
                    "ID": u["id"],
                    "用户名": u["username"],
                    "角色": u["role"],
                    "显示名": u.get("display_name", ""),
                    "工号": u.get("employee_id", ""),
                    "电话": u.get("phone", ""),
                    "状态": "启用" if u.get("is_active", 1) else "禁用",
                    "创建时间": u.get("created_at", "")[:10],
                    "最后登录": u.get("last_login", "从未")[:10] if u.get("last_login") else "从未",
                }
                for u in users
            ])
            st.dataframe(df_users, width="stretch", hide_index=True)

            section_header("账号维护", "在用户列表中确认用户 ID 后进行操作。")
            op_col1, op_col2 = st.columns(2)
            with op_col1:
                with st.container(border=True):
                    section_header("停用账号", "停用后，该用户无法继续访问系统。")
                    del_user_id = st.number_input("用户 ID", min_value=1, step=1, key="del_user_id")
                    st.caption("管理员账号 ID 为 1，不可停用。")
                    if st.button("停用用户", type="secondary"):
                        if del_user_id == 1:
                            st.warning("不能停用管理员账号")
                        else:
                            delete_user(del_user_id)
                            st.success("用户已禁用")
                            st.rerun()
            with op_col2:
                with st.container(border=True):
                    section_header("重置密码", "为指定账号设置新的登录密码。")
                    chg_pwd_id = st.number_input("用户 ID", min_value=1, step=1, key="chg_pwd_id")
                    new_pwd = st.text_input("新密码", type="password", key="chg_pwd_val")
                    if st.button("重置密码", type="secondary"):
                        if new_pwd and len(new_pwd) >= 4:
                            update_user_password(chg_pwd_id, new_pwd)
                            st.success("密码已更新")
                            st.rerun()
                        else:
                            st.warning("密码长度至少 4 位")
        else:
            empty_state("暂无用户", "前往“添加用户”创建系统账号。")

    with tab_u_add:
        with st.form("add_user_form", clear_on_submit=True):
            section_header("创建账号", "设置登录凭据和角色，再补充人员资料。")
            account_col, role_col = st.columns(2)
            with account_col:
                new_username = st.text_input("用户名", placeholder="唯一用户名")
                new_password = st.text_input("密码", type="password", placeholder="至少 4 位")
            with role_col:
                new_role = st.selectbox("角色", ["操作员", "管理员"])
                new_display = st.text_input("显示名称", placeholder="如：张三")
            employee_col, phone_col = st.columns(2)
            with employee_col:
                new_empid = st.text_input("工号", placeholder="员工编号")
            with phone_col:
                new_phone = st.text_input("联系电话", placeholder="手机号")
            if st.form_submit_button("创建用户", type="primary"):
                if new_username and new_password and len(new_password) >= 4:
                    if add_user(new_username, new_password, new_role, new_display, new_empid, new_phone):
                        st.success(f"用户「{new_username}」创建成功")
                        st.rerun()
                    else:
                        st.error("用户名已存在，请换一个")
                else:
                    st.warning("请填写完整信息，密码至少 4 位")

    with tab_u_password:
        with st.form("chg_self_pwd", clear_on_submit=True):
            section_header("修改登录密码", "验证当前密码后，为此账号设置新密码。")
            cur_pwd = st.text_input("当前密码", type="password")
            new_col, confirm_col = st.columns(2)
            with new_col:
                new_self_pwd = st.text_input("新密码", type="password")
            with confirm_col:
                confirm_pwd = st.text_input("确认新密码", type="password")
            if st.form_submit_button("更新密码", type="primary"):
                current_user = st.session_state.get("logged_in_user", "")
                user_data = verify_user(current_user, cur_pwd)
                if not user_data:
                    st.error("当前密码错误")
                elif new_self_pwd != confirm_pwd:
                    st.error("两次密码不一致")
                elif len(new_self_pwd) < 4:
                    st.warning("密码至少 4 位")
                else:
                    update_user_password(user_data["id"], new_self_pwd)
                    st.success("密码已更新，下次请使用新密码登录")
                    st.rerun()
