"""A compact alarm inbox with status actions and optional management tools."""

from datetime import datetime
from uuid import uuid4

import pandas as pd
import streamlit as st

from ui_helpers import empty_state, page_header, section_header, status_badge


_LEVEL_LABELS = {"critical": "严重", "warning": "中危", "info": "低危"}
_LEVEL_TONES = {"critical": "danger", "warning": "warning", "info": "info"}
_STATUS_TONES = {"待处理": "warning", "处理中": "info", "已处理": "success", "已忽略": "neutral"}


def render_alarm_page(*, get_alarm_stats, get_alarms, update_alarm_status, save_alarm, get_app_db):
    page_header("告警中心", "集中查看风险事件，跟进处理进度与处置结果。", eyebrow="ALERTS")

    try:
        alarm_stats = get_alarm_stats()
        stats_loaded = True
    except Exception:
        alarm_stats = {}
        stats_loaded = False
        st.caption("告警统计暂时无法加载，请稍后刷新。")

    with st.container(border=True):
        cols = st.columns(5)
        for col, label, key in zip(cols, ["今日告警", "待处理", "处理中", "已处理", "全部告警"], ["today", "pending", "processing", "resolved", "total"]):
            with col:
                st.metric(label, alarm_stats.get(key, 0) if stats_loaded else "—")
        if stats_loaded:
            st.caption(f"按级别 · 严重 {alarm_stats.get('critical', 0)} · 中危 {alarm_stats.get('warning', 0)} · 低危 {alarm_stats.get('info', 0)}")

    filter_col, _ = st.columns([1, 3])
    with filter_col:
        filter_level = st.selectbox("告警级别", ["全部", "critical", "warning", "info"], format_func=lambda level: {"全部": "全部级别", **_LEVEL_LABELS}.get(level, level))
    selected_level = filter_level if filter_level != "全部" else None

    def _render_alarm_card(alarm, key_prefix="alarm"):
        level = alarm.get("level", "info")
        status = alarm.get("status", "待处理")
        alarm_id = alarm.get("alarm_id", "")
        created = alarm.get("created_at", "")
        try:
            created = datetime.fromisoformat(created).strftime("%Y-%m-%d %H:%M") if created else "—"
        except (ValueError, TypeError):
            created = str(created)
        with st.expander(f"{alarm.get('title') or '未命名告警'} · {_LEVEL_LABELS.get(level, '未知')} · {status}"):
            st.markdown(status_badge(_LEVEL_LABELS.get(level, "未知"), _LEVEL_TONES.get(level, "neutral")) + " " + status_badge(status, _STATUS_TONES.get(status, "neutral")), unsafe_allow_html=True)
            st.caption(f"{created} · {alarm.get('alarm_type') or '未分类'} · {alarm.get('source') or '来源未填写'}")
            st.text(alarm.get("content") or "暂无告警详情。")
            st.caption(f"记录 {alarm_id} · 创建人 {alarm.get('operator') or '—'}")
            if alarm_id.startswith("AL-A-") and st.button("查看关联预审", key=f"{key_prefix}_source_{alarm_id}"):
                st.session_state.focused_audit = alarm_id[3:]
                st.session_state.current_page = "审核历史"
                st.rerun()
            if alarm.get("handler") or alarm.get("handle_result"):
                st.write("处置记录", f"{alarm.get('handler') or '—'} · {alarm.get('handle_result') or '处理中'}")
            if status in ("待处理", "处理中"):
                cols = st.columns(3)
                with cols[0]:
                    if status == "待处理" and st.button("开始处理", key=f"{key_prefix}_start_{alarm_id}", width="stretch"):
                        update_alarm_status(alarm_id, "处理中", handler=st.session_state.get("logged_in_user", ""))
                        st.rerun()
                with cols[1]:
                    if st.button("处理完成", key=f"{key_prefix}_resolve_{alarm_id}", width="stretch", type="primary"):
                        update_alarm_status(alarm_id, "已处理", handler=st.session_state.get("logged_in_user", ""), handle_result="已处理")
                        st.rerun()
                with cols[2]:
                    if status == "待处理" and st.button("忽略", key=f"{key_prefix}_ignore_{alarm_id}", width="stretch"):
                        update_alarm_status(alarm_id, "已忽略", handler=st.session_state.get("logged_in_user", ""), handle_result="已忽略")
                        st.rerun()

    tabs = st.tabs(["全部告警", "待处理", "处理中", "已处理"])
    for tab, status, prefix in zip(tabs, [None, "待处理", "处理中", "已处理"], ["all", "pending", "processing", "resolved"]):
        with tab:
            try:
                query = {"limit": 200, "level": selected_level}
                if status:
                    query["status"] = status
                alarms = get_alarms(**query)
                if alarms:
                    st.caption(f"显示 {len(alarms)} 条{status or ''}告警 · 点击记录查看详情与处理操作")
                    for alarm in alarms:
                        _render_alarm_card(alarm, key_prefix=prefix)
                else:
                    empty_state("暂无" + (status or "匹配的") + "告警", "新的告警将在这里显示，可通过上方级别筛选查看。")
            except Exception as exc:
                st.warning(f"告警加载失败：{exc}")

    st.divider()
    with st.expander("演示告警与数据概览", expanded=False):
        section_header("创建测试告警", "手动创建的告警仅用于演示与流程测试。")
        with st.form("alarm_create_form", border=False):
            cols = st.columns(2)
            with cols[0]:
                test_type = st.selectbox("告警类型", ["高危操作告警", "中危操作告警", "设备异常告警", "系统告警"])
            with cols[1]:
                test_level = st.selectbox("告警级别", ["critical", "warning", "info"], format_func=lambda level: _LEVEL_LABELS.get(level, level))
            test_title = st.text_input("告警标题", placeholder="简要描述告警事件")
            test_content = st.text_area("告警内容", placeholder="补充事件详情、相关设备或异常现象", height=90)
            if st.form_submit_button("创建测试告警", type="primary"):
                if test_title.strip():
                    alarm_data = {
                        "alarm_id": f"AL-{uuid4().hex}",
                        "alarm_type": test_type, "level": test_level, "title": test_title,
                        "content": test_content or test_title, "source": "手动创建", "status": "待处理",
                        "operator": st.session_state.get("logged_in_user", "未知"), "created_at": datetime.now().isoformat(),
                    }
                    try:
                        save_alarm(alarm_data)
                        st.rerun()
                    except Exception as exc:
                        st.error(f"告警创建失败：{exc}")
                else:
                    st.warning("请填写告警标题。")
        section_header("最近告警数据", "最多展示最近 1,000 条记录。")
        try:
            all_alarms = get_alarms(limit=1000)
            if all_alarms:
                columns = {"alarm_id": "告警编号", "title": "标题", "level": "级别", "status": "状态", "created_at": "创建时间"}
                df = pd.DataFrame(all_alarms).reindex(columns=list(columns))
                df["level"] = df["level"].map(_LEVEL_LABELS).fillna(df["level"])
                st.dataframe(df.rename(columns=columns), width="stretch", hide_index=True)
            else:
                st.caption("暂无告警数据。")
        except Exception as exc:
            st.warning(f"数据加载失败：{exc}")

    if st.session_state.get("user_role") != "管理员":
        return
    with st.expander("数据清理", expanded=False):
        st.caption("清理后无法恢复。清空调试告警仅删除来源为“手动创建”的记录。")
        confirmed = st.checkbox("确认清理选定范围的告警")
        cols = st.columns(2)
        with cols[0]:
            clear_all = st.button("清空所有告警", type="secondary", disabled=not confirmed)
        with cols[1]:
            clear_test = st.button("清空调试告警", type="secondary", disabled=not confirmed)
        if confirmed and (clear_all or clear_test):
            conn = get_app_db()
            try:
                conn.execute("DELETE FROM alarms" if clear_all else "DELETE FROM alarms WHERE source = '手动创建'")
                conn.commit()
                st.rerun()
            finally:
                conn.close()
