"""Regulation lookup and local, per-login history."""
import streamlit as st

from agent_views import live_progress, plain, show_evidence, show_result
from model_gateway import has_key
from review_agent import make_agent
from ui_helpers import page_header, section_header


_EXAMPLES = (
    ("隔离开关", "带负荷拉隔离开关会有什么后果？"),
    ("票面标识", "操作票中设备标识需要哪些信息？"),
    ("监护记录", "哪些规程提到监护人？"),
    ("两票三制", "两票三制分别指什么？"),
    ("工作票延期", "工作票延期需要核对哪些材料？"),
    ("五防闭锁", "五防分别防止什么？"),
)


def _fill(question):
    st.session_state.qa_input = question


def _clear_history():
    st.session_state.qa_history = []
    st.session_state.pop("qa_selected", None)


def _recall():
    _fill(st.session_state.qa_history[st.session_state.qa_selected]["q"])


def render_qa_page(*, get_kb, model_name: str, api_key: str, api_base_url: str, thinking="disabled"):
    page_header("规程问答", "按主题、设备别名或卡号查找资料，点击来源链接核对条文。", "KNOWLEDGE SEARCH")
    try:
        kb = get_kb()
        total = kb.get_stats()["searchable"]
    except Exception:
        st.error("本地知识库不可用，请检查数据库。")
        return

    history = st.session_state.setdefault("qa_history", [])
    editor, hints = st.columns([1.87, 1])
    with editor, st.container(border=True, key="qa-input"):
        section_header("查阅规程", f"可检索 {total} 条核对卡与自定义资料，演示样本不参与查证。")
        question = st.text_area("问题描述", placeholder="输入想核对的条款或票面要求…",
                                height=140, key="qa_input", max_chars=2000, label_visibility="collapsed")
        online = has_key(api_key) and st.toggle("使用 " + model_name + " 查证", value=True, key="qa_online",
            help="模型会接收问题和检索到的规程片段。关闭后仅检索本地原文。")
        with st.container(horizontal=True, vertical_alignment="center", key="qa-actions"):
            st.caption("问题和规程片段将发往 DeepSeek，请先脱敏。" if online else "本地检索，资料不会外发。")
            start = st.button("检索并回答", key="qa_run", type="primary", icon=":material/search:")
        if start:
            if len(question.strip()) < 2:
                st.warning("请至少输入两个字。")
            else:
                agent = make_agent(kb, api_key if online else "", api_base_url, model_name, thinking)
                slot = st.empty()
                with slot.container():
                    answer = agent.run(question.strip(), mode="qa", on_progress=live_progress("正在检索规程"))
                slot.empty()
                history.append({"q": question.strip(), "result": answer})
                del history[:-10]
                st.session_state.qa_selected = len(history) - 1
    with hints, st.container(border=True, key="qa-samples"):
        section_header("常用问题", "选择一项填入问题框")
        for i, (label, q) in enumerate(_EXAMPLES):
            st.button(label, key=f"qeg_{i}", width="stretch", help=q, on_click=_fill, args=(q,),
                      icon=":material/north_west:", icon_position="right", type="tertiary")
    if not history:
        return
    selected = st.session_state.setdefault("qa_selected", len(history) - 1)
    with st.container(horizontal=True, vertical_alignment="center", key="qa-history"):
        section_header("本次查证" if selected == len(history) - 1 else "历史查证")
        if len(history) > 1:
            st.selectbox("切换问题", list(range(len(history))), key="qa_selected", on_change=_recall,
                         format_func=lambda i: f"第 {i + 1} 次 · " + history[i]["q"][:38].replace("\n", " "),
                         label_visibility="collapsed")
        st.button("清空本次问答", on_click=_clear_history, type="tertiary")
    current = history[selected]
    answer, sources = st.columns([1.35, 1])
    with answer:
        plain(current["q"])
        show_result(current["result"], with_evidence=False)
    with sources:
        show_evidence(current["result"], trace_key=f"qa_trace_{selected}")
