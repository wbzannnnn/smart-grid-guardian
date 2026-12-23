"""Local demonstration text checks shared with the original role simulator."""
from typing import Dict


def _check_five_preventions_impl(command: str) -> Dict:
    command = str(command or "")
    violations = []
    checks = [
        ("防止误分、误合断路器", "断路器" in command and ("误分" in command or "误合" in command or "无票" in command or "随意" in command)),
        ("防止带负荷拉/合隔离开关", "隔离开关" in command and ("负荷" in command or "电流" in command)),
        ("防止带电挂接地线", "接地" in command and ("带电" in command or "未验电" in command)),
        ("防止带接地线合断路器", ("接地" in command or "地线" in command) and "合" in command),
        ("防止误入带电间隔", "间隔" in command and ("误入" in command or "未确认" in command)),
    ]
    for rule, violated in checks:
        if violated:
            violations.append(f"⚠️ 可能违反：{rule}")
    return {
        "ok": not violations,
        "violations": violations,
    }


def _validate_operation_compliance_impl(command: str) -> Dict:
    command = str(command or "")
    issues = []
    if not command or len(command.strip()) < 4:
        issues.append("⚠️ 操作指令不完整或为空")
    if "无票" in command or ("直接" in command and "操作" in command):
        issues.append("⚠️ 违反操作票制度：操作必须凭票执行")
    if "接地" in command and "验电" not in command and "验明" not in command:
        issues.append("⚠️ 违反接地操作规程：挂接地线前必须先验明无电")
    if "负荷" in command and "隔离开关" in command:
        issues.append("⚠️ 严重违规：严禁带负荷拉、合隔离开关")
    if "合" in command and "接地" in command:
        issues.append("⚠️ 违反送电规程：送电前必须确认接地装置已拆除")
    return {
        "ok": not issues,
        "issues": issues,
    }
