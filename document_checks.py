"""Document signals found explicitly in the input, separate from missing information.

These rules describe the wording in a document. They do not infer current field
conditions or infer that an omitted signature in an excerpt was absent on the ticket.
"""
import re

SIGNALS = {
    "signature": "材料明确提到签名缺失或代签",
    "missing_ticket": "材料明确提到操作票缺失、未填写或未办理",
    "alteration": "材料提到票面存在涂改或擅自修改",
    "identifier": "设备标识、编号或名称存在不一致",
    "steps": "操作项目存在遗漏、合并或描述不清",
    "fields": "材料明确提到票面字段填写不完整",
    "review": "票据检查或评价记录存在缺失或滞后",
    "process": "材料提到票据流程未执行、执行不规范或需核实",
    "sequence": "票面步骤序号不连续或重复",
    "same_person": "票面操作人与监护人填写相同，需核实身份",
}

# Keep expressions clause-local and bounded. Only positive evidence is emitted.
_PATTERNS = {
    "signature": r"(?:监护人?|操作人|受令人|发令人|值班负责人|审核人|签发人|票面|操作票)"
                 r".{0,18}?(?:(?:未|没有|漏|缺少|无|未按要求|尚未)(?:本人)?签(?:字|名)|代签|签(?:字|名)(?:栏)?[：: \t]*(?:缺失|为空|空白|不全|不完整|漏签|_{2,}(?!\w)))"
                 r"|(?:缺少|缺失|未见)(?:监护人|操作人|受令人|发令人|审核人)(?:的)?签(?:字|名)",
    "missing_ticket": r"(?:未|没有|未按规定|未按要求|未按规定进行)(?:填用|填写|开具|办理|填报|开立|开出|使用)"
                      r"(?:相关|电气|倒闸|电气倒闸|停送电|停电|送电)?操作票"
                      r"|(?:无|没有|缺少|未开|未申请|未申领|未取得|未持有)(?:有效的?|对应的?|电气|倒闸|工作票[、和及]?)?操作票"
                      r"(?!制度|模板|系统|问题|方面|违规|错误|异常|缺陷|需求|记录要求)"
                      r"|(?:操作票)(?:未办(?:理)?|未填(?:写|用)?)(?=$|[，,、\s])",
    "alteration": r"(?:操作票|票面).{0,16}?(?:存在|有|出现|发现|被|多处|擅自|违规)(?:过|明显)?(?:涂改|篡改|改写|修改)"
                  r"|(?:违规|擅自|随意)(?:修改|涂改|更改)(?:了)?(?:倒闸)?操作票",
    "identifier": r"(?:双重名称|双编号|设备名称|设备编号|柜号|开关编号|设备号|设备标识|设备双编|开关名称|设备编码)"
                  r".{0,22}?(?:不一致|不符|错误|有误|错填|不对应|不匹配|填写错误)"
                  r"|(?:未|没有)(?:按照?|执行|使用|填写)(?:设备)?双重名称",
    "steps": r"(?:操作票|操作步骤|操作项目|操作内容|操作顺序|操作项|票面).{0,14}?"
             r"(?:漏项|并项|跳项|漏填|倒项|遗漏|顺序错误|表述不具体|描述不清|未列(?:明|出)|"
             r"(?:缺少|漏掉|漏写|漏列|未填写).{0,24}?(?:步骤|操作|项目|确认项))"
             r"|(?:遗漏|漏掉|缺少)(?:主要|关键|部分)?操作(?:步骤|内容|项目)",
    "fields": r"(?:设备编号|票号|操作票编号|作业地点|设备位置|危险点分析|安全措施|预控措施|操作地点|起止时间|停电位置|操作时间|设备状态|操作任务)"
              r".{0,18}?(?:未填(?:写)?|填写不全|记录不完整|不明确|未明确|缺失|为空|未记录|未注明|未填写完整)"
              r"|(?:未明确|未注明|未记录|未标注|缺少|未填写|无)(?:票号|操作票编号|设备编号|作业地点|设备位置|危险点分析|安全措施|预控措施|操作地点|"
              r"起止时间|停电位置|操作时间|设备状态|操作任务|结束时间|开始时间)",
    "review": r"(?:两票|操作票|工作票).{0,10}?(?:未及时|未按时|没有|未进行|未按规定|未开展|未组织)(?:检查|评价|统计|评审|审核)",
    "process": r"(?:未|没有)(?:严格)?(?:按照?|执行|落实|履行)(?:要求|规定)?(?:电气|倒闸)?操作票(?:要求|制度|流程|步骤|操作|规定|顺序|作业)"
               r"|操作票(?:为|属|系|判为|属于)?不合格(?:票)?"
               r"|(?:两票(?:[”’、和与及\s]*[“‘]?三制)?|操作票|工作票|票据制度)[”’\x22]?"
               r"(?:管理|制度|执行情况|落实情况|的执行|的落实|均|工作|要求)?[：:、，, ]*"
               r"(?:(?:未|未能|没有)(?:严格|有效|按规定)?(?:执行|落实|贯彻)"
               r"|(?:管理|执行|落实|贯彻|填写)(?:不规范|不严格|不严|不到位|不力|不认真|不完整)"
               r"|(?:不严|不规范|不到位|不严格|不认真)[、，,](?:执行|落实)不规范)",
}
RULES = {key: re.compile(pattern) for key, pattern in _PATTERNS.items()}
NEGATIVE = re.compile(
    r"未发现|未出现|没有发现|不存在|未见异常|无此|未发生|未有|未查出|没有出现|未见(?:有|代签|签名缺失)"
    r"|(?:严禁|不得|禁止|不准|不允许|切勿|防止|避免|杜绝|须防范|请检查|核实是否|是否|若|如果|一旦|假如|如有|如遇)"
    r"|无操作票问题|未发生过|不属于|并非|整改后已|已消除|未有涂改|没有涂改|无(?:明显)?涂改|无代签|未代签|未被涂改|无漏项|没有漏项|未漏项|无遗漏|无并项|无跳项|不得有|并无|没有不一致|无不一致|无签字缺失|未擅自|禁止性要求|未填写错误")
TABLE = re.compile(
    r"(?:两票(?:[”’\x22]?[（(]操作票、工作票[）)])?|[（(]?操作票、工作票[）)]?|操作票|票据制度)"
    r"[ |｜：:\t]*(?:是否执行|执行情况|执行结论)[ |｜：:\t]*(否|是|未执行|未落实|不合格|不规范)"
    r"(?:[ |｜：:，,\t]*(?:(?:有制度|存在制度)[，,]?)?(未执行(?:或不规范)?|执行不规范|落实不到位|未落实|执行不到位))?")
SCORING = re.compile(r"每(?:发现|发生|查出|有)|(?:的|则)[，, ]*扣\s*\d+(?:\.\d+)?\s*分|扣分(?:标准|原则)|评分标准|判分依据")
ROLE = re.compile(r"(?:^|[，,；;。\n、 \t])(?P<role>操作人|监护人)[：: \t]*(?:为|是)?[：: \t]*"
                  r"(?P<name>[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_]{1,14})(?=$|[，,；;。\n、 \t])")
UNFILLED_NAME = re.compile(r"^(?:待|无|缺|未|空|不明|未知|暂|签|无需|不详|已|请|不适用|[Nn][Aa]$)")

NUMBERED_LINE = re.compile(r"(?m)^[ \t]*(?:第)?(?P<number>\d{1,3})(?:[.．](?!\d)|[、)）]|[项步][：:])(?=\s*\S)")


def document_signals(text):
    """Return one verbatim support span per signal with [start,end) offsets."""
    hits = {}
    for part in re.finditer(r"[^。\n；;！？!?]+", text):
        sentence = part.group()
        if part.end() < len(text) and text[part.end()] in "？?":
            continue
        # A stated penalty in a scoring rubric is not an incident.
        if SCORING.search(sentence):
            continue
        table = TABLE.search(sentence)
        if table and (table[1] != "是" or table[2]) and not re.search("示例|样例|模板|假如|如果", sentence):
            start = part.start() + table.start()
            hits.setdefault("process", {"code": "process", "label": SIGNALS["process"],
                                        "quote": table[0], "start": start, "end": start+len(table[0])})
        # Contrastive clauses can describe a real issue after quoting a prohibition.
        for clause in re.finditer(r"[^但却，,]+", sentence):
            wording = clause.group()
            if NEGATIVE.search(wording):
                continue
            for code, pattern in RULES.items():
                if code in hits:
                    continue
                match = pattern.search(wording)
                if match:
                    start = part.start() + clause.start() + match.start()
                    hits[code] = {"code": code, "label": SIGNALS[code], "quote": match[0],
                                  "start": start, "end": start + len(match[0])}
    # Compare explicitly labelled names only, ignoring placeholders and partial forms.
    names = {item["role"]: item for item in ROLE.finditer(text)}
    if (len(names) == 2 and names["操作人"]["name"] == names["监护人"]["name"]
            and not UNFILLED_NAME.match(names["操作人"]["name"])):
        item = names["监护人"]
        start = item.start("role")
        hits["same_person"] = {"code": "same_person", "label": SIGNALS["same_person"],
                               "quote": text[start:item.end()], "start": start, "end": item.end()}
    numbered = list(NUMBERED_LINE.finditer(text))
    for before, after in zip(numbered, numbered[1:]):
        if int(after["number"]) == int(before["number"]) + 1:
            continue
        # Record the current marker and previous index, omitting intervening text.
        hits["sequence"] = {"code": "sequence", "label": SIGNALS["sequence"],
                            "quote": text[after.start("number"):after.end()],
                            "start": after.start("number"), "end": after.end(),
                            "previous": int(before["number"]), "current": int(after["number"])}
        break
    return list(hits.values())
