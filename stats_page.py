from datetime import datetime

import pandas as pd
import streamlit as st

from ui_helpers import empty_state, page_header, section_header

_CHART_BLUE = "#2563eb"
_CHART_SERIES = ["#2563eb", "#64748b", "#cbd5e1"]


def render_stats_page(*, get_audit_stats, get_audit_records):
    page_header("统计分析", "查看审核结果、风险分布与近期操作趋势。", "数据中心")

    try:
        stats = get_audit_stats()
    except Exception:
        st.error("统计数据暂时读取失败，请稍后重试。")
        return

    with st.container(border=True):
        metric_cols = st.columns(4)
        for col, label, value in zip(
            metric_cols,
            ["总记录", "今日记录", "待复核任务", "冲突 / 历史拒绝"],
            [stats["total"], stats["today"], stats["pending"], stats["deny"]],
        ):
            with col:
                st.metric(label, value)
        st.caption(f"历史通过 {stats['allow']} 条。待复核任务只统计最新、尚未登记意见的预审。其他记录按轮次计数。")

    try:
        records = get_audit_records(limit=500)
    except Exception:
        st.error("明细数据暂时读取失败，请稍后重试。")
        return

    st.caption(f"顶部指标涵盖全部记录。下方图表和明细展示最近 {len(records)} 条审核，最多 500 条。")
    if not records:
        empty_state("暂无审核数据", "完成一次操作审核后，即可在这里查看统计与趋势。")
        return

    tab_overview, tab_trend, tab_detail = st.tabs(["概览", "趋势", "审核明细"])

    with tab_overview:
        left, right = st.columns(2)
        with left:
            with st.container(border=True):
                section_header("审核决策")
                decision_df = pd.DataFrame({
                    "决策": ["历史通过", "冲突 / 历史拒绝", "待补充", "待复核", "依据不足"],
                    "数量": [
                        sum(1 for r in records if r.get("decision") == "ALLOW"),
                        sum(1 for r in records if r.get("decision") == "DENY"),
                        *(sum(r.get("decision") == k for r in records) for k in ("NEEDS_INFO", "REVIEW", "NO_EVIDENCE")),
                    ],
                })
                st.bar_chart(decision_df.set_index("决策"), color=_CHART_BLUE, height=250)
        with right:
            with st.container(border=True):
                section_header("风险等级")
                risk_counts = {}
                risk_labels = {"HIGH": "高风险", "MEDIUM": "中风险", "LOW": "低风险", "UNKNOWN": "未定级"}
                for r in records:
                    risk = r.get("risk_level", "MEDIUM")
                    label = risk_labels.get(risk, risk)
                    risk_counts[label] = risk_counts.get(label, 0) + 1
                risk_df = pd.DataFrame([{"风险等级": k, "数量": v} for k, v in risk_counts.items()])
                st.bar_chart(risk_df.set_index("风险等级"), color=_CHART_BLUE, height=250)

        left, right = st.columns(2)
        with left:
            with st.container(border=True):
                section_header("操作类型")
                task_counts = {}
                for r in records:
                    task_type = r.get("task_type", "其他操作")
                    task_counts[task_type] = task_counts.get(task_type, 0) + 1
                task_df = pd.DataFrame([
                    {"操作类型": k, "审核次数": v}
                    for k, v in sorted(task_counts.items(), key=lambda item: -item[1])
                ])
                st.bar_chart(task_df.set_index("操作类型"), color=_CHART_BLUE, height=250)
        with right:
            with st.container(border=True):
                section_header("人工复核进度", "仅统计下方范围内的最新版本")
                new = [r for r in records if r.get("agent_json") and not r.get("child_id")]
                st.metric("已登记意见", f"{sum(bool(r.get('reviewer')) for r in new)} / {len(new)}")
                st.caption("旧版记录与已有下一轮的记录不参与此项统计。")

        section_header("操作员审核统计")
        op_counts = {}
        for r in records:
            operator = r.get("operator", "未知")
            op_counts[operator] = op_counts.get(operator, 0) + 1
        op_df = pd.DataFrame([
            {"操作员": k, "审核次数": v}
            for k, v in sorted(op_counts.items(), key=lambda item: -item[1])
        ])
        st.dataframe(op_df, width="stretch", hide_index=True)

    with tab_trend:
        date_counts = {}
        risk_trend = {}
        for r in records:
            timestamp = r.get("created_at", "") or r.get("timestamp", "")
            if not timestamp:
                continue
            date_key = timestamp[:10]
            date_counts.setdefault(date_key, {"total": 0, "allow": 0, "deny": 0})
            date_counts[date_key]["total"] += 1
            if r.get("decision") == "ALLOW":
                date_counts[date_key]["allow"] += 1
            elif r.get("decision") == "DENY":
                date_counts[date_key]["deny"] += 1
            risk = r.get("risk_level", "MEDIUM")
            risk_trend.setdefault(date_key, {"HIGH": 0, "MEDIUM": 0, "LOW": 0})
            risk_trend[date_key][risk] = risk_trend[date_key].get(risk, 0) + 1

        if date_counts:
            sorted_dates = sorted(date_counts)[-30:]
            section_header("每日审核量", "展示最近 30 个有审核记录的日期。")
            trend_df = pd.DataFrame([
                {
                    "日期": d,
                    "总审核数": date_counts[d]["total"],
                    "待补或复核": date_counts[d]["total"] - date_counts[d]["deny"] - date_counts[d]["allow"],
                    "冲突或历史拒绝": date_counts[d]["deny"],
                }
                for d in sorted_dates
            ])
            st.line_chart(trend_df.set_index("日期"), color=_CHART_SERIES, height=280)

            section_header("风险等级趋势", "未定级记录不进入此图。")
            risk_trend_df = pd.DataFrame([
                {
                    "日期": d,
                    "高风险": risk_trend[d].get("HIGH", 0),
                    "中风险": risk_trend[d].get("MEDIUM", 0),
                    "低风险": risk_trend[d].get("LOW", 0),
                }
                for d in sorted_dates
            ])
            st.line_chart(risk_trend_df.set_index("日期"), color=_CHART_SERIES, height=280)

            section_header("每日冲突或历史拒绝占比")
            deny_rate_df = pd.DataFrame([
                {
                    "日期": d,
                    "冲突或历史拒绝 (%)": round(date_counts[d]["deny"] / date_counts[d]["total"] * 100, 1),
                }
                for d in sorted_dates
            ])
            st.line_chart(deny_rate_df.set_index("日期"), color=_CHART_BLUE, height=250)
        else:
            empty_state("暂无趋势数据", "带有审核时间的记录会自动汇总到趋势图。")

    with tab_detail:
        section_header("审核记录", "导出当前展示的审核明细。")
        df_records = pd.DataFrame([
            {
                "审核 ID": r.get("record_id", ""),
                "操作指令": (r.get("command", "") or "")[:50] + ("…" if len(r.get("command", "") or "") > 50 else ""),
                "决策": r.get("decision", ""),
                "风险等级": r.get("risk_level", ""),
                "置信度": r.get("confidence", 0),
                "操作员": r.get("operator", ""),
                "时间": (r.get("created_at", "") or r.get("timestamp", ""))[:19],
            }
            for r in records
        ])
        st.dataframe(df_records, width="stretch", hide_index=True)
        st.download_button(
            label="导出 CSV",
            data=df_records.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"审核记录_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv",
        )
