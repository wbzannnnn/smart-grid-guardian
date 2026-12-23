"""DeepSeek chat transport. Only the current request owns the message history."""
import json
import os
import time

import httpx

DEFAULT_MODEL = "deepseek-flash"
DEFAULT_URL = "https://api.deepseek.com"


def effective_model(name):
    return DEFAULT_MODEL if name in (None, "", "deepseek-chat") else name


def has_key(value):
    if os.getenv("SMART_GRID_OFFLINE") == "1":
        return False
    return bool(value and len(value.strip()) > 10 and value.strip().lower() not in {
        "replace-with-a-new-key", "your_api_key", "your-api-key", "your_deepseek_api_key"
    })


class ModelFailure(RuntimeError):
    """A display-safe transport error. Never forward provider responses to the UI."""


class DeepSeek:
    def __init__(self, api_key, base_url=DEFAULT_URL, model=DEFAULT_MODEL, thinking="disabled"):
        self.url = base_url.rstrip("/")
        self.model = effective_model(model)
        self._key = api_key
        self.thinking = thinking == "enabled"

    def complete(self, messages, tools=None, *, timeout=18, max_tokens=850):
        if self.url not in (DEFAULT_URL, DEFAULT_URL + "/v1"):
            raise ModelFailure("仅支持 DeepSeek 官方 HTTPS 地址，请检查配置。")
        if not has_key(self._key):
            raise ModelFailure("未配置模型密钥。")
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                "stream": False, "thinking": {"type": "enabled" if self.thinking else "disabled"}}
        if self.thinking:
            body["reasoning_effort"] = "high"
        else:
            body["temperature"] = 0.0
        if tools:
            body["tools"] = tools
        started = time.monotonic()
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                response = client.post(self.url + "/chat/completions", json=body,
                                       headers={"Authorization": "Bearer " + self._key.strip()})
            if response.status_code != 200:
                raise ModelFailure({
                    401: "密钥无效，请在系统配置中更换。",
                    402: "模型账户余额不足。",
                    403: "该密钥没有调用权限。",
                    429: "模型服务繁忙，请稍后重试。",
                }.get(response.status_code, f"模型服务返回 HTTP {response.status_code}。"))
            result = response.json()
            choice = result["choices"][0]
            msg = choice["message"]
            if choice.get("finish_reason") not in ("stop", "tool_calls") or not isinstance(msg, dict):
                raise ModelFailure("模型输出被截断或不完整。")
            usage = result.get("usage") or {}
            return msg, {"model": result.get("model", self.model),
                         "tokens": int(usage.get("total_tokens", 0)),
                         "ms": round(1000 * (time.monotonic() - started))}
        except httpx.TimeoutException:
            raise ModelFailure("模型请求超时。") from None
        except httpx.HTTPError:
            raise ModelFailure("无法连接模型服务，请检查网络。") from None
        except (ValueError, KeyError, IndexError, AttributeError, TypeError):
            raise ModelFailure("无法解析模型响应。") from None

    def check(self):
        msg, usage = self.complete([{"role": "user", "content": "Reply with OK."}], max_tokens=512)
        if not str(msg.get("content") or "").strip():
            raise ModelFailure("模型未返回有效内容。")
        return usage


def parse_object(text):
    if not isinstance(text, str) or len(text) > 12000:
        raise ValueError("无效的模型输出")
    text = text.strip()
    if text.startswith('```json') and text.endswith('```'):
        text = text[7:-3].strip()
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("需要 JSON 对象")
    return obj
