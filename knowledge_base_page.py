import json

import pandas as pd
import streamlit as st

from ui_helpers import empty_state, page_header, section_header


def render_knowledge_base_page(*, get_kb):
    can_edit = st.session_state.get("user_role") == "管理员"
    page_header("知识库", "集中检索与维护安全规程，为操作审核和问答提供依据。", "知识中心")

    try:
        kb = get_kb()
    except Exception as e:
        st.error(f"知识库初始化失败：{e}")
        st.stop()

    stats = kb.get_stats()
    with st.container(border=True):
        col_s1, col_s2, col_s3 = st.columns(3)
        with col_s1:
            st.metric("规程总数", stats["total"])
        with col_s2:
            st.metric("内置规程", stats["by_source"].get("builtin", 0))
        with col_s3:
            st.metric("自定义规程", stats["by_source"].get("user", 0))

    tab_list, tab_add, tab_stats = st.tabs(["规程目录", "添加规程", "分类统计"])

    with tab_list:
        docs = kb.list_docs()
        search_kw = st.text_input("搜索规程", placeholder="搜索标题或正文中的关键词", key="kb_search")
        if search_kw:
            docs = [d for d in docs if search_kw.lower() in (d["title"] + d["content"]).lower()]
        st.caption(f"共 {len(docs)} 条规程")
        if docs:
            for doc in docs:
                with st.expander(f"{doc['category']} / {doc['title']}"):
                    source_label = "自定义规程" if doc["source"] == "user" else "内置规程"
                    st.caption(f"{source_label} · 添加于 {doc.get('created_at', '')[:10]}")
                    st.text(doc["content"])
                    if doc["source"] == "user" and can_edit:
                        if st.button("删除规程", key=f"del_{doc['id']}"):
                            kb.delete_doc(doc["id"])
                            st.success("已删除")
                            st.rerun()
        elif search_kw:
            empty_state("未找到匹配的规程", "尝试缩短关键词，或清空搜索查看全部规程。")
        else:
            empty_state("暂无规程", "管理员可在“添加规程”中录入或批量导入安全规程。")

    with tab_add:
        if not can_edit:
            st.info("操作员可检索规程；规程维护由管理员完成。")
        else:
            with st.form("add_doc_form", clear_on_submit=True):
                section_header("添加自定义规程", "填写完整条款，保存后自动更新检索索引。")
                add_cat = st.selectbox("规程类别", ["通用安全规程", "五防规则", "倒闸操作", "应急预案", "其他"], key="add_cat")
                add_title = st.text_input("规程标题", placeholder="如：电容器操作安全规程", key="add_title")
                add_content = st.text_area("规程内容", placeholder="请输入完整的规程内容", height=220, key="add_content")
                submitted = st.form_submit_button("保存规程", type="primary")
                if submitted:
                    if add_title.strip() and add_content.strip():
                        try:
                            kb.add_doc(add_cat, add_title, add_content)
                        except ValueError as error:
                            st.warning(str(error))
                        else:
                            st.success("规程已添加并重新索引")
                            st.rerun()
                    else:
                        st.warning("请填写标题和内容")

            with st.expander("批量导入 JSON"):
                st.caption("每条规程包含 category、title 和 content 字段。")
                json_input = st.text_area("规程数据", height=160, key="json_import", placeholder='[{"category": "通用安全规程", "title": "规程标题", "content": "规程正文"}]')
                if st.button("导入规程", key="import_btn"):
                    try:
                        items = json.loads(json_input)
                        kb.add_docs(items)
                        st.success(f"成功导入 {len(items)} 条规程")
                        st.rerun()
                    except Exception as e:
                        st.error(f"导入失败：{e}")

    with tab_stats:
        section_header("规程分类", "按类别查看知识库的内容分布。")
        if stats["by_category"]:
            df_cat = pd.DataFrame([
                {"规程类别": k, "数量": v} for k, v in stats["by_category"].items()
            ])
            st.bar_chart(df_cat.set_index("规程类别"), color="#2563eb", height=280)
        else:
            empty_state("暂无分类数据", "添加规程后显示分类统计。")

        section_header("最近添加", "最近录入的 5 条规程。")
        recent = kb.list_docs()[:5]
        if recent:
            recent_df = pd.DataFrame([
                {"标题": doc["title"], "类别": doc["category"], "添加日期": doc["created_at"][:10]}
                for doc in recent
            ])
            st.dataframe(recent_df, width="stretch", hide_index=True)
        else:
            empty_state("暂无添加记录", "新录入的规程会显示在这里。")
