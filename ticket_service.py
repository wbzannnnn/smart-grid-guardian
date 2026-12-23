"""Validate generated tickets before they can become saved drafts."""
import json
import re


def parse_ticket_steps(response, *, original=None):
    if not isinstance(response, str):
        raise ValueError("模型未返回文本，请重新生成")
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", response.strip(), flags=re.IGNORECASE)
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        raise ValueError("模型未返回有效操作票 JSON，请重新生成") from None
    steps = payload.get('steps') if isinstance(payload, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
        raise ValueError("操作票必须包含 1–100 个有效步骤")
    normalized = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict) or not isinstance(step.get('operation'), str) or not step['operation'].strip():
            raise ValueError("操作票包含空白或无效步骤，请重新生成")
        if len(step['operation']) > 4000:
            raise ValueError("单步内容过长，请重新生成")
        check_point = step.get('check_point', '')
        if not isinstance(check_point, str) or len(check_point) > 500:
            raise ValueError("检查点必须为不超过 500 字的文本")
        normalized.append({'step_no': index, 'operation': step['operation'].strip(), 'check_point': check_point})
    if original is not None:
        lines = [line.strip() for line in original.splitlines() if line.strip()]
        if [step["operation"] for step in normalized] != lines:
            raise ValueError("模型改动了原始操作内容，本次未保存。请选用按输入分行保存。")
    return normalized
