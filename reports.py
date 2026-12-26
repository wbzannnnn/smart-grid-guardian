import html
import io
import json
import os
from datetime import datetime
from typing import Dict, Optional

APP_VERSION = "v3.0.0"

# PDF 导出依赖
try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    _PDF_AVAILABLE = True
except ImportError:
    _PDF_AVAILABLE = False

def _register_chinese_font():
    """注册中文字体（Windows 环境）"""
    font_paths = [
        ("chinese", "C:/Windows/Fonts/msyh.ttc", "微软雅黑"),
        ("chinese", "C:/Windows/Fonts/simhei.ttf", "黑体"),
        ("chinese", "C:/Windows/Fonts/simsun.ttc", "宋体"),
    ]
    for name, path, _ in font_paths:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(name, path))
                return name
            except Exception:
                pass
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


_CHINESE_FONT = _register_chinese_font() if _PDF_AVAILABLE else None


def _make_styles() -> Optional[Dict]:
    if not _PDF_AVAILABLE:
        return None
    return {
        "title": ParagraphStyle("title", fontName=_CHINESE_FONT, fontSize=18, leading=24,
                                alignment=1, spaceAfter=10, textColor=colors.HexColor("#1a1a2e")),
        "subtitle": ParagraphStyle("subtitle", fontName=_CHINESE_FONT, fontSize=12, leading=16,
                                   alignment=1, spaceAfter=6, textColor=colors.HexColor("#555555")),
        "section": ParagraphStyle("section", fontName=_CHINESE_FONT, fontSize=13, leading=18,
                                  spaceBefore=14, spaceAfter=6, textColor=colors.HexColor("#1a1a2e"),
                                  borderPad=4),
        "body": ParagraphStyle("body", fontName=_CHINESE_FONT, fontSize=10, leading=16,
                                spaceAfter=4, textColor=colors.black),
        "warning": ParagraphStyle("warning", fontName=_CHINESE_FONT, fontSize=10, leading=14,
                                  textColor=colors.HexColor("#c62828")),
        "small": ParagraphStyle("small", fontName=_CHINESE_FONT, fontSize=8, leading=12,
                                textColor=colors.HexColor("#888888")),
        "table_header": ParagraphStyle("th", fontName=_CHINESE_FONT, fontSize=9, leading=12,
                                       textColor=colors.white, alignment=1),
        "table_cell": ParagraphStyle("td", fontName=_CHINESE_FONT, fontSize=9, leading=13,
                                      textColor=colors.black),
    }


def _pdf_text(value):
    return html.escape(str(value or "")).replace("\n", "<br/>")


def _table_paragraphs(rows, styles):
    return [[Paragraph(_pdf_text(value), styles["table_header" if i == 0 else "table_cell"])
             for value in row] for i, row in enumerate(rows)]


def _page_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont(_CHINESE_FONT, 8)
    canvas.setFillColor(colors.HexColor("#777777"))
    canvas.drawString(doc.leftMargin, 9 * mm, f"智电卫士 | {APP_VERSION} | 演示报告")
    canvas.drawRightString(A4[0] - doc.rightMargin, 9 * mm, f"第 {doc.page} 页")
    canvas.restoreState()


def generate_audit_report_pdf(audit_data: Dict, results: Dict) -> bytes:
    """生成审核报告 PDF"""
    if not _PDF_AVAILABLE:
        raise RuntimeError("reportlab 未安装，无法生成 PDF")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20*mm, rightMargin=20*mm,
                            topMargin=20*mm, bottomMargin=20*mm)
    styles = _make_styles()
    story = []

    # 标题
    is_agent = results.get("mode") == "audit"
    if is_agent:
        story.append(Paragraph("智电卫士 · 操作票资料预审报告", styles["title"]))
        story.append(Paragraph("仅供人工复核  /  材料与引用快照", styles["subtitle"]))
    else:
        story.append(Paragraph("变电站防误操作智能审核报告", styles["title"]))
        story.append(Paragraph("Substation Anti-Misoperation Intelligent Audit Report", styles["subtitle"]))
    story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor("#6B66CC")))
    story.append(Spacer(1, 5*mm))

    # 基本信息表
    dp = results.get("decision_parsed", {})
    decision = results["decision"] if is_agent else dp.get("decision", "DENY")
    risk = dp.get("risk_level", "MEDIUM")
    risk_color = {"HIGH": "#e53935", "MEDIUM": "#fb8c00", "LOW": "#43a047"}.get(risk, "#757575")

    info_data = [
        ["项目", "内容"],
        ["报告编号", audit_data.get("record_id") or audit_data.get("ticket_no", "")],
        ["操作指令", audit_data.get("user_command", audit_data.get("command", ""))],
        ["任务类型", audit_data.get("task_type", "")],
        ["审核时间", audit_data.get("timestamp", audit_data.get("created_at", ""))],
        ["操作员", audit_data.get("operator", audit_data.get("operator_name", ""))],
        ["电站名称", audit_data.get("station_name", "")],
        ["最终决策", "允许执行 (ALLOW)" if decision == "ALLOW" else "拒绝执行 (DENY)"],
        ["风险等级", dp.get("risk_level", "MEDIUM")],
        ["置信度", f"{dp.get('confidence', 80)}%"],
    ]
    if is_agent:
        from review_agent import LABELS
        info_data = info_data[:-3] + [
            ["关联票号", audit_data.get("ticket_no") or "独立文本"],
            ["资料预审", LABELS[decision]],
            ["查证方式", results["source"]],
            ["上一轮", audit_data.get("parent_id") or "首次预审"],
        ]
    info_data = _table_paragraphs(info_data, styles)
    t = Table(info_data, colWidths=[40*mm, 130*mm], repeatRows=1, splitInRow=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#6B66CC")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), _CHINESE_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "LEFT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7ff")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(t)
    story.append(Spacer(1, 6*mm))

    if is_agent:
        story.append(Paragraph("仅供资料复核，不构成操作许可。未连接现场设备。", styles["warning"]))
        from knowledge_catalog import KINDS, official_url
        from reportlab.platypus import KeepTogether

        citations = []
        for ref in results.get("citations", []):
            row = results.get("sources", {}).get(ref["id"], {})
            source = KINDS.get(row.get("source"), "历史材料")
            title = f"[{ref['id']}] {row.get('title', '')} · {source}"
            meta = row.get("reference")
            heading = _pdf_text(title)
            if meta:
                link = meta["url"] + (f"#page={meta['page']}" if meta.get("page") else "")
                target = f"PDF 第 {meta['page']} 页" if meta.get("page") else "来源网页"
                if official_url(link):
                    heading += f'　<a href="{html.escape(link)}" color="#2658ce"><u>{target}</u></a>'
                heading += "<br/>" + _pdf_text(f"{meta['title']} · {meta['version']} · {meta['locator']}")
            elif row.get("origin"):
                heading += "<br/>" + _pdf_text(row["origin"])
            citations.append(KeepTogether([
                Paragraph(heading, styles["body"]),
                Paragraph(_pdf_text("“" + ref["quote"] + "”"), styles["body"]),
                *([Paragraph(_pdf_text(meta["scope"]), styles["small"])] if meta else []),
                Spacer(1, 2*mm),
            ]))
        for label, value in (
                ("材料摘要", results["summary"]),
                ("本轮变化", results.get("delta")),
                ("本地规则与票面冲突", "\n".join(results["issues"]) or "未命中已配置的文本规则"),
                ("材料命中片段", "\n".join(f"第 {item['start']+1} 字起 · “{item['quote']}”"
                                            for item in results.get("signals", []))),
                ("待补充材料", "\n".join(results["questions"]) or "无已识别缺项"),
                ("可选追问", "\n".join(results.get("suggestions", []))),
                ("查证依据", citations or audit_data.get("rag_context") or "暂无依据"),
                ("人工复核人", audit_data.get("reviewer")),
                ("复核意见", audit_data.get("review_note")),
                ("查证状态", results["warning"] or "已完成本轮查证"),
                ("工具记录", "\n".join(x["label"] + " · " + x["detail"] for x in results["trace"]))):
            if not value:
                continue
            heading = Paragraph(label, styles["section"])
            heading.keepWithNext = True
            story.append(heading)
            if value is citations:
                story.extend(citations)
            else:
                story.append(Paragraph(_pdf_text(value), styles["body"]))
        doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
        return buf.getvalue()

    # 多智能体意见
    story.append(Paragraph("多智能体协同审核意见", styles["section"]))

    agents = [
        ("审核员意见", results.get("auditor", ""), colors.HexColor("#e8f5e9"), colors.HexColor("#2e7d32")),
        ("红队攻击分析", results.get("red", ""), colors.HexColor("#ffebee"), colors.HexColor("#c62828")),
        ("蓝队防御分析", results.get("blue", ""), colors.HexColor("#e3f2fd"), colors.HexColor("#1565c0")),
        ("规程专家意见", results.get("expert", ""), colors.HexColor("#fff8e1"), colors.HexColor("#e65100")),
    ]
    for name, content, bg, tc in agents:
        story.append(Paragraph(f"<b>{name}</b>", ParagraphStyle("agent_h", fontName=_CHINESE_FONT,
                                                                   fontSize=10, leading=14,
                                                                   textColor=tc, spaceAfter=2)))
        story.append(Paragraph(_pdf_text(content or "（无）"), styles["body"]))
        story.append(Spacer(1, 3*mm))

    # 违规和建议
    story.append(Paragraph("合规性判定", styles["section"]))
    violations = dp.get("violations", "无")
    measures = dp.get("measures", "无")
    decision_txt = results.get("decision", "")

    story.append(Paragraph(f"<b>违反规则：</b>{_pdf_text(violations)}", styles["body"]))
    story.append(Spacer(1, 2*mm))
    story.append(Paragraph(f"<b>整改建议：</b>{_pdf_text(measures)}", styles["body"]))
    story.append(Spacer(1, 2*mm))
    story.append(Paragraph(f"<b>决策理由：</b>{_pdf_text(decision_txt)}", styles["body"]))

    # 高危警告
    if risk == "HIGH" or decision == "DENY":
        story.append(Spacer(1, 4*mm))
        warn_data = [["高危/拒绝操作，请严格执行操作票与监护制度，经主管领导审批后方可执行。"]]
        warn_data = [[Paragraph(_pdf_text(warn_data[0][0]), styles["warning"])]]
        wt = Table(warn_data, colWidths=[170*mm])
        wt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ffebee")),
            ("BOX", (0, 0), (-1, -1), 1.5, colors.HexColor("#e53935")),
            ("FONTNAME", (0, 0), (-1, -1), _CHINESE_FONT),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ]))
        story.append(wt)

    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buf.getvalue()


def generate_operation_ticket_pdf(ticket_data: Dict) -> bytes:
    """生成操作票 PDF"""
    if not _PDF_AVAILABLE:
        raise RuntimeError("reportlab 未安装，无法生成 PDF")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm,
                            topMargin=15*mm, bottomMargin=15*mm)
    styles = _make_styles()
    story = []

    story.append(Paragraph("电气操作票", styles["title"]))
    story.append(Paragraph(f"编号：{_pdf_text(ticket_data.get('ticket_no', ''))}", styles["subtitle"]))
    story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor("#6B66CC")))
    story.append(Spacer(1, 6*mm))

    # 操作票信息
    info_data = [
        ["项目", "内容"],
        ["操作票类型", ticket_data.get("ticket_type", "倒闸操作票")],
        ["变电站", ticket_data.get("station_name", "")],
        ["电压等级", ticket_data.get("voltage_level", "")],
        ["操作设备", f"{ticket_data.get('equipment_name', '')} ({ticket_data.get('equipment_no', '')})"],
        ["设备位置", ticket_data.get("location", "")],
        ["操作前状态", ticket_data.get("current_status", "")],
        ["操作后状态", ticket_data.get("target_status", "")],
        ["操作任务", ticket_data.get("command", "")],
        ["任务类型", ticket_data.get("task_type", "")],
        ["危险点分析", ticket_data.get("hazard_analysis", "（见预控措施）")],
        ["预控措施", ticket_data.get("prevention_measures", "（见操作步骤）")],
    ]
    info_data = _table_paragraphs(info_data, styles)
    t = Table(info_data, colWidths=[35*mm, 135*mm], repeatRows=1, splitInRow=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#6B66CC")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), _CHINESE_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "LEFT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7ff")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(t)
    story.append(Spacer(1, 5*mm))

    # 人员签字
    sig_data = [
        ["操作人", "监护人", "值班负责人"],
        [ticket_data.get("operator", "（签字）"), ticket_data.get("supervisor", "（签字）"), ticket_data.get("approver", "（签字）")],
        ["日期：___________", "日期：___________", "日期：___________"],
    ]
    sig_data = _table_paragraphs(sig_data, styles)
    t_sig = Table(sig_data, colWidths=[56*mm, 56*mm, 56*mm])
    t_sig.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#8b5cf6")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), _CHINESE_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dddddd")),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(t_sig)
    story.append(Spacer(1, 5*mm))

    # 操作步骤
    story.append(Paragraph("操作步骤", styles["section"]))
    steps_str = ticket_data.get("steps", "")
    if isinstance(steps_str, list):
        steps = steps_str
    elif steps_str:
        try:
            steps = json.loads(steps_str)
        except Exception:
            steps = [s.strip() for s in steps_str.split("\n") if s.strip()]
    else:
        steps = ["（无操作步骤，请生成后填写）"]

    if not isinstance(steps, list):
        raise ValueError("操作步骤必须是数组")

    step_data = [["序号", "操作步骤", "操作人", "时间", "确认"]]
    for i, s in enumerate(steps, 1):
        if isinstance(s, dict):
            op_text = s.get("operation", s.get("description", str(s)))
        else:
            op_text = str(s)
        step_data.append([str(i), op_text, "（签字）", "", "（确认）"])

    step_data = _table_paragraphs(step_data, styles)
    t2 = Table(step_data, colWidths=[12*mm, 90*mm, 25*mm, 25*mm, 25*mm], repeatRows=1, splitInRow=1)
    t2.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a1a2e")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), _CHINESE_FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("ALIGN", (1, 1), (1, -1), "LEFT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cccccc")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7ff")]),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(t2)

    # 安全注意事项
    story.append(Spacer(1, 5*mm))
    story.append(Paragraph("安全注意事项（依据GB 26860-2011）", styles["section"]))
    story.append(Paragraph(
        "1. 操作前必须核对设备名称、编号和位置<br/>"
        "2. 严格执行监护制度，必须由两人执行，一人操作，一人监护<br/>"
        "3. 重要操作由站长或值班长监护<br/>"
        "4. 操作中发现异常立即停止并报告值班负责人<br/>"
        "5. 每项操作后应检查设备状态",
        styles["body"]
    ))

    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buf.getvalue()


# ===========================================================
# ================= RAG 知识库（numpy 向量引擎 + 深度语义Embedding）=================
