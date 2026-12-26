"""Overview uses local, accessible counts. Detailed plots and CSV are built on demand."""
from collections import Counter
from datetime import datetime
import html

import streamlit as st

from ui_helpers import empty_state, page_header, section_header

_DECISIONS = {
    "REVIEW": "待人工复核", "NEEDS_INFO": "待补充资料", "DENY": "冲突 / 历史拒绝",
    "NO_EVIDENCE": "依据不足", "ALLOW": "历史通过",
}
_RISKS = {"HIGH": "高风险", "MEDIUM": "中风险", "LOW": "低风险", "UNKNOWN": "未定级"}


def _breakdown(counts, total):
    """Bar lengths are fractions of the same set, including uncategorised records."""
    rows = []
    for name, count in counts.items():
        width = 100 * count / max(1, total)
        rows.append(f'<div class="bar-line"><span>{html.escape(str(name))}</span>'
                    f'<div class="bar-track"><i style="width:{width:.3f}%"></i></div><b>{count}</b></div>')
    st.markdown('<div class="breakdown">' + "".join(rows) + '</div>', unsafe_allow_html=True)


def _overview(records):
    left, right = st.columns(2)
    with left, st.container(border=True):
        section_header("审核结果", "按每轮预审的原始结果统计")
        counts = Counter(r["decision"] for r in records)
        _breakdown({label: counts[key] for key, label in _DECISIONS.items()}, len(records))
    with right, st.container(border=True):
        section_header("人工复核进度", "仅统计本次范围内的最新版本")
        latest = [r for r in records if r.get("agent_json") and not r.get("child_id")]
        reviewed = sum(bool(r.get("reviewer")) for r in latest)
        pct = reviewed * 100 / len(latest) if latest else 0
        value = f"{pct:.0f}%" if latest else "—"
        st.markdown(
            f'<div class="progress-ring"><div class="ring" style="--ratio:{pct:.3f}%"><b>{value}</b></div>'
            f'<div><span>已登记意见<b>{reviewed}</b></span>'
            f'<span>尚未登记<b>{len(latest) - reviewed}</b></span></div></div>',
            unsafe_allow_html=True,
        )
    left, right = st.columns(2)
    with left, st.container(border=True):
        section_header("风险等级")
        risks = Counter(_RISKS.get(r.get("risk_level"), "未定级") for r in records)
        _breakdown({label: risks[label] for label in _RISKS.values()}, len(records))
    with right, st.container(border=True):
        section_header("操作类型")
        tasks = Counter(r.get("task_type") or "其他操作" for r in records)
        _breakdown(dict(tasks.most_common()), len(records))
    with st.container(border=True):
        section_header("操作员审核统计")
        counts = Counter(r.get("operator") or "未知" for r in records)
        st.dataframe([{"操作员": k, "审核次数": v} for k, v in counts.most_common()],
                     width="stretch", hide_index=True)


def _trend(records):
    by_day = {}
    for row in records:
        stamp = row.get("created_at") or row.get("timestamp")
        if not stamp:
            continue
        counts = by_day.setdefault(stamp[:10], Counter())
        counts["total"] += 1
        counts[row.get("decision")] += 1
        counts[row.get("risk_level")] += 1
    if not by_day:
        empty_state("暂无趋势数据", "带有审核时间的记录会自动汇总到趋势图。")
        return
    rows = []
    for day in sorted(by_day)[-30:]:
        data = by_day[day]
        rows.append({"日期": day, "总审核数": data["total"],
                     "待补或复核": data["total"] - data["DENY"] - data["ALLOW"],
                     "冲突或历史拒绝": data["DENY"],
                     "高风险": data["HIGH"], "中风险": data["MEDIUM"], "低风险": data["LOW"],
                     "冲突或历史拒绝占比": round(data["DENY"] * 100 / data["total"], 1)})
    if len(rows) == 1:
        row = rows[0]
        with st.container(border=True):
            section_header(row["日期"] + " 单日概况", "目前只有一天的记录。新增其他日期的记录后，这里会展示变化趋势。")
            _breakdown({k: row[k] for k in ("总审核数", "待补或复核", "冲突或历史拒绝")}, row["总审核数"])
            _breakdown({k: row[k] for k in ("高风险", "中风险", "低风险")}, row["总审核数"])
            st.caption(f"冲突或历史拒绝占比 {row['冲突或历史拒绝占比']:.1f}% · 未定级记录未计入风险等级")
        return

    import altair as alt
    import pandas as pd

    frame = pd.DataFrame(rows)
    charts = [
        ("每日审核量", "最近 30 个有记录的日期", ["总审核数", "待补或复核", "冲突或历史拒绝"], ["#3865dc", "#119884", "#dd6067"]),
        ("风险等级趋势", "不计入未定级记录", ["高风险", "中风险", "低风险"], ["#d44f55", "#d68923", "#16977d"]),
        ("每日冲突或历史拒绝占比", "单位为百分比", ["冲突或历史拒绝占比"], ["#9259c9"]),
    ]
    for title, description, fields, colors in charts:
        with st.container(border=True):
            section_header(title, description)
            data = frame.melt("日期", value_vars=fields, var_name="分类", value_name="数值")
            # An explicit domain keeps the axis steady while the chart's data arrives.
            ceiling = 100 if len(fields) == 1 else max(1, int(data["数值"].max()))
            plot = alt.Chart(data).mark_line(point=alt.OverlayMarkDef(size=44, filled=True),
                                             strokeWidth=2.5).encode(
                x=alt.X("日期:O", title=None, axis=alt.Axis(labelAngle=0, labelOverlap="greedy")),
                y=alt.Y("数值:Q", title=None, axis=alt.Axis(tickMinStep=1, tickCount=5),
                        scale=alt.Scale(domain=[0, ceiling], nice=True)),
                color=alt.Color("分类:N", scale=alt.Scale(domain=fields, range=colors),
                                legend=None),
                tooltip=["日期:O", "分类:N", "数值:Q"],
            ).properties(height=200)
            st.altair_chart(plot, width="stretch")
            if len(fields) > 1:
                labels = "".join(f'<span><i style="background:{color}"></i>{field}</span>'
                                 for field, color in zip(fields, colors))
                st.markdown(f'<div class="plot-legend">{labels}</div>', unsafe_allow_html=True)


def _detail(records):
    import pandas as pd

    section_header("审核记录", "导出当前展示的审核明细。")
    frame = pd.DataFrame([
        {
            "审核 ID": r.get("record_id", ""),
            "操作指令": (r.get("command") or "")[:50] + ("…" if len(r.get("command") or "") > 50 else ""),
            "决策": r.get("decision", ""),
            "风险等级": r.get("risk_level", ""),
            "置信度": r.get("confidence", 0),
            "操作员": r.get("operator", ""),
            "时间": (r.get("created_at") or r.get("timestamp") or "")[:19],
        }
        for r in records
    ])
    st.dataframe(frame, width="stretch", hide_index=True)
    st.download_button("导出 CSV", data=frame.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"审核记录_{datetime.now().strftime('%Y%m%d')}.csv",
                       mime="text/csv", on_click="ignore", icon=":material/download:")


def render_stats_page(*, get_audit_stats, get_audit_records):
    page_header("统计分析", "查看审核结果、风险分布与近期操作趋势。", "ANALYTICS")
    try:
        stats = get_audit_stats()
    except Exception:
        st.error("统计数据暂时读取失败，请稍后重试。")
        return
    with st.container(key="stats-overview"):
        labels = ("总记录", "今日记录", "待复核任务", "冲突 / 历史拒绝")
        for col, label, key in zip(st.columns(4), labels, ("total", "today", "pending", "deny")):
            col.metric(label, stats[key])
    try:
        records = get_audit_records(limit=500)
    except Exception:
        st.error("明细数据暂时读取失败，请稍后重试。")
        return
    if not records:
        empty_state("暂无审核数据", "完成一次操作审核后，即可在这里查看统计与趋势。")
        return
    st.caption(f"待复核仅计尚未登记意见的最新版本，其他指标按轮次统计。下方展示最近 {len(records)} 条，最多 500 条。")
    tabs = st.tabs(["概览", "趋势", "审核明细"], on_change="rerun", key="stats-sections")
    for tab, render in zip(tabs, (_overview, _trend, _detail)):
        if tab.open:
            with tab:
                render(records)
