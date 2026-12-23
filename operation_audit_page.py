"""Ticket pre-review, follow-ups and export. Writes are explicit and retryable."""
import json
import sqlite3

import streamlit as st

import storage
from agent_views import plain, show_result
from model_gateway import has_key
from review_agent import as_record, make_agent
from review_tools import ticket_material
from ui_helpers import page_header, section_header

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
    st.session_state.last_audit_full = None
    st.session_state.pop("selected_ticket_no", None)
    st.session_state.audit_command_text = text
    st.session_state.audit_task_type = "线路停送电"


def render_operation_audit_page(*, get_kb, api_key, api_base_url, model_name, save_audit_record,
                                generate_audit_report_pdf, thinking="disabled"):
    state = st.session_state
    page_header("操作票预审 Agent", "核对票面、查阅规程、跟踪补充资料。仅提供资料预审，不控制设备或签发许可。", "AGENT / REVIEW")
    try:
        _load_item()
    except (ValueError, PermissionError):
        st.error("无法载入该任务，请在记录列表中重新选择。")
        return
    run = state.get("last_audit_full")
    pending = bool(run and run.get("save_error"))
    if not has_key(api_key):
        with st.container(key="local-mode", horizontal=True, vertical_alignment="center"):
            st.info("当前使用本地规则和知识库。连接 DeepSeek 后可由模型选择查询工具并核验引用。", icon=":material/info:")
            if st.button("前往系统配置", icon=":material/tune:"):
                state.current_page = "系统配置"
                st.rerun()
    online = has_key(api_key) and st.toggle("使用 " + model_name + " 查证", value=True, key="use_model_audit",
        help="开启后，本次材料及相关规程片段会发送给模型。关闭后仅在本机处理。")
    if online:
        st.caption("开启模型查证后，本轮材料及相关规程片段会发往 DeepSeek。仅提交可外发的脱敏资料。")
    agent_key = api_key if online else ""
    if not run:
        ticket = {}
        if state.get("selected_ticket_no"):
            try:
                ticket = storage.get_ticket(state.selected_ticket_no, state.logged_in_user)
            except PermissionError as error:
                st.error(str(error))
                st.button("新建预审", on_click=_start_over)
                return
            st.caption("已关联操作票 · " + ticket["ticket_no"])
            plain(f"{ticket.get('equipment_name') or '设备未填写'} / {ticket.get('equipment_no') or '编号未填写'}"
                  f"   ·   {ticket.get('current_status')} → {ticket.get('target_status')}")
            st.button("取消关联", on_click=_start_over)
        else:
            with st.container(key="audit-examples"):
                for col, (label, sample) in zip(st.columns(3), EXAMPLES.items()):
                    col.button(label, on_click=_start_over, args=(sample,), width="stretch")
        with st.container(border=True, key="audit-input"):
            tasks = ["线路停送电", "主变停送电", "母线倒闸", "电容器投切", "开关检修", "接地刀闸操作", "其他操作"]
            if state.get("audit_task_type") not in (None, *tasks):
                tasks.append(state.audit_task_type)
            task_type = st.selectbox("任务类型", tasks, key="audit_task_type", disabled=bool(ticket))
            if ticket:
                state.audit_command_text = ticket_material(ticket)
            material = st.text_area("待查材料", placeholder="粘贴操作票或任务描述，也可以先选择上方示例。",
                                    key="audit_command_text", height=165, disabled=bool(ticket))
            st.caption("原文最多 8000 字。未关联票据时只核对输入文本，关联操作票请从「操作票管理」进入。")
            start = st.button("开始智能审核", key="btn_run_audit", type="primary", width="stretch", icon=":material/fact_check:")
        parent = ""
    else:
        record, result = run["record"], run["result"]
        with st.container(border=True, key="review-material"):
            section_header("本轮预审", str(record.get("timestamp") or record["created_at"])[:19].replace("T", " ") + " · " + (record["ticket_no"] or "独立文本"))
            plain(record["command"])
        if pending:
            st.error(run["save_error"])
            if st.button("重试保存报告", key="retry_save_audit"):
                _persist(run, save_audit_record)
                st.rerun()
        else:
            st.caption("已归档 · " + record["record_id"] + (" · 已同步冲突告警" if result["issues"] else ""))
        show_result(result)
        with st.container(border=True):
            section_header("继续核对", "补充资料或更正文本后重新查证，每一轮都保留独立记录。")
            revision = not record["ticket_no"] and st.checkbox("更正原文后复查", key="revise_" + record["record_id"])
            if revision:
                addition = st.text_area("更正后的完整材料", value=record["command"], height=160,
                                        key="replacement_" + record["record_id"], max_chars=8000)
                st.caption("本轮仅检查更正后的文本。上轮记录及已产生的告警仍保留，需另行处理。")
            else:
                addition = st.text_area("补充资料", key="extra_" + record["record_id"], max_chars=2000,
                                        placeholder="例如，票面初始状态为运行，监护人李工。")
            left, right = st.columns([2, 1])
            start = left.button("更正并复查" if revision else "补充并复查", type="primary", key="continue_review",
                                disabled=pending, width="stretch")
            right.button("新建预审", on_click=_start_over, disabled=pending, width="stretch")
            if pending and st.checkbox("我已下载报告，放弃本轮未保存的记录"):
                st.button("放弃并新建", on_click=_start_over)
        with st.container(horizontal=True):
            st.download_button("下载完整查证记录", data=json.dumps({**record, "agent_json": result}, ensure_ascii=False, indent=2),
                               file_name=record["record_id"] + ".json", mime="application/json", icon=":material/download:")
            try:
                if state.get("review_pdf_id") != record["record_id"]:
                    state.review_pdf_data = generate_audit_report_pdf(record, result)
                    state.review_pdf_id = record["record_id"]
                st.download_button("下载预审报告 PDF", data=state.review_pdf_data,
                                   file_name=record["record_id"] + ".pdf", mime="application/pdf", icon=":material/picture_as_pdf:")
            except Exception:
                st.warning("PDF 暂不可用，可下载完整查证记录。")
        if start and len(addition.strip()) < 2:
            st.warning("请填写本轮新增的资料。")
            return
        if start and revision and addition.strip() == record["command"]:
            st.warning("请先修改原文。")
            return
        material = addition.strip() if revision else record["command"] + "\n补充材料：" + addition.strip()
        task_type = record["task_type"]
        parent = record["record_id"]
        ticket = {}
        if start and record["ticket_no"]:
            try:
                ticket = storage.get_ticket(record["ticket_no"], state.logged_in_user)
            except PermissionError as error:
                st.error(str(error))
                return
            if ticket["updated_at"] != result.get("ticket_version"):
                st.error("原票已变化，请从票据记录发起新的预审。")
                return

    if st.button("查看审核历史", icon=":material/history:"):
        state.pop("focused_audit", None)
        state.current_page = "审核历史"
        st.rerun()
    if not start:
        return
    material = material.strip()
    if not 4 <= len(material) <= 8000:
        st.warning("整份材料需要 4 至 8000 字，请检查后提交。")
        return
    try:
        with st.status("正在核对材料…", expanded=True) as status:
            agent = make_agent(get_kb(), agent_key, api_base_url, model_name, thinking)
            result = agent.run(material, ticket=ticket, task_type=task_type, on_progress=st.text)
            delta = ""
            if run:
                old = run["result"]
                delta = (f"与上一轮相比，待补项从 {len(old['questions'])} 项变为 {len(result['questions'])} 项，"
                         f"冲突提示从 {len(old['issues'])} 项变为 {len(result['issues'])} 项。")
                result["revision"] = "更正" if revision else "补充"
                result["delta"] = delta
                result["removed"] = [x for x in old["issues"] + old["questions"]
                                     if x not in result["issues"] + result["questions"]]
            record = as_record(result, text=material, task_type=task_type, owner=state.logged_in_user,
                               ticket=ticket, station=state.get("station_name", ""), parent_id=parent)
            run = {"record": record, "result": json.loads(record["agent_json"])}
            state.last_audit_full = run
            _persist(run, save_audit_record)
            status.update(label="预审结束", state="complete", expanded=False)
        st.rerun()
    except Exception:
        st.error("本轮未完成。请检查输入材料和知识库后重试。")
