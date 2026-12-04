"""DeepSeek 客户端封装。

设计要点：
1. 密钥只在此处从环境变量 / .env 读取，任何返回值、异常信息、日志都不会带出密钥原文。
2. 对外暴露两种调用方式：一次性返回（collect）与流式生成（stream_text）。
3. 模型返回的 JSON 常常裹着 ```json 或前后废话，这里统一做稳健提取。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Iterator

import requests

from . import prompts as P

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"


# ------------------------------------------------------------
# 配置
# ------------------------------------------------------------

def _load_env() -> dict:
    """读取 .env，进程环境变量优先于文件。"""
    values: dict[str, str] = {}
    if ENV_PATH.exists():
        try:
            for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
        except OSError:
            pass
    for k in list(values) + [
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_BASE_URL",
        "MODEL_VISION",
        "MODEL_REVIEW",
        "MODEL_CHAT",
        "REVIEW_EFFORT",
        "PORT",
    ]:
        if os.environ.get(k):
            values[k] = os.environ[k]
    return values


_ENV = _load_env()

API_KEY = _ENV.get("DEEPSEEK_API_KEY", "")
BASE_URL = (_ENV.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
MODEL_VISION = _ENV.get("MODEL_VISION") or "deepseek-flash"
MODEL_REVIEW = _ENV.get("MODEL_REVIEW") or "deepseek-flash"
MODEL_CHAT = _ENV.get("MODEL_CHAT") or "deepseek-flash"
REVIEW_EFFORT = (_ENV.get("REVIEW_EFFORT") or "").lower() or None
PORT = int(_ENV.get("PORT") or 8760)


def key_configured() -> bool:
    return bool(API_KEY) and API_KEY.startswith("sk-") and len(API_KEY) > 20


def masked_key() -> str:
    """给前端看的掩码，只暴露头尾各 4 位，不足以还原密钥。"""
    if not key_configured():
        return ""
    if len(API_KEY) <= 12:
        return "****"
    return f"{API_KEY[:6]}……{API_KEY[-4:]}"


def save_key(new_key: str) -> None:
    """把新密钥写回 .env，并热更新内存中的值。

    只替换 DEEPSEEK_API_KEY 那一行，保留文件里其他配置与注释。
    """
    global API_KEY
    new_key = new_key.strip()
    if not new_key.startswith("sk-"):
        raise ValueError("密钥格式不对，应以 sk- 开头")

    lines: list[str] = []
    replaced = False
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("DEEPSEEK_API_KEY="):
            lines[i] = f"DEEPSEEK_API_KEY={new_key}"
            replaced = True
            break
    if not replaced:
        lines.append(f"DEEPSEEK_API_KEY={new_key}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    API_KEY = new_key


# ------------------------------------------------------------
# 底层请求
# ------------------------------------------------------------

class LLMError(RuntimeError):
    """调用失败时抛出，消息面向用户，不含密钥。"""


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }


def _post(payload: dict, stream: bool, timeout: tuple = (20, 300)):
    """带一次轻量重试的 POST。4xx 直接抛出，5xx / 超时重试一次。"""
    if not key_configured():
        raise LLMError("尚未配置 API 密钥，请点击右上角「设置」填入。")

    last_err = ""
    for attempt in range(2):
        try:
            resp = requests.post(
                f"{BASE_URL}/chat/completions",
                headers=_headers(),
                json=payload,
                stream=stream,
                timeout=timeout,
            )
        except requests.Timeout:
            last_err = "请求超时，模型可能排队中。"
            if attempt == 0:
                time.sleep(1.5)
                continue
            raise LLMError(last_err)
        except requests.RequestException as exc:
            raise LLMError(f"网络请求失败：{type(exc).__name__}")

        if resp.status_code == 200:
            return resp

        detail = ""
        try:
            body = resp.json()
            detail = (body.get("error") or {}).get("message") or json.dumps(
                body, ensure_ascii=False
            )[:200]
        except Exception:
            detail = resp.text[:200]

        if resp.status_code == 401:
            raise LLMError("密钥无效或已失效，请在「设置」中更新。")
        if resp.status_code == 402:
            raise LLMError("账户余额不足，请到 DeepSeek 平台充值。")
        if resp.status_code == 429:
            if attempt == 0:
                time.sleep(2.5)
                continue
            raise LLMError("请求过于频繁，请稍等片刻再试。")
        if resp.status_code >= 500 and attempt == 0:
            time.sleep(1.5)
            continue

        raise LLMError(f"接口返回 {resp.status_code}：{detail}")

    raise LLMError(last_err or "调用失败")


# ------------------------------------------------------------
# 文本增量
# ------------------------------------------------------------

def _iter_sse(resp) -> Iterator[dict]:
    """把 SSE 行解析成 delta 文本。推理模型的 reasoning_content 会被丢弃。"""
    for raw in resp.iter_lines(decode_unicode=True):
        if not raw:
            continue
        line = raw.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line == "[DONE]":
            if line == "[DONE]":
                return
            continue
        try:
            chunk = json.loads(line)
        except json.JSONDecodeError:
            continue
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}
        text = delta.get("content")
        if text:
            yield {"text": text}
        if choices[0].get("finish_reason"):
            yield {"finish": choices[0]["finish_reason"]}


def stream_text(
    messages: list,
    model: str | None = None,
    *,
    json_mode: bool = False,
    effort: str | None = None,
    max_tokens: int = 8192,
) -> Iterator[str]:
    """流式生成纯文本增量。"""
    payload: dict = {
        "model": model or MODEL_CHAT,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if effort:
        payload["reasoning_effort"] = effort

    resp = _post(payload, stream=True)
    try:
        for ev in _iter_sse(resp):
            if "text" in ev:
                yield ev["text"]
    finally:
        resp.close()


def collect_text(
    messages: list,
    model: str | None = None,
    *,
    json_mode: bool = False,
    effort: str | None = None,
    max_tokens: int = 8192,
) -> str:
    """一次性拿到完整文本。"""
    payload: dict = {
        "model": model or MODEL_CHAT,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if effort:
        payload["reasoning_effort"] = effort

    resp = _post(payload, stream=False)
    try:
        data = resp.json()
    except ValueError:
        raise LLMError("接口返回了无法解析的内容。")

    choices = data.get("choices") or []
    if not choices:
        raise LLMError("模型没有返回内容，请重试。")
    choice = choices[0]
    message = choice.get("message") or {}
    content = message.get("content") or ""

    # 先看截断：正文可能有内容但只有一半，再往下走会报一个看不懂的解析错误
    if choice.get("finish_reason") == "length":
        if not content.strip():
            raise LLMError(
                "模型把额度全用在内部推理上了，正文没写出来。"
                "已调高上限，如果仍然出现，请把记录数减少一些再试。"
            )
        raise LLMError("输出被截断（内容不完整），请重试或减少记录数。")

    if not content.strip():
        raise LLMError("模型返回为空，请重试。")
    return content


# ------------------------------------------------------------
# 图片识别
# ------------------------------------------------------------

def ocr_image(data_url: str, mode: str = "translate") -> str:
    """把图片交给多模态模型提取题干。

    翻译模式只取中文原文；作文模式要题目 + 提纲，两者规则不同
    （作文模式若沿用翻译那套，会把英文题目一起丢掉）。
    """
    prompt = P.OCR_PROMPT_ESSAY if mode == "essay" else P.OCR_PROMPT_TRANSLATE
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }
    ]
    text = collect_text(messages, model=MODEL_VISION, max_tokens=2000)
    return text.strip()


# ------------------------------------------------------------
# JSON 稳健提取
# ------------------------------------------------------------

def extract_json(text: str) -> dict:
    """从模型输出里抠出第一个完整 JSON 对象。

    依次尝试：整体解析 → 去掉 ```json 围栏 → 从每个 { 起 raw_decode。
    """
    if not text:
        raise LLMError("模型返回为空。")

    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for i, ch in enumerate(cleaned):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(cleaned[i:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    raise LLMError("模型返回的评分结果格式异常，请重试一次。")
