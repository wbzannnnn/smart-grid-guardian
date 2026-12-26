"""Read-only inspection of a single task. Model tools have no access to arbitrary ticket IDs."""
import json
from knowledge_base import matching_keywords, normalize, section_match
import re
from dataclasses import dataclass, field

from document_checks import SCORING, document_signals
from screening import _check_five_preventions_impl, _validate_operation_compliance_impl

DEVICE = re.compile(r"线路|隔离开关|断路器|主变|变压器|电容器|母线|开关柜|刀闸|接地线|间隔|开关")
STATE = r"(运行|检修|冷备用|热备用|备用|冷备|热备|分位|合位|停电|送电|停运|接地|隔离)"
START = re.compile(r"(?:由|从|当前状态|初始状态|现状|原状态|操作前状态|当前|目前|原为|现为|现处于|处于)(?:[：:\s]|为|是|在)*" + STATE)
GOAL = re.compile(r"(?:转为?|目标(?:状态)?|操作后状态|改为|至|计划|需要|任务)(?:[：:\s]|为|是|在)*" + STATE
                  + r"|并网(运行)|断开|拉开|合上|投入|退出|线路(?:停电|送电)|挂接地线")
SUPERVISOR = re.compile(
    r"监护(?:人员|人|记录)?[：: \t]*(?:为|是)?[：: \t]*([\u4e00-\u9fffA-Za-z0-9_]{0,24})")
UNKNOWN = re.compile(r"^(?:未|无|待|空|缺|暂无|暂未|暂缺|不明|不详|未知|没有|请|尚未|需|不确定|不清楚|"
                     r"信息|资料|姓名|签名|签字|_+|是谁|和操作|与操作|均未|尚无|尚缺|如何|是否|由谁|待定|N/?A|TBD|NULL)", re.I)
DATE_OR_TIME = re.compile(
    r"(?<!\d)(?:\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}日?|\d{1,2}\s*[:：]\s*\d{2}(?:\s*[:：]\s*\d{2})?"
    r"|\d{4}年|\d{1,2}月|\d{1,2}[日时分秒点])(?![a-zA-Z])")
LABELS = {
    "inspect": "检查票面资料", "check_rules": "核对规则", "search": "检索规程",
    "read": "读取知识库片段", "compare": "比对票据字段", "model": "模型查证",
    "fallback": "本地接管", "verify": "核验引用", "finish": "生成预审记录",
}
TOPICS = ("操作票", "验电", "接地", "分类", "隔离开关", "断路器", "母线", "线路", "变压器",
          "主变", "监护", "核对", "电容器", "倒闸", "工作票", "间隔", "负荷", "开关")


def tool(name, description, **fields):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": {
                k: {"type": "string", "description": v} for k, v in fields.items()
            }, "required": list(fields), "additionalProperties": False}}}


TOOLS = [
    tool("search", "按当前材料中的主题检索本地规程，零命中时可换词，最多三次。", query="简短关键词"),
    tool("read", "按检索返回的文档编号查看知识库片段，引用前必须读取。", doc_id="检索命中的编号"),
    tool("compare", "对照用户选中的操作票字段，核查缺项及不一致。"),
]


def has_supervisor(text):
    # A later clarification replaces the previous placeholder, including a withdrawal.
    matches = list(SUPERVISOR.finditer(text))
    if not matches:
        return False
    last = matches[-1]
    if re.search(r"(?:没有|未提供|未指定|无|缺少|缺失|未填写|请补充|请填写|请核对|请指定|是否有|待定)\s*$",
                 text[max(0, last.start()-6):last.start()]):
        return False
    value = last[1]
    return len(value) >= 2 and not UNKNOWN.match(value)


def equipment_ids(text):
    clean = DATE_OR_TIME.sub(" ", text)
    clean = re.sub(r"(?i)票号\s*[:：]?\s*[A-Z0-9-]+|\bOP-[A-Z0-9-]+", " ", clean)
    clean = re.sub(r"\d+(?:\.\d+)?\s*(?:kV|V|千伏|安培|℃|号?站)", " ", clean, flags=re.I)
    clean = re.sub(r"(?m)^\s*\d+[.、)）]\s*", "", clean)
    codes = re.findall(r"(?i)(?<![a-z0-9])(?:[A-Z]{1,6}-?\d{1,8}[a-z]?|\d{2,8}[a-z]?|\d[gGtT](?=并网|机组|发电机|主变)|#\d+|\d+(?=号(?:主变|线路|开关)))(?![a-z0-9])", clean)
    return list(dict.fromkeys(codes))


def inspect_material(text, ticket):
    missing = []
    ids = equipment_ids(text)
    if not DEVICE.search(text) and not ticket.get("equipment_name"):
        missing.append("请补充票面设备名称或类型。")
    if not ids and not ticket.get("equipment_no"):
        missing.append("请补充设备编号，电压等级不能代替编号。")
    before = START.search(text)
    after = GOAL.search(text)
    initial = before[1] if before else ticket.get("current_status") or ""
    target = (after[1] or after[2] or after[0]) if after else ticket.get("target_status") or ""
    if not target:
        missing.append("请补充任务目标或目标状态。")
    if not initial:
        missing.append("请补充票面记载的初始状态。")
    if not has_supervisor(text) and not ticket.get("supervisor"):
        missing.append("请补充监护人或监护记录。")
    return {"设备编号候选": ids[:15], "初始状态": initial, "目标状态或动作": target, "缺项": missing}


def compare_ticket(ticket):
    issues = []
    for key, label in (("station_name", "站点"), ("equipment_name", "设备名称"), ("equipment_no", "设备编号"),
                       ("operator", "操作人"), ("supervisor", "监护人")):
        if not str(ticket.get(key) or "").strip() or UNKNOWN.match(str(ticket[key]).strip()):
            issues.append(f"原票缺少{label}")
    if str(ticket.get("operator") or "").strip() and ticket["operator"].strip() == str(ticket.get("supervisor") or "").strip():
        issues.append("原票操作人与监护人相同")
    if ticket.get("target_status") and ticket["target_status"] == ticket.get("current_status"):
        issues.append("原票初始状态与目标状态相同")
    ids = equipment_ids(ticket.get("command") or "")
    if ids and ticket.get("equipment_no") and ticket["equipment_no"].strip().casefold() not in {
            candidate.casefold() for candidate in ids}:
        issues.append("原票设备编号与指令中的编号不一致")
    if ticket.get("status") == "已作废":
        issues.append("票据已作废")
    try:
        steps = json.loads(ticket.get("steps") or "[]")
        if not isinstance(steps, list) or not steps or any(
                not isinstance(row, dict) or not str(row.get("operation") or "").strip() for row in steps):
            issues.append("原票步骤缺失或无法读取")
        elif any("step_no" in row for row in steps) and any(
                str(row.get("step_no", "")).strip() != str(index) for index, row in enumerate(steps, 1)):
            issues.append("原票步骤序号不连续或重复")
    except (TypeError, ValueError):
        issues.append("原票步骤格式有误")
    return issues


def check_rules(text):
    findings = []
    for line in re.split(r"[。\n；;]+", text):
        # Limit keyword interactions to the same sentence. Keep uncertain phrases for review.
        if not line.strip() or SCORING.search(line):
            continue
        # Do not flag a separately stated prohibition as an instruction.
        # Retain the rest of the sentence if it contains another clause.
        line = re.sub(r"(?:严禁|禁止|不得|切勿|不允许|不可|杜绝|不准|未发现|不存在|未查出|没有发现)"
                      r"(?:[^，,但却；;。]*)", "", line)
        line = re.sub(r"无票(?=面|号|据编号)", "未载明票", line)
        line = re.sub(r"(?:确认|核实|已确认)?(?:无负荷|不带负荷|负荷电流为零|负荷电流为0)", "已核对", line)
        line = line.replace("合规", "规范").replace("复合", "复项").replace("符合", "满足")
        five = _check_five_preventions_impl(line)["violations"]
        compliance = _validate_operation_compliance_impl(line)["issues"] if len(line.strip()) >= 4 else []
        findings.extend(five + compliance)
    return list(dict.fromkeys(s.replace("⚠️ ", "") for s in findings))


def ticket_material(ticket):
    """Include actual steps in the local review without copying contact fields into prompts."""
    try:
        steps = json.loads(ticket.get("steps") or "[]")
    except (TypeError, ValueError):
        steps = []
    if not isinstance(steps, list):
        steps = []
    lines = [str(s.get("operation") or "") if isinstance(s, dict) else str(s) for s in steps]
    command = str(ticket.get("command") or "").strip()
    if [line.strip() for line in command.splitlines() if line.strip()] == lines:
        return command
    return "\n".join([command] + lines).strip()


@dataclass
class Evidence:
    kb: object
    text: str
    ticket: dict
    on_progress: object
    mode: str = "audit"
    task_type: str = ""
    trace: list = field(default_factory=list)
    hits: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    queries: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    signals: list = field(default_factory=list)
    fields: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)
    contradictions: list = field(default_factory=list)
    error: bool = False
    compared: bool = False

    def log(self, action, detail, *, origin="本地", **metadata):
        entry = dict(action=action, label=LABELS[action], detail=detail, origin=origin, **metadata)
        self.trace.append(entry)
        self.on_progress(f"{entry['label']} · {detail}")

    def preflight(self):
        if self.mode == "qa":
            return
        fields = self.fields = inspect_material(self.text, self.ticket)
        self.missing = fields["缺项"]
        self.log("inspect", f"发现 {len(self.missing)} 项待补充", result=fields)
        self.signals = document_signals(self.text)
        self.issues = [item["label"] for item in self.signals] + check_rules(self.text)
        self.log("check_rules", f"命中 {len(self.issues)} 项规则提示", result=self.issues)

    def audit_keywords(self):
        # The input may say only "票面". Include the preflight's missing fields
        # when searching for documentation, without broadening ordinary Q&A.
        if self.mode != "audit" or not (self.ticket or self.signals or DEVICE.search(self.text)
                                       or re.search("操作票|票面|监护人|工作票|倒闸", self.text)):
            return []
        terms = ["操作票", "填写"]
        by_issue = {"signature": "签名", "identifier": "设备编号", "steps": "步骤", "sequence": "步骤"}
        terms.extend(dict.fromkeys(by_issue[x["code"]] for x in self.signals if x["code"] in by_issue))
        for label in ("监护人", "设备名称", "设备编号", "初始状态", "目标状态"):
            if any(label in question for question in self.missing):
                terms.append(label)
        for topic in ("主变", "线路", "母线", "电容器", "开关", "接地刀闸"):
            if topic in self.task_type and topic in self.text:
                terms.append(topic)
        return terms

    def execute(self, name, args, origin):
        if not isinstance(args, dict):
            raise ValueError("工具参数格式错误")
        if name == "compare" and not args and self.ticket and not self.compared:
            self.compared = True
            self.contradictions = compare_ticket(self.ticket)
            self.log(name, f"发现 {len(self.contradictions)} 处票面问题", origin=origin, result=self.contradictions)
            return {"票面问题": self.contradictions}
        if name == "search" and set(args) == {"query"} and len(self.queries) < 3:
            q = args["query"]
            if not isinstance(q, str) or not 2 <= len(q.strip()) <= 100 or q.strip() in self.queries:
                raise ValueError("查询为空、重复或过长")
            q = q.strip()
            self.queries.append(q)
            extra = []
            if origin == "本地" or DEVICE.search(q) or re.search("操作票|监护|票面|填写|初始状态|设备编号|工作票", q):
                extra = [term for term in self.audit_keywords() if term not in q]
            lookup = " ".join([q] + extra)
            try:
                rows = self.kb.search(lookup, top_k=12, use_llm_embed=False)
            except Exception:
                self.error = True
                self.log(name, "知识库读取失败", origin=origin)
                return {"error": "知识库读取失败"}
            found = []
            for row in rows:
                if not self.relevant(row):
                    continue
                self.hits.setdefault(row["id"], row)
                found.append({"id": row["id"], "标题": row["title"]})
                if len(found) == 4:
                    break
            detail = f"「{q}」" + (" + " + "、".join(extra) if extra else "")
            self.log(name, f"{detail} 命中 {len(found)} 条", origin=origin, result=found, query=q, keywords=extra)
            return {"匹配": found}
        if name == "read" and set(args) == {"doc_id"} and len(self.sources) < 4:
            doc_id = args["doc_id"]
            if not isinstance(doc_id, str) or doc_id not in self.hits or doc_id in self.sources:
                raise ValueError("只能读取本轮命中且尚未读取的条目")
            row = self.hits[doc_id]
            text = row["content"]
            terms = (self.queries[::-1] + ([row["title"]] if row["title"] in self.text else [])
                     + [word for word in TOPICS if word in self.text])
            hit = 0
            if len(text) > 140:
                lowered = text.lower()
                for term in terms:
                    position = lowered.find(term.lower())
                    if position >= 0:
                        hit = position
                        break
            start = max(0, min(hit - 200, len(text) - 700))
            excerpt = text[start:start + 700]
            self.sources[doc_id] = dict(id=doc_id, title=row["title"], content=excerpt,
                                        category=row["category"], source=row.get("source", "builtin"),
                                        offset=start, match_offset=hit - start,
                                        score=round(float(row["score"]), 4))
            if row.get("reference"):
                self.sources[doc_id]["reference"] = row["reference"]
            if row.get("origin"):
                self.sources[doc_id]["origin"] = row["origin"]
            self.log(name, f"{doc_id} · {row['title']}", origin=origin)
            reply = {"id": doc_id, "原文": excerpt}
            if row.get("reference"):
                ref = row["reference"]
                reply["类型"] = "资料核对卡，非规程原文"
                reply["查阅位置"] = ref["version"] + " " + ref["locator"]
            return reply
        raise ValueError("工具不可用、重复调用或已达限额")

    def relevant(self, row):
        # Reject single-character coincidences and results unrelated to the original input.
        text = " ".join([self.text.lower()] + self.audit_keywords())
        content = (row["title"] + row["content"]).lower()
        if row.get("source") == "reference":
            if normalize(row["id"]) in normalize(text) or section_match(row, normalize(text)) or matching_keywords(row, text):
                return True
            if self.mode == "qa":
                # A shared question stem (e.g. "为什么") in the body isn't topic evidence.
                title = normalize(row["title"])
                useful = [word for word in TOPICS if word not in ("开关", "分类", "核对")]
                if any(word in text and word in title for word in useful):
                    return True
                return any(text[i:i+3] in title and text[i:i+3] not in ("为什么", "是什么", "有哪些", "指什么", "什么是")
                           for i in range(len(text)-2) if text[i:i+3].isalnum())
        if row.get("source") == "user":
            title = row["title"].strip().lower()
            if len(title) >= 2 and title in text:
                return True
        # Generic words alone ("开关"/"分类"/"核对") are weak evidence for a Q&A query.
        if self.mode == "qa" and row.get("source") == "builtin":
            topics = [word for word in TOPICS if word not in ("开关", "分类", "核对")]
            topics += ["变电站", "开关柜", "电气", "刀闸", "电压", "设备编号", "设备名称", "停电", "送电", "五防"]
        else:
            topics = TOPICS
        if any(word in text and word in content for word in topics):
            return True
        if any(text[i:i+3] in content for i in range(len(text)-2) if text[i:i+3].isalnum()):
            return True
        if self.mode == "qa" and row.get("source") == "builtin":
            return False
        return any(
            term in content for term in re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", text) if len(term) <= 30)

    def local_evidence(self):
        if self.ticket and not self.compared:
            self.execute("compare", {}, "本地")
        if not self.hits and not self.error:
            topics = [t for t in TOPICS if t in self.text]
            for q in [self.text[:100].strip(), " ".join(topics[:4])]:
                if len(q) >= 2 and q not in self.queries and len(self.queries) < 3:
                    self.execute("search", {"query": q}, "本地")
                if self.hits or self.error:
                    break
        if not self.sources:
            selected = list(self.hits)[:2]
            if self.mode == "qa" and selected and re.match(r"^[A-Z]{2}\d{2}(?:\s|$)", self.text.strip(), re.I):
                selected = selected[:1]
            for doc_id in selected:
                self.execute("read", {"doc_id": doc_id}, "本地")
