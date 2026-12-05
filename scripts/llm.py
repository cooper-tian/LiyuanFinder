"""DeepSeek API 接入模块：结构化提取、图片理解与调用治理。

设计要点：
1. 使用 OpenAI 兼容 Python SDK 接入 DeepSeek 官方 API（deepseek-flash）。
2. 从环境变量读取 DEEPSEEK_API_KEY、LLM_BASE_URL、LLM_MODEL，绝不硬编码密钥。
3. 简单信息提取/分类/匹配默认关闭思考模式（reasoning），降低延迟与成本。
4. JSON Output 结构化失物/拾物信息提取，附 JSON 校验、字段校验、空响应处理。
5. 超时、有限次数重试、调用频率限制（令牌桶）、输入/图片/输出长度限制。
6. 全局调用次数与成本控制（环境变量可调，进程内计数）。
7. 不向大模型发送真实联系方式、证件号等个人身份信息。

对外接口：
- llm_available() -> bool
- extract_item(text, kind) -> dict   结构化提取（JSON Output）
- describe_image(image_path, prompt) -> str   图片理解
- chat_with_tools(messages, tools) -> dict   Agent 工具调用单步响应
- usage() -> dict   用量统计
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

try:
    from .common import BASE_DIR, BusinessError, project_path
except ImportError:  # pragma: no cover
    from common import BASE_DIR, BusinessError, project_path

# ---------------------------------------------------------------------------
# 配置（全部来自环境变量，默认值仅用于降级，不含任何密钥）
# ---------------------------------------------------------------------------

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"
MAX_INPUT_CHARS = 4000          # 单次结构化提取输入上限
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 图片大小上限（与业务 validate_image 一致）
MAX_OUTPUT_TOKENS = 500         # 结构化提取输出上限
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 2                 # 有限次数重试
# 调用频率限制（令牌桶）：默认每分钟 20 次
RATE_LIMIT_PER_MINUTE = int(os.environ.get("LLM_RATE_LIMIT_PER_MINUTE", "20"))
# 全局调用次数与成本控制
GLOBAL_CALL_LIMIT = int(os.environ.get("LLM_GLOBAL_CALL_LIMIT", "1000"))

_lazy_client = None
_lazy_client_error = ""
_client_lock = threading.Lock()
_call_lock = threading.Lock()
_usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "last_error": ""}
_rate_tokens = RATE_LIMIT_PER_MINUTE
_rate_updated = time.monotonic()


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _load_dotenv() -> None:
    """尽力加载项目根目录 .env（python-dotenv 可选）。"""
    try:
        from dotenv import load_dotenv

        load_dotenv(BASE_DIR / ".env")
    except Exception:
        pass


def _client():
    """惰性构造 OpenAI 兼容客户端；失败时缓存错误，不反复重试。"""
    global _lazy_client, _lazy_client_error
    with _client_lock:
        if _lazy_client is not None:
            return _lazy_client
        if _lazy_client_error:
            return None
        _load_dotenv()
        api_key = _env("DEEPSEEK_API_KEY")
        if not api_key or api_key.startswith("your_"):
            _lazy_client_error = "未配置 DEEPSEEK_API_KEY"
            return None
        base_url = _env("LLM_BASE_URL", DEFAULT_BASE_URL)
        try:
            from openai import OpenAI

            _lazy_client = OpenAI(api_key=api_key, base_url=base_url, timeout=REQUEST_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001
            _lazy_client_error = f"{type(exc).__name__}: {exc}"
            return None
        return _lazy_client


def llm_available() -> bool:
    return _client() is not None


def llm_configured() -> bool:
    """快速检查助手配置，不导入 SDK、创建 HTTP 客户端或发起网络请求。"""
    _load_dotenv()
    api_key = _env("DEEPSEEK_API_KEY")
    return bool(
        api_key
        and not api_key.startswith("your_")
        and importlib.util.find_spec("openai") is not None
    )


def _model() -> str:
    return _env("LLM_MODEL", DEFAULT_MODEL)


def _acquire_rate() -> None:
    """简单令牌桶限流：超过速率时抛 BusinessError。"""
    global _rate_tokens, _rate_updated
    with _call_lock:
        now = time.monotonic()
        elapsed = now - _rate_updated
        _rate_tokens = min(RATE_LIMIT_PER_MINUTE, _rate_tokens + elapsed * (RATE_LIMIT_PER_MINUTE / 60.0))
        _rate_updated = now
        if _rate_tokens < 1.0:
            raise BusinessError("llm_rate_limited", f"调用过于频繁，请稍后再试（每分钟最多 {RATE_LIMIT_PER_MINUTE} 次）")
        _rate_tokens -= 1.0


def _acquire_global() -> None:
    with _call_lock:
        if _usage["calls"] >= GLOBAL_CALL_LIMIT:
            raise BusinessError("llm_global_limit_reached", "全局大模型调用次数已达上限，请联系管理员")


def _record_usage(input_tokens: int, output_tokens: int) -> None:
    with _call_lock:
        _usage["calls"] += 1
        _usage["input_tokens"] += input_tokens
        _usage["output_tokens"] += output_tokens


def _strip_pii(text: str) -> str:
    """移除手机号、身份证号等个人身份信息，避免发送给大模型。"""
    text = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已脱敏]", text)
    text = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", "[证件号已脱敏]", text)
    text = re.sub(r"(?<!\d)\d{7,}(?!\d)", "[号码已脱敏]", text)
    return text


def _serialize_tool_calls(message: Any) -> list[dict]:
    """将 SDK tool_calls 对象转为可持久化、可回传的普通字典。"""
    calls = []
    for call in getattr(message, "tool_calls", None) or []:
        function = getattr(call, "function", None)
        calls.append({
            "id": str(getattr(call, "id", "")),
            "type": str(getattr(call, "type", "function") or "function"),
            "function": {
                "name": str(getattr(function, "name", "")),
                "arguments": str(getattr(function, "arguments", "") or "{}"),
            },
        })
    return calls


def _chat(messages: list[dict], *, response_format: dict | None = None,
          max_tokens: int = MAX_OUTPUT_TOKENS, thinking: bool = False,
          tools: list[dict] | None = None, tool_choice: str | dict | None = None,
          parallel_tool_calls: bool | None = None) -> dict:
    """带重试与异常处理的底层调用；返回 message 字典。"""
    client = _client()
    if client is None:
        raise BusinessError("llm_not_configured", "大模型未配置（缺少 DEEPSEEK_API_KEY）；已回退本地确定性规则")
    _acquire_rate()
    _acquire_global()
    model = _model()
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": 0.0,
    }
    if response_format is not None:
        kwargs["response_format"] = response_format
    if tools is not None:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = tool_choice or "auto"
    if parallel_tool_calls is not None:
        kwargs["parallel_tool_calls"] = parallel_tool_calls
    # DeepSeek 默认开启思考模式，需要显式控制
    enable_thinking = (
        thinking
        and _env("LLM_ENABLE_THINKING", "").lower()
        in {"1", "true", "yes"}
    )

    kwargs["extra_body"] = {
        "thinking": {
            "type": "enabled" if enable_thinking else "disabled"
        }
    }

    if enable_thinking:
        kwargs["reasoning_effort"] = "low"

    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = client.chat.completions.create(**kwargs)
            choice = response.choices[0]
            message = choice.message
            input_tokens = int(getattr(response, "usage", None) and getattr(response.usage, "prompt_tokens", 0) or 0)
            output_tokens = int(getattr(response, "usage", None) and getattr(response.usage, "completion_tokens", 0) or 0)
            _record_usage(input_tokens, output_tokens)

            content = message.content or ""
            reasoning = getattr(message, "reasoning_content", None) or ""
            finish_reason = choice.finish_reason
            tool_calls = _serialize_tool_calls(message)

            with _call_lock:
                if not content.strip() and not tool_calls:
                    _usage["last_error"] = (
                        f"模型返回空内容，finish_reason={finish_reason}"
                    )
                elif finish_reason == "length":
                    _usage["last_error"] = "模型输出达到 Token 上限"
                else:
                    _usage["last_error"] = ""

            return {
                "content": content,
                "reasoning": reasoning,
                "finish_reason": finish_reason,
                "tool_calls": tool_calls,
            }
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(0.5 * (attempt + 1))
            else:
                break
    with _call_lock:
        _usage["last_error"] = type(last_error).__name__

    raise BusinessError(
        "llm_call_failed",
        f"大模型调用失败：{type(last_error).__name__}: {last_error}"
    )


def chat_with_tools(messages: list[dict], tools: list[dict], *,
                    max_tokens: int = 1200) -> dict:
    """执行一次非思考模式工具调用对话。

    Agent 层负责工具执行与循环；本函数只封装 API 调用、治理和 SDK 对象序列化。
    """
    return _chat(
        messages,
        tools=tools,
        tool_choice="auto",
        parallel_tool_calls=False,
        max_tokens=max_tokens,
        thinking=False,
    )


# ---------------------------------------------------------------------------
# 结构化提取（JSON Output）
# ---------------------------------------------------------------------------

_EXTRACT_SYSTEM = (
    "你是校园失物招领系统的信息提取助手。请从用户描述中提取物品的结构化信息，"
    "只输出 JSON，不要输出任何其他文字。字段："
    "category(标准类别：电子产品/学习用品/生活用品/衣物饰品/证件卡片/体育用品/箱包/其他物品)、"
    "subcategory(具体物品名，如手机/耳机/充电宝/水杯/雨伞/背包)、"
    "color(颜色)、brand(品牌，无则空串)、"
    "campus(校区：粤海校区/丽湖校区，无则空串)、zone(区域，无则空串)、"
    "place(具体地点，无则空串)、floor(楼层，无则空串)、"
    "event_time(ISO8601 时间，仅日期用 YYYY-MM-DD，无则空串)、"
    "summary(一句话概括物品，不含联系方式)。"
    "所有无法确定的字段一律用空字符串，不要编造。"
)

_EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "subcategory": {"type": "string"},
        "color": {"type": "string"},
        "brand": {"type": "string"},
        "campus": {"type": "string"},
        "zone": {"type": "string"},
        "place": {"type": "string"},
        "floor": {"type": "string"},
        "event_time": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["category", "subcategory", "color", "brand", "campus", "zone",
                 "place", "floor", "event_time", "summary"],
}

_VALID_CATEGORIES = {"电子产品", "学习用品", "生活用品", "衣物饰品", "证件卡片", "体育用品", "箱包", "其他物品"}
_VALID_CAMPUSES = {"粤海校区", "丽湖校区"}


def _validate_extraction(data: dict) -> dict:
    """字段校验与清洗：类型强制、非法枚举置空。"""
    clean: dict[str, str] = {}
    for key in _EXTRACT_SCHEMA["properties"]:
        value = data.get(key, "")
        if not isinstance(value, str):
            value = "" if value is None else str(value)
        clean[key] = value.strip()
    if clean["category"] not in _VALID_CATEGORIES:
        clean["category"] = ""
    if clean["campus"] not in _VALID_CAMPUSES:
        clean["campus"] = ""
    return clean


def extract_item(text: str, kind: str = "lost") -> dict:
    """用 DeepSeek JSON Output 提取失物/拾物结构化信息。

    失败或未配置时返回空结构（调用方回退本地确定性规则）。
    """
    text = _strip_pii(str(text or "").strip())[:MAX_INPUT_CHARS]
    if not text:
        return {k: "" for k in _EXTRACT_SCHEMA["properties"]}
    kind_label = "失物" if kind == "lost" else "拾物"
    user = f"这是一条{kind_label}描述：\n{text}"
    try:
        message = _chat(
            [{"role": "system", "content": _EXTRACT_SYSTEM},
             {"role": "user", "content": user}],
            response_format={"type": "json_object"},
            max_tokens=MAX_OUTPUT_TOKENS,
        )
    except BusinessError:
        return {k: "" for k in _EXTRACT_SCHEMA["properties"]}
    content = (message.get("content") or "").strip()
    if not content:
        return {k: "" for k in _EXTRACT_SCHEMA["properties"]}
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        # 兜底：尝试剥离 markdown 代码块
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if not match:
            return {k: "" for k in _EXTRACT_SCHEMA["properties"]}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {k: "" for k in _EXTRACT_SCHEMA["properties"]}
    if not isinstance(data, dict):
        return {k: "" for k in _EXTRACT_SCHEMA["properties"]}
    return _validate_extraction(data)


# ---------------------------------------------------------------------------
# 图片理解（DeepSeek 视觉理解，base64 内联）
# ---------------------------------------------------------------------------

def _encode_image(image_path: str) -> tuple[str, str]:
    path = project_path(image_path)
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise BusinessError("invalid_image", f"图片超过 {MAX_IMAGE_BYTES // (1024 * 1024)} MiB")
    suffix = path.suffix.casefold()
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(suffix)
    if mime is None:
        raise BusinessError("invalid_image_type", "仅支持 jpg/jpeg/png/webp 图片")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}", mime


def describe_image(image_path: str, prompt: str = "") -> str:
    """用 DeepSeek 视觉理解描述图片中的物品（用于拾物登记辅助）。

    失败或未配置时返回空串，调用方回退并提示用户补文字描述。
    """
    client = _client()
    if client is None:
        return ""
    prompt = prompt or "请描述图片中的物品：类别、颜色、品牌、外观特征、是否有明显磨损或标志。只输出物品描述，不要输出其他文字。"
    prompt = _strip_pii(prompt)[:MAX_INPUT_CHARS]
    try:
        data_uri, mime = _encode_image(image_path)
    except BusinessError:
        return ""
    messages = [
        {"role": "system", "content": "你是校园失物招领助手，请根据图片描述物品，用于拾物登记。"},
        {"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]},
    ]
    try:
        message = _chat(
            messages,
            max_tokens=1024,
            thinking=False
        )
    except BusinessError:
        return ""
    return (message.get("content") or "").strip()


def translate_public_text(text: str, target_lang: str = "en") -> str:
    """将公开物品描述/交接地点翻译为英文或中文（不接收任何私密字段，强制脱敏）。"""
    clean = _strip_pii(str(text or "").strip())[:1000]
    if not clean:
        return ""
    if target_lang == "en":
        sys_prompt = (
            "You translate short Shenzhen University campus lost-and-found public item descriptions "
            "into natural, concise English. Keep proper names clear (e.g., Yuehai Campus, Lihu Campus, "
            "Huidian Building / North Library, Qiming Building). Output ONLY the English translation with no notes."
        )
    else:
        sys_prompt = "你是校园失物招领翻译助手，请将公开物品描述准确、简洁地翻译为中文，只输出译文。"
    messages = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": clean},
    ]
    message = _chat(messages, max_tokens=400, thinking=False)
    return (message.get("content") or "").strip()


def usage() -> dict:
    with _call_lock:
        return dict(_usage)


if __name__ == "__main__":
    import sys

    # 命令行自检：打印配置状态与可用性（不泄露密钥）
    _load_dotenv()
    print(json.dumps({
        "available": llm_available(),
        "model": _model(),
        "base_url": _env("LLM_BASE_URL", DEFAULT_BASE_URL),
        "rate_limit_per_minute": RATE_LIMIT_PER_MINUTE,
        "global_call_limit": GLOBAL_CALL_LIMIT,
        "api_key_configured": bool(_env("DEEPSEEK_API_KEY")) and not _env("DEEPSEEK_API_KEY").startswith("your_"),
        "error": _lazy_client_error,
    }, ensure_ascii=False, indent=2))
