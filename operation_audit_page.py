"""Ticket pre-review, follow-ups and export. Writes are explicit and retryable."""
import json
import sqlite3

import streamlit as st

import storage
from agent_views import live_progress, plain, show_evidence, show_result
from reports import _PDF_AVAILABLE
from model_gateway import has_key
from review_agent import as_record, make_agent
from review_tools import ticket_material
from ui_helpers import navigate, page_header, section_header

EXAMPLES = {
    "缺项示例": "演示站 101 线路转检修，请检查票面资料。",
    "冲突示例": "演示站 101 线路由运行转检修，票面写有无票操作断路器，监护人李工。",
    "复核示例": "演示站 101 线路由运行转检修，操作人张工，监护人李工。请核对材料是否完整。",
}


def _persist(run, save):
    try:
        save(run["record"])
    except (PermissionError, ValueError) as error:
        run["save_error"] = str(error)
    except sqlite3.IntegrityError:
        try:
            stored = storage.get_audit_record_by_id(run["record"]["record_id"])
        except sqlite3.Error:
            stored = None
        run["save_error"] = None if stored and stored.get("agent_json") == run["record"]["agent_json"] else "保存冲突，请检查最新记录。"
    except Exception:
        run["save_error"] = "保存失败，报告和关联告警未确认写入。可重试保存，无需再调用模型。"
    else:
        run["save_error"] = None


def _load_item():
    state = st.session_state
    if state.get("resume_agent_record"):
        state.pop("selected_ticket_no", None)
        record = state.pop("resume_agent_record")
        if record["operator"] == state.logged_in_user:
            state.last_audit_full = {"record": record, "result": json.loads(record["agent_json"]), "save_error": None}
            state.audit_command_text = record["command"]
            state.audit_task_type = record["task_type"]
    if state.get("agent_ticket"):
        ticket_no = state.pop("agent_ticket")
        ticket = storage.get_ticket(ticket_no, state.logged_in_user)
        state.audit_command_text = ticket_material(ticket)
        state.audit_task_type = ticket["task_type"]
        state["selected_ticket_no"] = ticket_no
        state.last_audit_full = None


def _start_over(text=""):
    state = st.session_state
    state.last_audit_full = None
    state.pop("selected_ticket_no", None)
    state.audit_command_text = text
    state.audit_task_type = "线路停送电"
    _remember_draft()


def _remember_draft():
    state = st.session_state
    if not state.get("selected_ticket_no"):
        state["review_draft"] = (state.get("audit_command_text", ""), state.get("audit_task_type"))


def _guide():
    with st.container(border=True, key="audit-guide"):
        section_header("预审流程")
        st.markdown(
            '<ol class="audit-steps">'
            '<li><strong>核对票面</strong><p>识别设备编号、状态与监护记录。</p></li>'
            '<li><strong>查阅规程</strong><p>检索知识库并核对引用原文。</p></li>'
            '<li><strong>人工复核</strong><p>按提示补充资料，保留每轮记录。</p></li>'
            '</ol>', unsafe_allow_html=True,
        )
        st.button("查看审核历史", icon=":material/history:", width="stretch",
                  on_click=navigate, args=("审核历史",), key="audit_history")


def _mode(api_key, model_name):
    if not has_key(api_key):
        with st.container(horizontal=True, key="local-mode", vertical_alignment="center"):
            st.markdown('<div class="local-mode"><span class="mode-dot"></span>本地筛查'
                        '<span>仅使用本地规则和知识库</span></div>', unsafe_allow_html=True)
            st.button("前往系统配置", icon=":material/tune:", type="tertiary",
                      on_click=navigate, args=("系统配置",))
        return
    enabled = st.toggle("使用 " + model_name + " 查证", value=True, key="use_model_audit",
                        help="开启后，本次材料及相关规程片段会发送给模型。关闭后仅在本机处理。")
    if enabled:
        st.caption("本次材料和相关规程片段将发往 DeepSeek，请只提交可外发的脱敏资料。")


def _editor(ticket, error):
    state = st.session_state
    tasks = ["线路停送电", "主变停送电", "母线倒闸", "电容器投切", "开关检修", "接地刀闸操作", "其他操作"]
    if ticket:
        state.audit_command_text = ticket_material(ticket)
        state.audit_task_type = ticket["task_type"]
    elif "audit_command_text" not in state:
        text, task = state.get("review_draft", ("", tasks[0]))
        state.audit_command_text = text
        state.audit_task_type = task or tasks[0]
    if state.get("audit_task_type") not in (None, *tasks):
        tasks.append(state.audit_task_type)

    editor, guide = st.columns([1.87, 1])
    with editor, st.container(border=True, key="audit-input"):
        if ticket:
            section_header("已关联操作票", ticket["ticket_no"])
            plain(f"{ticket.get('equipment_name') or '设备未填写'} / {ticket.get('equipment_no') or '编号未填写'}"
                  f"   ·   {ticket.get('current_status')} → {ticket.get('target_status')}")
            st.button("取消关联", on_click=_start_over)
        else:
            with st.container(horizontal=True, key="audit-examples", vertical_alignment="center"):
                section_header("提交材料")
                for label, sample in EXAMPLES.items():
                    st.button(label, on_click=_start_over, args=(sample,), type="tertiary")
        st.selectbox("任务类型", tasks, key="audit_task_type",
                     disabled=bool(ticket), on_change=_remember_draft)
        st.text_area("待查材料", placeholder="粘贴操作票或任务描述，或选择上方示例…",
                     key="audit_command_text", height=182, disabled=bool(ticket),
                     on_change=_remember_draft)
        with st.container(horizontal=True, key="audit-submit", vertical_alignment="center"):
            st.caption(f"{len(state.audit_command_text):,} / 8,000 字" if ticket else
                       "最多 8,000 字，关联票据请从操作票管理进入。")
            st.button("开始智能审核", key="btn_run_audit", type="primary", icon=":material/fact_check:",
                      on_click=_request_review, args=("",))
        if error:
            st.warning(error)
    with guide:
        _guide()


def _continuation(record, pending, api_key, model_name, error):
    with st.container(border=True, key="review-next"):
        with st.container(horizontal=True, vertical_alignment="center", key="continue-header"):
            section_header("继续核对")
            revision = not record["ticket_no"] and st.checkbox("更正原文后复查", key="revise_" + record["record_id"])
        if revision:
            st.text_area("更正后的完整材料", value=record["command"], height=160,
                         key="replacement_" + record["record_id"], max_chars=8000)
            st.caption("本轮仅检查更正后的文本。上轮记录及已产生的告警仍保留，需另行处理。")
        else:
            st.text_area("补充资料", key="extra_" + record["record_id"], max_chars=2000,
                         placeholder="例如，票面初始状态为运行，监护人李工。", height=100)
        if has_key(api_key):
            _mode(api_key, model_name)
        with st.container(horizontal=True, key="continue-actions"):
            st.button("更正并复查" if revision else "补充并复查", type="primary", key="continue_review",
                      disabled=pending, icon=":material/refresh:", on_click=_request_review,
                      args=(record["record_id"],))
            st.button("新建预审", on_click=_start_over, disabled=pending)
        if pending and st.checkbox("我已下载报告，放弃本轮未保存的记录"):
            st.button("放弃并新建", on_click=_start_over)
        if error:
            st.warning(error)


def _exports(record, result, generate_pdf):
    with st.container(horizontal=True, key="review-downloads"):
        st.download_button("查证记录", data=json.dumps({**record, "agent_json": result}, ensure_ascii=False, indent=2),
                           file_name=record["record_id"] + ".json", mime="application/json", icon=":material/download:",
                           on_click="ignore", width="stretch")
        if _PDF_AVAILABLE:
            st.download_button("预审报告 PDF", data=lambda: generate_pdf(record, result),
                               file_name=record["record_id"] + ".pdf", mime="application/pdf",
                               icon=":material/picture_as_pdf:", on_click="ignore", width="stretch")
    if not _PDF_AVAILABLE:
        st.caption("PDF 暂不可用，可下载完整查证记录。")


def _request_review(parent_id):
    # Read the submitted widget values after app.py has rechecked the signed-in user.
    st.session_state.requested_review = parent_id


def _run_requested(parent_id, ticket, get_kb, api_key, api_base_url, model_name, thinking, save):
    state = st.session_state
    previous = state.get("last_audit_full")
    if previous and previous.get("save_error"):
        return "请先重试保存当前报告。"
    if (previous["record"]["record_id"] if previous else "") != parent_id:
        return "任务已更新，请查看最新一轮。"
    if previous:
        record = previous["record"]
        revision = not record["ticket_no"] and state.get("revise_" + parent_id)
        key = ("replacement_" if revision else "extra_") + parent_id
        addition = state.get(key, "").strip()
        if len(addition) < 2:
            return "请填写本轮新增的资料。"
        if revision and addition == record["command"]:
            return "请先修改原文。"
        material = addition if revision else record["command"] + "\n补充材料：" + addition
        task = record["task_type"]
        if record["ticket_no"]:
            try:
                ticket = storage.get_ticket(record["ticket_no"], state.logged_in_user)
            except PermissionError as error:
                return str(error)
            if ticket["updated_at"] != previous["result"].get("ticket_version"):
                return "原票已变化，请从票据记录发起新的预审。"
    else:
        task = ticket["task_type"] if ticket else state.audit_task_type
        material = ticket_material(ticket) if ticket else state.audit_command_text
    material = material.strip()
    if not 4 <= len(material) <= 8000:
        return "整份材料需要 4 至 8000 字，请检查后提交。"

    agent_key = api_key if has_key(api_key) and state.get("use_model_audit") else ""
    slot = st.empty()
    try:
        with slot.container():
            progress = live_progress("正在核对材料")
            agent = make_agent(get_kb(), agent_key, api_base_url, model_name, thinking)
            result = agent.run(material, ticket=ticket, task_type=task, on_progress=progress)
            if previous:
                old = previous["result"]
                result["revision"] = "更正" if revision else "补充"
                result["delta"] = (f"与上一轮相比，待补项从 {len(old['questions'])} 项变为 {len(result['questions'])} 项，"
                                   f"冲突提示从 {len(old['issues'])} 项变为 {len(result['issues'])} 项。")
                result["removed"] = [x for x in old["issues"] + old["questions"]
                                     if x not in result["issues"] + result["questions"]]
            record = as_record(result, text=material, task_type=task, owner=state.logged_in_user,
                               ticket=ticket, station=state.get("station_name", ""), parent_id=parent_id)
            run = {"record": record, "result": json.loads(record["agent_json"])}
            state.last_audit_full = run
            _persist(run, save)
            if not ticket:
                state.pop("review_draft", None)
    except Exception:
        return "本轮未完成。请检查输入材料和知识库后重试。"
    finally:
        slot.empty()
    return ""


def render_operation_audit_page(*, get_kb, api_key, api_base_url, model_name, save_audit_record,
                                generate_audit_report_pdf, thinking="disabled"):
    state = st.session_state
    parent_id = state.pop("requested_review", None)
    try:
        _load_item()
        ticket = {}
        if not state.get("last_audit_full") and state.get("selected_ticket_no"):
            ticket = storage.get_ticket(state.selected_ticket_no, state.logged_in_user)
    except (ValueError, PermissionError):
        st.error("无法载入该任务，请在记录列表中重新选择。")
        st.button("新建预审", on_click=_start_over)
        return
    error = ""
    if parent_id is not None:
        error = _run_requested(parent_id, ticket, get_kb, api_key, api_base_url, model_name, thinking, save_audit_record)
    run = state.get("last_audit_full")
    if not run:
        page_header("操作票预审", "按原文核对缺项和冲突，结果仅供人工复核。", "TICKET REVIEW")
        _mode(api_key, model_name)
        _editor(ticket, error)
        return

    record, result = run["record"], run["result"]
    if run.get("save_error") and state.get("retry_save_audit"):
        _persist(run, save_audit_record)
    pending = bool(run.get("save_error"))
    time = str(record.get("timestamp") or record["created_at"])[:19].replace("T", " ")
    with st.container(horizontal=True, vertical_alignment="center", key="report-heading"):
        archived = "未保存" if pending else "已归档"
        page_header("预审结果", f"{time} · {record['task_type']} · {archived}", "REVIEW REPORT")
        _exports(record, result, generate_audit_report_pdf)
    if pending:
        st.error(run["save_error"])
        st.button("重试保存报告", key="retry_save_audit")
    elif result["issues"]:
        st.caption("本轮冲突已同步至告警中心。")
    left, right = st.columns([1.35, 1])
    with left:
        show_result(result, with_evidence=False, record_id=record["record_id"])
        with st.expander("本轮材料", icon=":material/description:"):
            st.caption((record["ticket_no"] or "独立文本") + " · " + record["record_id"])
            plain(record["command"])
        _continuation(record, pending, api_key, model_name, error)
    with right:
        show_evidence(result, trace_key="live_trace_" + record["record_id"])
        st.button("查看审核历史", icon=":material/history:", on_click=navigate,
                  args=("审核历史",), width="stretch")
