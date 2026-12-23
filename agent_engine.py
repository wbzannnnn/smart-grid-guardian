"""Legacy five-role demo, retained for regression comparisons only. The UI uses review_agent."""
import hashlib
import json
import logging
import random
import re
import threading
import time
from contextvars import ContextVar
from datetime import datetime
from typing import Dict, List, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from screening import _check_five_preventions_impl, _validate_operation_compliance_impl

logger = logging.getLogger(__name__)

def _format_five_preventions_result(command: str) -> str:
    result = _check_five_preventions_impl(command)
    if result["violations"]:
        return "五防校验结果：\n" + "\n".join(result["violations"])
    return "五防校验结果：✅ 未检测到明显违反五防规则的情况，但应以实际设备状态和操作票为准。"


@tool
def check_five_preventions(command: str) -> str:
    """五防规则校验工具。检查操作指令是否违反五防规则（防止误分/误合断路器、防止带负荷拉/合隔离开关、防止带电挂接地线、防止带接地线合断路器、防止误入带电间隔）。
    输入：完整的操作指令文字。
    返回：逐项五防规则校验结果，标注是否违反。
    """
    return _format_five_preventions_result(command)

@tool
def analyze_topology(command: str) -> str:
    """拓扑分析工具。分析操作指令涉及的设备、回路及相互关系，返回拓扑结构描述。
    输入：操作指令。
    返回：设备关系图描述、涉及的一次设备清单及状态。
    """
    return _analyze_topology_impl(command)


def _analyze_topology_impl(command: str) -> str:
    devices = []
    if "线路" in command or "断路器" in command or "隔离开关" in command:
        devices.append("断路器（Q F）")
        devices.append("线路隔离开关")
        devices.append("母线隔离开关")
    if "主变" in command or "变压器" in command:
        devices.append("主变压器")
        devices.append("高/中/低压侧断路器")
    if "母线" in command:
        devices.append("母线")
        devices.append("母线隔离开关")
    if "接地" in command:
        devices.append("接地刀闸/接地线")
    if not devices:
        devices = ["断路器", "隔离开关", "母线", "接地装置"]
    return (
        "拓扑分析结果：\n"
        f"涉及设备：{'、'.join(dict.fromkeys(devices))}\n"
        "设备关系：按典型变电站单母线或双母线结构，操作需严格按顺序执行。\n"
        "建议操作顺序：断开断路器 → 拉开隔离开关 → 验电 → 挂接地线。"
    )


_SCADA_CACHE_LOCK = threading.RLock()
_SCADA_CONTEXT = ContextVar("audit_scada_context", default=None)


def _active_scada_context():
    context = _SCADA_CONTEXT.get()
    if context is None:
        context = {"audit_id": None, "command": "", "task_type": "", "snapshot": {}}
        _SCADA_CONTEXT.set(context)
    return context


def _normalize_scada_device_key(device: str) -> str:
    # Keep equipment type and voltage: 101 breaker and 101 isolator are distinct.
    return re.sub(r"\s+", "", str(device or "")).upper() or "UNKNOWN"


def _set_active_scada_context(audit_id: str, command: str, task_type: str):
    return _SCADA_CONTEXT.set({"audit_id": audit_id, "command": command,
                               "task_type": task_type, "snapshot": {}})


def _clear_active_scada_context(token):
    _SCADA_CONTEXT.reset(token)


def _build_scada_snapshot(device: str) -> str:
    with _SCADA_CACHE_LOCK:
        audit_id = _active_scada_context().get("audit_id") or "default"
        command = _active_scada_context().get("command", "")
        task_type = _active_scada_context().get("task_type", "")

    norm_key = _normalize_scada_device_key(device)
    seed_src = f"{audit_id}|{norm_key}|{task_type}"
    seed = int(hashlib.sha256(seed_src.encode("utf-8")).hexdigest()[:16], 16)
    rng = random.Random(seed)

    combined = f"{task_type} {command}"
    if any(k in combined for k in ["停电", "转检修", "转冷备用", "退出运行"]):
        preferred_status = "运行中"
    elif any(k in combined for k in ["送电", "恢复运行", "恢复送电", "投入"]):
        preferred_status = "冷备用"
    else:
        preferred_status = None

    statuses = ["运行中", "热备用", "冷备用", "检修中"]
    states = ["正常", "轻载", "重载", "告警"]
    status = preferred_status or rng.choice(statuses)
    state = "正常" if preferred_status else rng.choice(states)

    if "主变" in device or "变压器" in device:
        load = rng.randint(45, 78) if preferred_status == "运行中" else rng.randint(0, 35)
        temp = rng.randint(48, 66) if preferred_status == "运行中" else rng.randint(28, 45)
        return f"设备：{device}\n运行状态：{status}\n负载率：{load}%\n油温：{temp}℃\n状态：{state}"
    if "母线" in device:
        volt = round(rng.uniform(219.0, 225.0), 1) if preferred_status == "运行中" else round(rng.uniform(0.0, 5.0), 1)
        return f"设备：{device}\n运行状态：{status}\n电压：{volt}kV\n状态：{state}"

    current = round(rng.uniform(65.0, 120.0), 1) if preferred_status == "运行中" else round(rng.uniform(0.0, 12.0), 1)
    return f"设备：{device}\n运行状态：{status}\n电流：{current}A\n状态：{state}"


@tool
def query_scada_status(device: str) -> str:
    """SCADA 数据查询工具。查询指定设备的实时运行状态、负载情况。
    输入：设备名称或编号。
    返回：设备当前运行状态、负载率、相关参数。
    """
    return _query_scada_status_impl(device)


def _query_scada_status_impl(device: str) -> str:
    norm_key = _normalize_scada_device_key(device)
    with _SCADA_CACHE_LOCK:
        snapshot = _active_scada_context().setdefault("snapshot", {})
        if norm_key not in snapshot:
            snapshot[norm_key] = _build_scada_snapshot(device)
        return snapshot[norm_key]

def _format_operation_compliance_result(command: str) -> str:
    result = _validate_operation_compliance_impl(command)
    if not result["issues"]:
        return "合规性判定：✅ 未发现明显违规项。建议严格执行操作票制度和监护制度。"
    return "合规性判定：\n" + "\n".join(result["issues"]) + "\n\n请严格按规程执行操作。"


@tool
def validate_operation_compliance(command: str) -> str:
    """操作合规性验证工具。综合规程、五防、设备状态判断操作是否合规，返回具体违规条款和改进建议。
    输入：完整操作指令。
    返回：合规性判定及整改建议列表。
    """
    return _format_operation_compliance_result(command)


def _find_next_keyword(text: str, keywords: List[str], start: int = 0) -> int:
    hits = []
    for keyword in keywords:
        idx = text.find(keyword, start)
        if idx >= 0:
            hits.append(idx)
    return min(hits) if hits else -1


def _is_standard_line_outage_sequence(command: str, task_type: str = "") -> bool:
    text = re.sub(r"\s+", "", str(command or ""))
    scene = f"{task_type}{text}"
    if "线路" not in scene:
        return False
    if not any(flag in scene for flag in ("停电", "冷备用", "退出运行")):
        return False

    breaker_idx = _find_next_keyword(text, ["断路器", "开关柜断路器"])
    line_iso_idx = _find_next_keyword(text, ["线路侧隔离开关", "线路侧刀闸", "线路侧隔离刀闸"], breaker_idx + 1 if breaker_idx >= 0 else 0)
    bus_iso_idx = _find_next_keyword(text, ["母线侧隔离开关", "母线侧刀闸", "母线侧隔离刀闸"], line_iso_idx + 1 if line_iso_idx >= 0 else 0)
    return breaker_idx >= 0 and line_iso_idx > breaker_idx and bus_iso_idx > line_iso_idx


def _build_rule_based_audit_summary(command: str, task_type: str = "") -> Dict:
    five = _check_five_preventions_impl(command)
    compliance = _validate_operation_compliance_impl(command)
    matched_patterns = []
    if _is_standard_line_outage_sequence(command, task_type):
        matched_patterns.append("线路停电顺序符合“先断断路器→再拉线路侧→最后拉母线侧”")

    safe_to_allow = five["ok"] and compliance["ok"] and bool(matched_patterns)
    return {
        "five_preventions_ok": five["ok"],
        "five_preventions_violations": five["violations"],
        "compliance_ok": compliance["ok"],
        "compliance_issues": compliance["issues"],
        "matched_patterns": matched_patterns,
        "safe_to_allow": safe_to_allow,
    }


class PowerStationAgent:


    def __init__(
        self,
        name: str,
        system_prompt: str,
        api_key: str,
        base_url: str,
        model: str = "deepseek-chat",
        rag_kb=None,
        enable_cache: bool = True,
        max_retries: int = 1,
        thinking: str = "disabled",
    ):
        self.name = name
        self.system_prompt = system_prompt
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.rag_kb = rag_kb
        self.enable_cache = enable_cache
        self.max_retries = max(1, min(int(max_retries), 3))
        self.thinking = thinking
        self._cache: Dict[str, str] = {}
        self._llm = None

    def _get_llm(self):
        if self._llm is None:
            llm_kwargs = {
                "model": self.model,
                "openai_api_key": self.api_key,
                "openai_api_base": self.base_url,
                "temperature": 0.2,
                "max_tokens": 260,
                "timeout": 20,
                "max_retries": 0,
            }
            if self.thinking in {"disabled", "off", "false", "0"}:
                llm_kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
            self._llm = ChatOpenAI(**llm_kwargs)
        return self._llm

    def run(self, user_input: str, context: Optional[Dict] = None) -> str:
        """执行智能体推理（单轮角色分析，复用共享工具上下文）"""
        ctx = context or {}
        shared_tool_context = str(ctx.get("shared_tool_context") or "").strip()
        rag_context = str(ctx.get("context") or "").strip()
        cache_src = json.dumps(
            {
                "name": self.name,
                "input": user_input,
                "shared_tool_context": shared_tool_context[:1800],
                "rag_context": rag_context[:600],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        cache_key = hashlib.sha256(cache_src.encode("utf-8")).hexdigest()
        if self.enable_cache and cache_key in self._cache:
            return self._cache[cache_key]

        if shared_tool_context:
            context_blocks = [f"【共享工具结果】\n{shared_tool_context}\n【/共享工具结果】"]
            context_blocks.append(f"【操作指令】\n{user_input}")
            input_text = "\n\n".join(context_blocks)
        else:
            rag_ctx = self._build_rag_context(user_input)
            input_text = f"{rag_ctx}\n\n操作指令：{user_input}" if rag_ctx else user_input

        last_err = None
        for attempt in range(self.max_retries):
            try:
                llm = self._get_llm()
                result = llm.invoke(
                    [
                        SystemMessage(content=self.system_prompt),
                        HumanMessage(content=input_text),
                    ]
                )
                output = result.content if hasattr(result, "content") else str(result)
                if isinstance(output, list):
                    output = "".join(str(item) for item in output)
                output = str(output).strip()
                if not output:
                    raise ValueError("Empty model response")
                if self.enable_cache:
                    if len(self._cache) >= 30:
                        self._cache.pop(next(iter(self._cache)))
                    self._cache[cache_key] = output
                return output
            except Exception as e:
                last_err = e
                if attempt + 1 < self.max_retries:
                    time.sleep(attempt + 1)

        raise RuntimeError(f"{self.name} 服务暂不可用，请检查连接和模型配置") from None

    def _rag_retrieve(self, query: str, top_k: int = 3) -> str:
        """从 RAG 知识库快速检索相关规程"""
        if not self.rag_kb:
            return ""
        try:
            docs = self.rag_kb.search(query, top_k=top_k, use_llm_embed=False)
            if not docs:
                return ""
            lines = [f"【{d['category']}】{d['title']}：{d['content'][:300]}" for d in docs]
            return "\n\n---\n".join(lines)
        except Exception:
            return ""

    def _build_rag_context(self, user_input: str) -> str:
        rag = self._rag_retrieve(user_input, top_k=3)
        if rag:
            return f"\n\n【RAG 检索参考】\n{rag}\n【/RAG 参考】"
        return ""


class AgentDebateSystem:
    """多智能体博弈系统 - 优化版（并行 + 精简）"""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str = "deepseek-chat",
        rag_kb=None,
        final_decision: bool = False,
        thinking: str = "disabled",
    ):
        if not api_key:
            raise ValueError("⚠️ API Key 未配置！")
        self.final_decision = final_decision
        self.rag_kb = rag_kb
        self.model = model
        self.api_key = api_key
        self.base_url = base_url

        self.agents = {
            "auditor": PowerStationAgent(
                name="👮 审核员",
                system_prompt="""你是变电站操作审核员。基于给定共享结果直接形成审核意见。
要求：
- 只写结论、依据、风险点
- 不写分析步骤，不写工具名和代码名
- 控制在80-120字""",
                api_key=api_key,
                base_url=base_url,
                model=model,
                rag_kb=rag_kb,
                thinking=thinking,
            ),
            "red": PowerStationAgent(
                name="🥷 红队攻击手",
                system_prompt="""你是电力安全红队攻击手。基于给定共享结果指出最危险的1-2个风险点。
要求：
- 只写风险点和后果
- 不写分析步骤，不写工具名和代码名
- 控制在60-100字""",
                api_key=api_key,
                base_url=base_url,
                model=model,
                rag_kb=rag_kb,
                thinking=thinking,
            ),
            "blue": PowerStationAgent(
                name="🛡️ 蓝队防御者",
                system_prompt="""你是蓝队防御者。基于给定共享结果做安规复核。
要求：
- 直接写是否违规、对应规则、风险等级
- 不写分析步骤，不写工具名和代码名
- 控制在60-100字""",
                api_key=api_key,
                base_url=base_url,
                model=model,
                rag_kb=rag_kb,
                thinking=thinking,
            ),
            "expert": PowerStationAgent(
                name="📚 规程专家",
                system_prompt="""你是电力安全规程专家。基于给定共享结果提炼条款依据和标准操作要点。
要求：
- 直接写专家意见
- 不写分析步骤，不写工具名和代码名
- 控制在60-100字""",
                api_key=api_key,
                base_url=base_url,
                model=model,
                rag_kb=rag_kb,
                thinking=thinking,
            ),
            "decision": PowerStationAgent(
                name="⚖️ 决策者",
                system_prompt="""你是最终决策者。综合共享结果和四个角色意见给出最终裁决。
规则：
- 仅按以下格式输出五行
决策：ALLOW 或 DENY
风险等级：HIGH 或 MEDIUM 或 LOW
置信度：0-100 的数字
违反规则：[规则列表，无则写无]
建议措施：[具体措施列表，无则写无]
- 不要输出任何额外解释""",
                api_key=api_key,
                base_url=base_url,
                model=model,
                rag_kb=rag_kb,
                thinking=thinking,
            ),
        }

    @staticmethod
    def _plain_for_chain(text: str) -> str:
        """链式传给下一智能体时去掉 Markdown 星号，减少噪声。"""
        if not text:
            return ""
        t = text.replace("**", "").replace("*", "")
        return t.strip()

    @staticmethod
    def _sanitize_agent_output(text: str) -> str:
        if not text:
            return ""
        cleaned = str(text)
        replacements = {
            "search_regulations": "规程检索",
            "check_five_preventions": "五防校验",
            "analyze_topology": "拓扑分析",
            "query_scada_status": "状态核对",
            "validate_operation_compliance": "合规校验",
            "_search_regulations_impl": "规程检索",
            "_analyze_topology_impl": "拓扑分析",
            "_query_scada_status_impl": "状态核对",
            "_validate_operation_compliance_impl": "合规校验",
        }
        for src, dst in replacements.items():
            cleaned = cleaned.replace(src, dst)

        cleaned = re.sub(r"\*\*第[一二三四五六七八九十]+步[:：]?\*\*", "", cleaned)
        cleaned = re.sub(r"第[一二三四五六七八九十]+步[:：]?", "", cleaned)
        cleaned = re.sub(r"使用(?:了)?[A-Za-z_][A-Za-z0-9_]*", "结合相关校验结果", cleaned)
        cleaned = re.sub(r"调用(?:了)?[A-Za-z_][A-Za-z0-9_]*", "结合相关校验结果", cleaned)
        cleaned = re.sub(r"好的，收到操作指令。?", "", cleaned)
        cleaned = re.sub(r"我将按照标准流程进行审核分析。?", "", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    @staticmethod
    def _parse_decision_output(decision_text: str) -> Dict:
        """解析决策者输出；兼容中英文冒号、空格及模型轻微格式偏差。"""
        raw = decision_text or ""
        t = raw.replace("：", ":")

        decision = "DENY"
        m = re.search(r"决策\s*:\s*(ALLOW|DENY)\b", t, re.IGNORECASE)
        if m:
            decision = m.group(1).upper()
        risk = "MEDIUM"
        m = re.search(r"风险等级\s*:\s*(HIGH|MEDIUM|LOW)\b", t, re.IGNORECASE)
        if m:
            risk = m.group(1).upper()
        else:
            if re.search(r"(HIGH|高\s*风\s*险|高风险)", t, re.IGNORECASE):
                risk = "HIGH"
            elif re.search(r"(LOW|低\s*风\s*险|低风险)", t, re.IGNORECASE):
                risk = "LOW"

        confidence = 80
        m = re.search(r"置信度\s*:\s*(\d{1,3})\b", t)
        if m:
            confidence = max(0, min(100, int(m.group(1))))

        violations = "无"
        m = re.search(r"违反规则\s*:\s*\[([^\]]*)\]", t)
        if m:
            violations = m.group(1).strip() or "无"
        else:
            m2 = re.search(r"违反规则\s*:\s*([^\n]+)", t)
            if m2:
                violations = m2.group(1).strip() or "无"

        measures = "无"
        m = re.search(r"建议措施\s*:\s*\[([^\]]*)\]", t)
        if m:
            measures = m.group(1).strip() or "无"
        else:
            m2 = re.search(r"建议措施\s*:\s*([^\n]+)", t)
            if m2:
                measures = m2.group(1).strip() or "无"

        required = (r"决策\s*:\s*(ALLOW|DENY)\b", r"风险等级\s*:\s*(HIGH|MEDIUM|LOW)\b",
                    r"置信度\s*:\s*\d{1,3}\b", r"违反规则\s*:", r"建议措施\s*:")
        if not all(re.search(pattern, t, re.IGNORECASE) for pattern in required):
            decision, risk, confidence = "DENY", "MEDIUM", 0
            violations, measures = "决策输出不完整，未完成审核", "请重试审核或转人工复核"
        if risk == "HIGH":
            decision = "DENY"
        return {
            "decision": decision,
            "risk_level": risk,
            "confidence": confidence,
            "violations": violations,
            "measures": measures,
        }

    @staticmethod
    def _format_decision_output(parsed: Dict) -> str:
        return (
            f"决策：{parsed['decision']}\n"
            f"风险等级：{parsed['risk_level']}\n"
            f"置信度：{parsed['confidence']}\n"
            f"违反规则：[{parsed['violations']}]\n"
            f"建议措施：[{parsed['measures']}]"
        )

    @staticmethod
    def _apply_rule_based_override(command: str, task_type: str, parsed: Dict, tool_summary: Dict) -> Dict:
        final_parsed = dict(parsed or {})
        final_parsed.setdefault("decision", "DENY")
        final_parsed.setdefault("risk_level", "MEDIUM")
        final_parsed.setdefault("confidence", 80)
        final_parsed.setdefault("violations", "无")
        final_parsed.setdefault("measures", "无")

        if tool_summary.get("five_preventions_violations"):
            final_parsed["decision"] = "DENY"
            final_parsed["risk_level"] = "HIGH"
            final_parsed["violations"] = "；".join(tool_summary["five_preventions_violations"])
            final_parsed["measures"] = "消除五防风险后重新编制并审核操作票。"
            return final_parsed

        if tool_summary.get("compliance_issues"):
            final_parsed["decision"] = "DENY"
            if final_parsed.get("risk_level") == "LOW":
                final_parsed["risk_level"] = "MEDIUM"
            final_parsed["violations"] = "；".join(tool_summary["compliance_issues"])
            final_parsed["measures"] = "按安规修正操作票表述和步骤后重新审核。"
            return final_parsed

        return final_parsed

    @staticmethod
    def _extract_scada_devices(command: str) -> List[str]:
        text = str(command or "")
        candidates = []
        pattern_groups = [
            r"\d+\s*线路",
            r"\d+\s*断路器",
            r"\d+\s*(?:线路侧|母线侧)?隔离开关",
            r"\d+\s*母线",
            r"\d+\s*主变",
        ]
        for pattern in pattern_groups:
            candidates.extend(re.findall(pattern, text))

        if "线路" in text and not any("线路" in item for item in candidates):
            candidates.append("线路")
        if "断路器" in text and not any("断路器" in item for item in candidates):
            candidates.append("断路器")
        if "隔离开关" in text and not any("隔离开关" in item for item in candidates):
            candidates.append("隔离开关")
        if "母线" in text and not any("母线" in item for item in candidates):
            candidates.append("母线")
        if "主变" in text and not any("主变" in item for item in candidates):
            candidates.append("主变")

        devices = []
        for item in candidates:
            item = re.sub(r"\s+", "", item)
            if item and item not in devices:
                devices.append(item)
        return devices[:3]

    @staticmethod
    def _shared_context_cache_key(command: str, context: Optional[Dict] = None) -> str:
        ctx = context or {}
        task_type = str(ctx.get("task_type") or "").strip()
        cached_context = str(ctx.get("context") or "").strip()
        key_src = json.dumps(
            {
                "task_type": task_type,
                "command": str(command or "").strip(),
                "context": cached_context[:500],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(key_src.encode("utf-8")).hexdigest()

    def _build_shared_tool_context(self, command: str, context: Optional[Dict] = None) -> str:
        ctx = context or {}
        task_type = str(ctx.get("task_type") or "")
        query = f"{task_type} {command}".strip()
        sections = []
        if task_type:
            sections.append(f"【任务类型】\n{task_type}")
        if ctx.get("context"):
            preview = str(ctx["context"]).replace("\n", " ").strip()[:260]
            sections.append(f"【规程检索】\n{preview}")
        else:
            sections.append(f"【规程检索】\n{self.agents['expert']._rag_retrieve(query)}")
        sections.append(f"【五防校验】\n{_format_five_preventions_result(command)}")
        sections.append(f"【拓扑分析】\n{_analyze_topology_impl(command)}")
        sections.append(f"【合规校验】\n{_format_operation_compliance_result(command)}")

        scada_sections = []
        for device in self._extract_scada_devices(command):
            scada_sections.append(_query_scada_status_impl(device))
        if scada_sections:
            sections.append("【SCADA 快照】\n" + "\n\n".join(scada_sections))
        shared_context = "\n\n".join(sections)[:1800]
        return shared_context

    def run_debate(self, command: str, context: Optional[Dict] = None, on_progress=None) -> Dict:
        """执行多智能体博弈（优化：并行 + 精简输出）"""
        if not isinstance(command, str) or not 4 <= len(command.strip()) <= 8000:
            raise ValueError("操作指令需为 4–8000 个字符")
        started = time.monotonic()
        progress = on_progress or (lambda message: None)
        results: Dict = {"agent_errors": {}}
        ctx = dict(context or {})
        audit_id = ctx.get("audit_id") or f"AUDIT-{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
        task_type = ctx.get("task_type", "")
        tool_summary = _build_rule_based_audit_summary(command, task_type)

        token = _set_active_scada_context(audit_id, command, task_type)

        try:
            progress("校验规则并生成本次审核的模拟 SCADA 快照")
            shared_tool_context = self._build_shared_tool_context(command, ctx)
            shared_ctx = dict(ctx)
            shared_ctx["shared_tool_context"] = shared_tool_context
            results["shared_tool_context"] = shared_tool_context

            # 1. 四个角色基于同一份共享工具结果并行分析
            with ThreadPoolExecutor(max_workers=4) as pool:
                auditor_future = pool.submit(self.agents["auditor"].run, command, shared_ctx)
                red_future = pool.submit(
                    self.agents["red"].run,
                    f"操作指令：{command}\n请从攻击者角度分析风险（100字内）。",
                    shared_ctx,
                )
                blue_future = pool.submit(
                    self.agents["blue"].run,
                    f"操作指令：{command}\n请从防御者角度指出违规风险（100字内）。",
                    shared_ctx,
                )
                expert_future = pool.submit(
                    self.agents["expert"].run,
                    f"操作指令：{command}\n请提供安规依据（100字内）。",
                    shared_ctx,
                )

                futures = {auditor_future: "auditor", red_future: "red", blue_future: "blue", expert_future: "expert"}
                for future in as_completed(futures):
                    role = futures[future]
                    try:
                        results[role] = future.result()
                        if not str(results[role]).strip():
                            raise ValueError("Empty response")
                    except Exception:
                        results[role] = "该角色未完成审核，请重试或人工复核。"
                        results["agent_errors"][role] = "服务暂不可用"
                        logger.warning("Audit %s: role %s failed", audit_id, role)
                    progress(f"{self.agents[role].name}已结束（{len(results) - 2}/4）")

            results["auditor"] = self._sanitize_agent_output(results["auditor"])
            results["red"] = self._sanitize_agent_output(results["red"])
            results["blue"] = self._sanitize_agent_output(results["blue"])
            results["expert"] = self._sanitize_agent_output(results["expert"])

            a = self._plain_for_chain(results["auditor"])
            r = self._plain_for_chain(results["red"])
            b = self._plain_for_chain(results["blue"])
            e = self._plain_for_chain(results["expert"])

            # 2. 决策者（综合所有意见）
            debate_summary = f"""操作指令：{command}
一审（审核员）：{a}
二审（红队）：{r}
三审（蓝队）：{b}
专家意见：{e}
统一规则校验：
- 五防校验：{"未发现明显违反" if tool_summary['five_preventions_ok'] else "；".join(tool_summary['five_preventions_violations'])}
- 合规校验：{"未发现明显违规" if tool_summary['compliance_ok'] else "；".join(tool_summary['compliance_issues'])}
- 标准顺序识别：{"；".join(tool_summary['matched_patterns']) if tool_summary['matched_patterns'] else "未命中明确标准顺序"}
注意：模拟 SCADA 仅作参考，不能单独作为 DENY 依据。
请给出最终决策。"""
            progress("汇总角色意见并进行最终规则复核")
            results["decision_source"] = "model" if self.final_decision else "rules"
            if results["agent_errors"] or not self.final_decision:
                results["decision"] = "审核未完成：角色调用失败" if results["agent_errors"] else "本地规则仅提供筛查，需人工复核"
            else:
                try:
                    results["decision"] = self.agents["decision"].run(debate_summary, shared_ctx)
                except Exception:
                    results["agent_errors"]["decision"] = "决策服务暂不可用"
                    results["decision"] = "决策服务暂不可用，请重试或人工复核"
            results["tool_summary"] = tool_summary
            results["decision_raw"] = results["decision"]
            parsed = self._parse_decision_output(results["decision"])
            results["requires_review"] = bool(results["agent_errors"]) or not self.final_decision or parsed["confidence"] == 0
            results["decision_parsed"] = self._apply_rule_based_override(command, task_type, parsed, tool_summary)
            if results["requires_review"]:
                results["decision_parsed"]["decision"] = "DENY"
                results["decision_parsed"]["confidence"] = 0
                results["decision_parsed"]["measures"] = "审核未完成或仅完成规则筛查；请人工复核，不可据此执行。"
            results["elapsed_seconds"] = round(time.monotonic() - started, 2)
            results["decision"] = self._format_decision_output(results["decision_parsed"])
            return results
        finally:
            _clear_active_scada_context(token)
