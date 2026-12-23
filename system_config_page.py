import os

import streamlit as st

from model_gateway import DeepSeek, ModelFailure, has_key
from ui_helpers import page_header, section_header


def render_system_config_page(default_api_key="", *, model_name, base_url, thinking):
    page_header("系统配置", "模型设置仅保留到本次退出登录。", "SETTINGS")
    state = st.session_state
    section_header("模型服务", f"当前模型 · {model_name} · " + ("高强度思考" if thinking == "enabled" else "快速模式"))
    key = state.get("api_key") or default_api_key
    st.caption("本次会话使用独立密钥" if state.get("api_key") else
               "已配置服务端密钥，页面不回显" if has_key(key) else "未配置密钥，仍可本地查证")
    offline = os.getenv("SMART_GRID_OFFLINE") == "1"
    if offline:
        st.info("已用离线开关启动。重启时不加 -Offline 即可开启模型连接。")
    with st.form("model_settings", clear_on_submit=True):
        entered = st.text_input("临时 DeepSeek API Key", type="password", placeholder="留空沿用现有配置", disabled=offline)
        enabled = st.checkbox("开启高强度思考", value=thinking == "enabled")
        if st.form_submit_button("应用模型设置", disabled=offline):
            if entered.strip() and not has_key(entered):
                st.error("密钥格式无效。")
            else:
                if entered.strip():
                    state.api_key = entered.strip()
                state.thinking_mode = "enabled" if enabled else "disabled"
                st.rerun()
    first, second = st.columns(2)
    if first.button("测试连接", disabled=not has_key(key), help="仅发送一条简短测试消息"):
        try:
            with st.spinner("正在测试…"):
                result = DeepSeek(key, base_url, model_name, thinking).check()
            st.success(f"已连接 {result['model']} · {result['ms']} ms")
        except ModelFailure as error:
            st.warning(str(error))
    if second.button("恢复默认设置"):
        state.pop("api_key", None)
        state.pop("thinking_mode", None)
        st.rerun()
    st.divider()
    section_header("电站与操作人员", "可选资料，无需填写即可使用预审。")
    with st.form("system_config_form"):
        a, b = st.columns(2)
        name = a.text_input("电站名称", value=state.get("station_name", ""))
        code = b.text_input("电站编码", value=state.get("station_code", ""))
        user = a.text_input("用户名", value=state.get("username", ""))
        employee = b.text_input("工号", value=state.get("employee_id", ""))
        if st.form_submit_button("保存配置", type="primary"):
            if bool(name.strip()) != bool(code.strip()):
                st.error("电站名称和编码需要一起填写。")
            else:
                state.update(station_name=name.strip(), station_code=code.strip(), username=user.strip(),
                             employee_id=employee.strip(), data_source_configured=bool(name.strip()))
                st.success("配置已保存。")
