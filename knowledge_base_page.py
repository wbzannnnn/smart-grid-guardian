"""Browse curated review notes, check their sources and maintain local documents."""
from collections import Counter
import html
import json
from math import ceil

import streamlit as st

from agent_views import plain, reference_line
from knowledge_base import normalize
from knowledge_catalog import KINDS
from knowledge_import import parse_file
from ui_helpers import empty_state, navigate, page_header, section_header

PAGE_SIZE = 6
_START = ("OP01", "OP17", "WK12", "FP11", "RP05", "HZ04")
_TYPES = {"可查证资料": None, "资料核对卡": "reference", "自定义资料": "user", "原版演示": "builtin"}


def _keyword(text):
    st.session_state.update(kb_search=text, kb_category="全部分类", kb_kind="可查证资料", kb_page=1)


def _ask(doc):
    query = doc["title"]
    if doc["source"] == "reference":
        query = doc["id"] + " " + query
    st.session_state.qa_input = query
    navigate("规程问答")


def _page(number):
    st.session_state.kb_page = number


def _filter(docs, kind, category, query):
    words = normalize(query).split()

    def order(d):
        if words:
            title = normalize(d["title"])
            direct = sum(term == normalize(d["id"]) or term == title for term in words)
            return (-direct, -sum(w in title for w in words), -sum(w in d.get("keywords", []) for w in words))
        if d["source"] == "user":
            return (-2,)
        return (_START.index(d["id"]) if d["id"] in _START else len(_START),)

    results = []
    for doc in docs:
        if (kind and doc["source"] != kind) or (not kind and doc["source"] == "builtin"):
            continue
        if category != "全部分类" and doc["category"] != category:
            continue
        ref = doc.get("reference", {})
        if words:
            text = normalize(" ".join((doc["title"], doc["content"], doc["category"], doc["id"],
                                       doc.get("origin", ""), *doc.get("keywords", ()),
                                       ref.get("version", ""), ref.get("title", ""), ref.get("locator", ""))))
            if not all(word in text for word in words):
                continue
        results.append(doc)
    return sorted(results, key=order)


def _card(doc, admin, kb):
    ident = doc["id"]
    legacy = doc["source"] == "builtin"
    with st.container(key="kb-doc-" + ident, border=True):
        kind = KINDS.get(doc["source"], "资料")
        code = ident if doc["source"] != "user" else "本地"
        content = doc["content"]
        preview = content[:150].rstrip() + ("…" if len(content) > 150 else "")
        st.markdown(
            f'<div class="kb-card"><div class="kb-tags"><b>{html.escape(code)}</b>'
            f'<span>{html.escape(doc["category"])}</span><span>{kind}</span></div>'
            f'<h3>{html.escape(doc["title"])}</h3><div class="kb-copy">{html.escape(preview)}</div></div>',
            unsafe_allow_html=True,
        )
        if legacy:
            st.caption("仅保留作历史示例，不参与日常检索。")
        else:
            with st.container(horizontal=True, vertical_alignment="center", key="kb-actions-" + ident):
                if doc.get("reference"):
                    ref = doc["reference"]
                    st.caption(f"{ref['version']} · {ref['locator']}")
                else:
                    st.caption(doc.get("origin") or f"添加于 {doc['created_at'][:10]}")
                st.button("带入问答", icon=":material/arrow_forward:", icon_position="right",
                          key="ask_" + ident, type="tertiary", on_click=_ask, args=(doc,))
        if doc.get("reference"):
            with st.expander("来源与适用范围", icon=":material/menu_book:", type="compact"):
                st.markdown(reference_line(doc), unsafe_allow_html=True)
                st.caption(doc["reference"]["scope"])
                st.caption("检索词 · " + " / ".join(doc["keywords"]))
        elif len(content) > 150:
            with st.expander("查看全文"):
                plain(content)
        if doc["source"] == "user" and admin:
            with st.popover("删除资料", icon=":material/delete_outline:"):
                st.caption("删除后无法从目录恢复，已归档的查证快照不受影响。")
                st.button("确认删除", key="del_" + ident, on_click=_remove, args=(kb, ident))


def _remove(kb, ident):
    if st.session_state.get("user_role") == "管理员":
        kb.delete_doc(ident)
        st.session_state.kb_notice = "已删除自定义资料。"


def _directory(docs, admin, kb):
    state = st.session_state
    with st.container(key="kb-filters", border=True):
        search, category, kind = st.columns([2.3, 1.32, 1.1])
        q = search.text_input("搜索资料", placeholder="输入标题、条款号、设备别名或卡号…",
                              icon=":material/search:", key="kb_search", max_chars=140)
        selected = kind.selectbox("资料类型", list(_TYPES), key="kb_kind")
        source = _TYPES[selected]
        categories = sorted({d["category"] for d in docs
                             if (d["source"] == source if source else d["source"] != "builtin")})
        options = ["全部分类", *categories]
        if state.get("kb_category") not in options:
            state.kb_category = options[0]
        selected_category = category.selectbox("分类", options, key="kb_category")
        with st.container(horizontal=True, key="kb-examples", gap="small"):
            for index, keyword in enumerate(("两票三制", "工作票延期", "防误闭锁", "SF6", "备自投")):
                st.button(keyword, key=f"kb_topic_{index}", on_click=_keyword, args=(keyword,), type="tertiary")
            st.button("重置", key="kb_reset", on_click=_keyword, args=("",), type="tertiary",
                      icon=":material/restart_alt:")
    matches = _filter(docs, source, selected_category, q)
    criteria = (q, selected_category, selected)
    if state.get("kb_criteria") != criteria:
        state.kb_criteria, state.kb_page = criteria, 1
    if not matches:
        empty_state("没有匹配的资料", "试试更短的关键词、文献编号或切换分类。")
        return
    pages = ceil(len(matches) / PAGE_SIZE)
    page = state.kb_page = min(max(state.get("kb_page", 1), 1), pages)
    with st.container(horizontal=True, vertical_alignment="center", key="kb-count"):
        st.caption(f"共 {len(matches)} 条 · 第 {page} / {pages} 页")
        if pages > 1:
            st.button("上一页", key="kb_prev", on_click=_page, args=(page - 1,), disabled=page == 1)
            st.button("下一页", key="kb_next", on_click=_page, args=(page + 1,), disabled=page == pages)
    visible = matches[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    for start in range(0, len(visible), 2):
        for column, doc in zip(st.columns(2), visible[start:start + 2]):
            with column:
                _card(doc, admin, kb)


def _sources(docs):
    cards = [doc for doc in docs if doc.get("reference")]
    counts = Counter(card["reference"]["url"] for card in cards)
    references = {card["reference"]["url"]: card for card in cards}
    section_header("资料出处", "核对卡是本项目编写的资料审查提示。原文件的完整内容、适用范围和修订状态请到来源网站核实。")
    for url, card in references.items():
        meta = card["reference"]
        with st.container(border=True):
            st.markdown(reference_line(card, show_locator=False), unsafe_allow_html=True)
            st.caption(f"{meta['publisher']} · {counts[url]} 条 · 整理于 {meta['edition']}")
            plain(meta["scope"])
    section_header("核对卡分类")
    categories = Counter(d["category"] for d in cards)
    st.dataframe([{"资料分类": title, "核对卡数": n} for title, n in categories.most_common()],
                 hide_index=True, width="stretch")


def _add(kb, items):
    if st.session_state.get("user_role") != "管理员":
        st.error("只有管理员可以维护知识库。")
        return
    try:
        saved = kb.add_docs(items, skip_duplicates=True)
    except ValueError as exc:
        st.error(str(exc))
        return
    st.session_state.kb_notice = f"已新增 {len(saved)} 条，跳过 {len(items) - len(saved)} 条同名同内容的重复资料。"
    _discard_preview()
    st.rerun()


def _discard_preview():
    st.session_state.pop("kb_preview", None)


def _imports(kb):
    st.caption("仅导入本单位授权且可在工作台共享的材料。文件解析在本机完成，启用模型查证后，相关片段可能发往模型服务。")
    with st.container(border=True):
        section_header("从文件导入", "支持文字版 PDF、TXT、Markdown 和 JSON。每次最多 10 MB、500 段。")
        a, b = st.columns(2)
        category = a.text_input("资料分类", value="站内规程", max_chars=100, key="kb_file_cat", on_change=_discard_preview)
        origin = b.text_input("来源及版本", placeholder="如：某站运行规程 2026 年修订版", max_chars=120,
                              key="kb_file_origin", on_change=_discard_preview)
        upload = st.file_uploader("选择文件", type=["pdf", "txt", "md", "json"], max_upload_size=10,
                                  key="kb_file", on_change=_discard_preview)
        if st.button("解析并预览", disabled=upload is None, key="kb_parse"):
            _discard_preview()
            try:
                st.session_state.kb_preview = parse_file(upload.name, upload.getvalue(), category, origin)
            except ValueError as exc:
                st.error(str(exc))
        if "kb_preview" in st.session_state and upload is not None:
            items, skipped = st.session_state.kb_preview
            if skipped:
                st.warning(f"有 {len(skipped)} 页未提取到文本，已跳过。页码为 " + "、".join(map(str, skipped[:20])))
            st.caption(f"已解析 {len(items)} 条。请核对标题、来源、页码与提取内容后再保存。")
            index = st.selectbox("预览分段", range(len(items)), format_func=lambda i: f"第 {i + 1} 条")
            plain(items[index].get("title", "缺少标题"))
            plain(items[index].get("content") or "缺少正文")
            if st.button("确认导入", icon=":material/add:", type="primary", key="kb_confirm"):
                _add(kb, items)
    with st.expander("手动添加单条资料", icon=":material/edit_note:"):
        with st.form("add_doc_form"):
            category = st.text_input("规程类别", value="站内规程", max_chars=100, key="add_cat")
            title = st.text_input("规程标题", key="add_title", max_chars=200)
            origin = st.text_input("文件名、版本及条款", max_chars=240, key="add_origin")
            text = st.text_area("规程内容", height=190, key="add_content")
            if st.form_submit_button("保存规程", type="primary"):
                _add(kb, [dict(category=category, title=title, content=text, origin=origin)])
    with st.expander("批量导入 JSON", icon=":material/data_object:"):
        st.caption("每条资料填写 category、title、content，origin 可选。")
        template = [{"category": "站内规程", "title": "请替换为资料标题", "content": "请替换为授权正文", "origin": "版本与条款"}]
        st.download_button("下载 JSON 模板", json.dumps(template, ensure_ascii=False, indent=2),
                           "knowledge-template.json", "application/json", on_click="ignore")
        raw = st.text_area("规程数据", height=160, key="json_import")
        if st.button("导入规程", key="import_btn"):
            try:
                _add(kb, json.loads(raw))
            except (ValueError, RecursionError):
                st.error("请输入有效的 JSON 数组。")


def render_knowledge_base_page(*, get_kb):
    admin = st.session_state.get("user_role") == "管理员"
    page_header("知识库", "查找资料核对卡和站内文档，按来源复核条文。核对卡仅作预审提示。", "KNOWLEDGE LIBRARY")
    try:
        kb = get_kb()
        docs = kb.list_docs()
    except Exception:
        st.error("知识库加载失败，请检查本地数据目录和资料文件。")
        return
    counts = Counter(d["source"] for d in docs)
    references = {d["reference"]["url"] for d in docs if d.get("reference")}
    columns = st.columns(4)
    for col, (label, count) in zip(columns, (("可查证资料", counts["reference"] + counts["user"]),
                                    ("公开来源", len(references)), ("自定义资料", counts["user"]),
                                    ("原版演示", counts["builtin"]))):
        col.metric(label, count)
    notice = st.session_state.pop("kb_notice", "")
    if notice:
        st.success(notice)
    names = ["资料目录", "分类与来源"] + (["导入资料"] if admin else [])
    tabs = st.tabs(names, key="kb-sections", on_change="rerun")
    if tabs[0].open:
        with tabs[0]:
            _directory(docs, admin, kb)
    elif tabs[1].open:
        with tabs[1]:
            _sources(docs)
    elif admin and tabs[2].open:
        with tabs[2]:
            _imports(kb)
