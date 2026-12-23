"""AI wire protocols shared by the group worker and configuration portal."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape
from urllib.parse import quote, urlsplit


class AIModelError(ValueError):
    pass


class AIReplySkipped(AIModelError):
    """Normal backpressure that must remain silent for ambient chat."""

    def __init__(self, message: str, *, silent: bool = False):
        super().__init__(message)
        self.silent = silent


_THOUGHT_TAG = re.compile(
    r"\\?<(?:\s*/?\s*(?:think|thinking|analysis|reasoning|reflection|thought)\s*|"
    r"\|(?:analysis|final)\|)\\?>",
    re.I,
)
_ENCODED_THOUGHT_TAG = re.compile(
    r"&(?:lt|#0*60|#x0*3c);\s*/?\s*(?:think|thinking|analysis|reasoning|reflection|thought)\s*&(?:gt|#0*62|#x0*3e);",
    re.I,
)


def _analysis_preamble(text: str) -> bool:
    start = text.lstrip(" \t\r\n`*#")[:600]
    if re.match(r"(?:思考过程|分析过程|Reasoning|Analysis)\s*[:：]", start, re.I):
        return True
    chinese = re.match(
        r"(?:好的[，,。\s]*)?用户(?:问|询问|提问|想知道|说|希望|要求)", start
    )
    english = re.match(
        r"(?:okay[,!.\s]*)?(?:the\s+)?user\s+(?:asks|asked|wants|is asking|said)",
        start,
        re.I,
    )
    markers = (
        ("需要", "注意", "避免", "语气", "上下文", "之前", "应该", "回复")
        if chinese
        else ("need", "should", "respond", "previous", "avoid", "tone", "context")
    )
    return bool(
        (chinese or english) and sum(word in start.casefold() for word in markers) >= 2
    )


def clean_model_reply(text: str) -> str:
    """Return public answer text; never expose an unfinished reasoning block."""
    text = _ENCODED_THOUGHT_TAG.sub(lambda item: unescape(item.group()), text)
    parts, depth, offset = [], 0, 0
    for match in _THOUGHT_TAG.finditer(text):
        if depth == 0:
            parts.append(text[offset : match.start()])
        token = match.group().replace("\\", "").lower()
        if "|final|" in token:
            parts.clear()
            depth = 0
        elif "|analysis|" in token:
            depth += 1
        elif re.match(r"<\s*/", token):
            if depth:
                depth -= 1
            else:
                # A model continuing a prefill can omit the opening marker.
                parts.clear()
        else:
            depth += 1
        offset = match.end()
    if depth == 0:
        parts.append(text[offset:])
    answer = "".join(parts).strip()
    if _analysis_preamble(answer):
        final = list(
            re.finditer(
                r"(?im)^\s*(?:\*\*)?(?:最终回答|最终回复|最终答案|正式回复|Final answer)\s*[:：](?:\*\*)?\s*",
                answer,
            )
        )
        answer = answer[final[-1].end() :].strip() if final else ""
        if _analysis_preamble(answer):
            answer = ""
    return answer


API_TYPES = (
    ("ollama", "Ollama"),
    ("openai", "OpenAI 兼容 / Chat Completions"),
    ("responses", "OpenAI / Responses"),
    ("anthropic", "Claude / Messages"),
    ("gemini", "Gemini / Generate Content"),
)

DEFAULT_URLS = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "https://api.openai.com/v1",
    "responses": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}

# No model is selected automatically: availability and permissions belong to
# the caller's account. A preset only fills the protocol and editable URL.
API_PRESETS = (
    ("Ollama", "ollama", DEFAULT_URLS["ollama"]),
    ("OpenAI", "openai", DEFAULT_URLS["openai"]),
    ("OpenAI Responses", "responses", DEFAULT_URLS["responses"]),
    ("DeepSeek", "openai", "https://api.deepseek.com/v1"),
    (
        "通义千问 / 百炼（北京）",
        "openai",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    ),
    ("豆包 / 火山方舟", "openai", "https://ark.cn-beijing.volces.com/api/v3"),
    ("Kimi / Moonshot", "openai", "https://api.moonshot.cn/v1"),
    ("智谱 GLM", "openai", "https://open.bigmodel.cn/api/paas/v4"),
    ("硅基流动", "openai", "https://api.siliconflow.cn/v1"),
    ("Claude", "anthropic", DEFAULT_URLS["anthropic"]),
    ("Gemini", "gemini", DEFAULT_URLS["gemini"]),
)


def normalize_api_url(value: object, api_type: str = "ollama") -> str:
    if api_type not in DEFAULT_URLS:
        raise AIModelError("接口类型无效，请重新选择。")
    raw = str(value or DEFAULT_URLS[api_type]).strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
        parsed.port
    except ValueError as exc:
        raise AIModelError("模型接口地址或端口无效。") from exc
    if (
        len(raw) > 500
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(char.isspace() or ord(char) < 32 for char in raw)
    ):
        raise AIModelError("接口地址应为不含密码和参数的 HTTP 或 HTTPS 地址。")
    suffix = {
        "ollama": "/api/chat",
        "openai": "/chat/completions",
        "responses": "/responses",
        "anthropic": "/messages",
    }.get(api_type)
    if suffix and raw.endswith(suffix):
        raw = raw[: -len(suffix)]
    if api_type == "ollama":
        # Ollama's OpenAI-compatible /v1 URL is often copied from a framework
        # provider. Native chat uses /api/chat at the same service root.
        raw = raw.removesuffix("/v1/chat/completions").removesuffix("/v1")
        raw = raw.removesuffix("/api")
    elif not urlsplit(raw).path:
        raw += "/v1beta" if api_type == "gemini" else "/v1"
    return raw


def api_identity(settings: dict) -> tuple[str, str]:
    api_type = str(settings.get("api_type", "ollama") or "ollama").strip()
    return api_type, normalize_api_url(settings.get("base_url"), api_type)


def validate_model_name(value: object, api_type: str) -> str:
    model = str(value or "").strip()
    if not model or len(model) > 120 or re.search(r"[\x00-\x1f\x7f]", model):
        raise AIModelError("请先在本群 AI 回复设置中填写有效的模型名。")
    if api_type == "ollama" and model.startswith("ollama/"):
        raise AIModelError(
            "模型名请填写 ollama list 中的 NAME，不要填写 AstrBot 提供商 ID；例如 qwen3-vl:2b。"
        )
    return model


def validate_api_key(value: object) -> str:
    key = str(value or "").strip()
    if len(key) > 2048 or any(ord(char) < 33 or ord(char) > 126 for char in key):
        raise AIModelError("API Key 格式无效，请填写密钥原文。")
    return key


def _text_parts(
    value: object, text_types: tuple[str, ...] = ("text", "output_text")
) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ""
    return "".join(
        item["text"]
        for item in value
        if isinstance(item, dict)
        and item.get("type") in text_types
        and isinstance(item.get("text"), str)
    )


@dataclass(frozen=True)
class ModelAPI:
    api_type: str
    base_url: str
    model: str
    api_key: str = ""
    max_tokens: int = 1024
    keep_alive_minutes: int = 30
    fast_reply: bool = True
    avoid_repetition: bool = True

    @property
    def label(self) -> str:
        return dict(API_TYPES)[self.api_type].split(" / ")[0]

    def request(self, messages: list[dict]) -> tuple[str, dict, dict]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        chat = [item for item in messages if item["role"] != "system"]
        system = "\n".join(
            item["content"] for item in messages if item["role"] == "system"
        )
        body = {"model": self.model, "messages": messages, "stream": False}
        if self.api_type == "ollama":
            if (
                self.fast_reply
                and self.model.rsplit("/", 1)[-1].partition(":")[0] == "qwen3-vl"
                and "instruct" not in self.model
            ):
                # Older Qwen3-VL renderers ignore think=False. An assistant
                # prefill closes the thinking block without changing history.
                body["messages"] = messages + [
                    {"role": "assistant", "content": "<think>\n\n</think>\n\n"}
                ]
            body.update(
                think=False,
                options={"num_predict": self.max_tokens},
                keep_alive=f"{self.keep_alive_minutes}m",
            )
            if self.avoid_repetition:
                body["options"].update(
                    temperature=0.9,
                    top_k=40,
                    top_p=0.95,
                    repeat_penalty=1.1,
                    repeat_last_n=256,
                )
            return self.base_url + "/api/chat", headers, body
        if self.api_type == "openai":
            token_field = (
                "max_completion_tokens"
                if urlsplit(self.base_url).hostname == "api.openai.com"
                else "max_tokens"
            )
            body[token_field] = self.max_tokens
            return self.base_url + "/chat/completions", headers, body
        if self.api_type == "responses":
            body = {
                "model": self.model,
                "input": chat,
                "max_output_tokens": self.max_tokens,
                "store": False,
            }
            if system:
                body["instructions"] = system
            return self.base_url + "/responses", headers, body
        if self.api_type == "anthropic":
            headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
            body = {
                "model": self.model,
                "messages": chat,
                "max_tokens": self.max_tokens,
            }
            if system:
                body["system"] = system
            return self.base_url + "/messages", headers, body
        body = {
            "contents": [
                {
                    "role": "model" if item["role"] == "assistant" else "user",
                    "parts": [{"text": item["content"]}],
                }
                for item in chat
            ],
            "generationConfig": {"maxOutputTokens": self.max_tokens},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        model = quote(self.model.removeprefix("models/"), safe="")
        return (
            f"{self.base_url}/models/{model}:generateContent",
            {"x-goog-api-key": self.api_key},
            body,
        )

    def content(self, data: object) -> str:
        if not isinstance(data, dict) or data.get("error"):
            raise AIModelError(f"{self.label} 未返回有效文字，请检查模型和接口设置。")
        try:
            thinking = False
            if self.api_type == "ollama":
                text = _text_parts(data["message"]["content"])
                thinking = bool(data["message"].get("thinking"))
            elif self.api_type == "openai":
                message = data["choices"][0]["message"]
                text = _text_parts(message.get("content"))
                thinking = bool(
                    message.get("reasoning_content") or message.get("reasoning")
                )
            elif self.api_type == "responses":
                text = "".join(
                    _text_parts(item.get("content"))
                    for item in data.get("output", [])
                    if isinstance(item, dict)
                    and item.get("type") == "message"
                    and item.get("role") == "assistant"
                )
                thinking = any(
                    isinstance(item, dict) and item.get("type") == "reasoning"
                    for item in data.get("output", [])
                )
            elif self.api_type == "anthropic":
                text = _text_parts(data.get("content"), ("text",))
                thinking = any(
                    isinstance(item, dict)
                    and item.get("type") in {"thinking", "redacted_thinking"}
                    for item in data.get("content", [])
                )
            else:
                parts = data["candidates"][0]["content"].get("parts", [])
                text = "".join(
                    item["text"]
                    for item in parts
                    if isinstance(item, dict)
                    and not item.get("thought")
                    and isinstance(item.get("text"), str)
                )
                thinking = any(
                    isinstance(item, dict) and item.get("thought") for item in parts
                )
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise AIModelError(f"{self.label} 返回格式无效，请检查接口类型。") from exc
        if not text.strip():
            if thinking:
                raise AIReplySkipped("模型没有生成可发送的正文。", silent=True)
            raise AIModelError(
                f"{self.label} 未返回文字，可能被模型限制或输出额度耗尽。"
            )
        answer = clean_model_reply(text)
        if not answer:
            raise AIReplySkipped("模型没有生成可发送的正文。", silent=True)
        return answer


def model_api(settings: dict, fallback_key: str = "") -> ModelAPI:
    api_type, base_url = api_identity(settings)
    model = validate_model_name(settings.get("model"), api_type)
    key = validate_api_key(
        settings.get("api_key") or (fallback_key if api_type == "ollama" else "")
    )
    if api_type in {"anthropic", "gemini"} and not key:
        raise AIModelError("请先在本群 AI 回复设置中填写 API Key。")
    try:
        max_tokens = max(64, min(8192, int(settings.get("max_tokens", 1024))))
        keep_alive_minutes = max(
            0, min(120, int(settings.get("keep_alive_minutes", 30)))
        )
    except (ValueError, TypeError, OverflowError) as exc:
        raise AIModelError("生成 Token 上限无效。") from exc
    return ModelAPI(
        api_type,
        base_url,
        model,
        key,
        max_tokens,
        keep_alive_minutes,
        settings.get("fast_reply", True) is not False,
        settings.get("avoid_repetition", True) is not False,
    )
