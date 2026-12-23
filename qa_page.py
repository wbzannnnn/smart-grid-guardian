import streamlit as st

from agent_views import plain, show_result
from model_gateway import has_key
from review_agent import make_agent
from ui_helpers import page_header, section_header


def render_qa_page(*, get_kb, model_name: str, api_key: str, api_base_url: str, thinking="disabled"):
    page_header("规程问答", "按问题查阅知识库，查看逐字核验过的原文与出处。", "AGENT / KNOWLEDGE")
    try:
        kb = get_kb()
        st.caption(f"已收录 {kb.get_stats()['total']} 条资料 · 内置内容用于演示，正式依据须另行核实")
    except Exception:
        st.error("本地知识库不可用，请检查数据库。")
        return
    examples = [("隔离开关", "带负荷拉隔离开关会有什么后果？"), ("票面标识", "操作票中设备标识需要哪些信息？"),
                ("监护记录", "哪些规程提到监护人？")]
    with st.container(border=True, key="qa-input"):
        with st.container(key="qa-examples"):
            for i, (col, (label, q)) in enumerate(zip(st.columns(3), examples)):
                if col.button(label, key=f"qeg_{i}", width="stretch"):
                    st.session_state.qa_input = q
        question = st.text_area("问题描述", placeholder="输入你想核对的条款或票面要求…",
                                height=140, key="qa_input", max_chars=2000)
    online = has_key(api_key) and st.toggle("使用 " + model_name + " 查证", value=True, key="qa_online",
        help="模型会接收问题和检索到的规程片段。关闭后仅检索本地原文。")
    if online:
        st.caption("问题与相关规程片段会发往 DeepSeek。仅提交可外发的脱敏资料。")
    else:
        st.caption("本地检索模式 · 不向外部发送数据")
    history = st.session_state.setdefault("qa_history", [])
    if st.button("检索并回答", key="qa_run", type="primary", icon=":material/search:"):
        if len(question.strip()) < 2:
            st.warning("请至少输入两个字。")
        else:
            agent = make_agent(kb, api_key if online else "", api_base_url, model_name, thinking)
            with st.status("正在查证…", expanded=True) as status:
                answer = agent.run(question.strip(), mode="qa", on_progress=st.text)
                status.update(label="查证完成", state="complete", expanded=False)
            history.append({"q": question.strip(), "result": answer})
            del history[:-10]
    if history:
        section_header("最近一次查证")
        plain(history[-1]["q"])
        show_result(history[-1]["result"])
        if len(history) > 1:
            with st.expander("本次登录的早期问答"):
                for item in reversed(history[:-1]):
                    plain(item["q"])
                    plain(item["result"]["summary"])
                    for ref in item["result"]["citations"]:
                        plain(f"[{ref['id']}] {ref['quote']}")
        if st.button("清空本次问答"):
            st.session_state.qa_history = []
            st.rerun()
