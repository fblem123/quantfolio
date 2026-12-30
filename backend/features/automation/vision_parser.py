"""BYOK multimodal Vision LLM portfolio screenshot parser and SSRF endpoint guard."""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from features.automation.schemas import VisionModelConfig
from shared.errors import ApplicationError

MAX_IMAGE_BYTES = 4 * 1024 * 1024
_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_DATA_URL_RE = re.compile(r"^data:(image/(?:png|jpeg|jpg|webp));base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_vision_endpoint(url: str) -> str:
    """Validate user-provided vision API URL and reject SSRF targets (private/loopback/metadata IPs)."""
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        raise ApplicationError(422, "视觉模型接口 URL 格式无效。") from None
    if parsed.scheme != "https" or not parsed.hostname:
        raise ApplicationError(422, "视觉模型接口仅支持 HTTPS 地址。")
    if parsed.username or parsed.password or parsed.fragment:
        raise ApplicationError(422, "视觉模型接口 URL 不能包含账号密码或片段。")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "metadata.google.internal", "metadata"} or host.endswith((".local", ".internal")):
        raise ApplicationError(422, "不允许访问内网或本机地址。")
    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            raise ApplicationError(422, "不允许访问内网或保留 IP 地址。")
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            raise ApplicationError(422, f"无法解析视觉模型域名：{host}") from None
        if not infos:
            raise ApplicationError(422, f"无法解析视觉模型域名：{host}")
        for info in infos:
            ip_str = info[4][0]
            if _is_forbidden_ip(ip_str):
                raise ApplicationError(422, "视觉模型域名解析到受限内网地址，已拒绝请求。")
    return url.strip()


def _decode_image(raw: str) -> tuple[str, str]:
    """Return (mime_type, base64_payload) after validating format and size."""
    text = (raw or "").strip()
    m = _DATA_URL_RE.match(text)
    if m:
        mime = m.group(1).lower()
        if mime == "image/jpg":
            mime = "image/jpeg"
        b64_data = re.sub(r"\s+", "", m.group(2))
    else:
        mime = "image/jpeg"
        b64_data = re.sub(r"\s+", "", text)
    try:
        decoded = base64.b64decode(b64_data, validate=True)
    except Exception:
        raise ApplicationError(422, "截图数据不是有效的 Base64 图片格式。") from None
    if len(decoded) == 0:
        raise ApplicationError(422, "上传的截图为空。")
    if len(decoded) > MAX_IMAGE_BYTES:
        raise ApplicationError(413, "单张截图不能超过 4 MiB，请压缩后重试。")
    return mime, b64_data


def _extract_json_block(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Model output must be a JSON object")
    return data


def _build_vision_prompt(holdings: list[Any], instruction: str, reconcile_mode: str) -> str:
    catalog = [
        {
            "type": h.type,
            "code": h.code,
            "name": h.name,
            "holding_amount": h.holding_amount,
            "yield_rate": h.yield_rate,
            "shares": h.shares,
            "cost_price": h.cost_price,
        }
        for h in holdings
    ]
    return (
        "你是专业的中国股票与公募基金持仓对账解析助手。"
        "请结合用户提供的持仓截图和文字说明，提取所有持仓变更或持仓条目，输出严格 JSON 对象（不要输出任何额外说明文字）。\n"
        f"当前对账模式：{reconcile_mode}（patch=仅提取提及或截图中的持仓变更；full_snapshot=截图/文本代表完整持仓列表）。\n"
        f"用户现有持仓清单（用于精确匹配截图中被截断的基金/股票简称与代码）：\n{json.dumps(catalog, ensure_ascii=False)}\n"
        "输出 JSON 格式：\n"
        "{\n"
        '  "operations": [\n'
        "    {\n"
        '      "intent": "set | add_delta | reduce_delta | delete",\n'
        '      "type": "stock | fund",\n'
        '      "code": "股票用 sh/sz/bj+6位代码（如 sh600036），基金用6位数字（如 011144），无法确定填 null",\n'
        '      "name": "资产名称",\n'
        '      "holding_amount": 基金持有金额(元，数字或null),\n'
        '      "yield_rate": 基金持有收益率(百分比数值，如 -18.5 表示 -18.5%，数字或null),\n'
        '      "shares": 股票持有股数(数字或null),\n'
        '      "cost_price": 股票成本价(数字或null),\n'
        '      "buy_date": "YYYY-MM-DD 或 null",\n'
        '      "confidence": 0.0到1.0,\n'
        '      "note": "简短识别依据"\n'
        "    }\n"
        "  ],\n"
        '  "warnings": ["如有模糊或不确定之处请列出"]\n'
        "}\n"
        "规则：\n"
        "1. 支付宝/天天基金/蚂蚁财富截图中的基金一般有「金额/持有金额」和「持有收益率(%)」，填 type=fund、holding_amount、yield_rate。\n"
        "2. 同花顺/东方财富/券商 App 中的 A 股/场内 ETF 一般有「持仓/股数」和「成本价」，填 type=stock、shares、cost_price。\n"
        "3. 如果截图中名称与现有持仓高度匹配，请直接复用现有持仓的 code 和 type。\n"
        "4. 不要编造截图中不存在的标的或数字；无法确认的字段填 null。\n"
        + (f"\n用户补充文字说明：\n{instruction}\n" if instruction.strip() else "")
    )


async def _parse_with_vision_llm(
    vision: VisionModelConfig,
    instruction: str,
    images: list[str],
    holdings: list[Any],
    reconcile_mode: str,
) -> tuple[list[dict[str, Any]], list[str], str]:
    decoded_images = [_decode_image(img) for img in images]
    prompt = _build_vision_prompt(holdings, instruction, reconcile_mode)

    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        if vision.provider == "gemini":
            model_name = vision.model or "gemini-2.5-flash"
            if not _GEMINI_MODEL_RE.fullmatch(model_name):
                raise ApplicationError(422, "Gemini 模型名称格式无效。")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            parts: list[dict[str, Any]] = [{"text": prompt}]
            for mime, b64_data in decoded_images:
                parts.append({"inline_data": {"mime_type": mime, "data": b64_data}})
            payload = {
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            }
            headers = {"x-goog-api-key": vision.api_key, "Content-Type": "application/json"}
            try:
                async with session.post(url, json=payload, headers=headers) as resp:
                    raw_text = await resp.text()
                    if resp.status >= 400:
                        raise ApplicationError(502, f"Gemini 视觉接口返回错误 (HTTP {resp.status})，请检查 API Key 与模型名。")
                    data = json.loads(raw_text)
            except ApplicationError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError):
                raise ApplicationError(504, "调用 Gemini 视觉模型超时或网络不可达。") from None
            try:
                content = data["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError):
                raise ApplicationError(502, "Gemini 视觉模型未返回有效识别内容。") from None
            parser_label = f"vision:gemini:{model_name}"
        else:
            url = validate_vision_endpoint(vision.base_url or "https://api.openai.com/v1/chat/completions")
            model_name = vision.model or "gpt-4o-mini"
            user_content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for mime, b64_data in decoded_images:
                user_content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64_data}"},
                })
            payload = {
                "model": model_name,
                "temperature": 0.1,
                "messages": [{"role": "user", "content": user_content}],
                "response_format": {"type": "json_object"},
            }
            headers = {"Authorization": f"Bearer {vision.api_key}", "Content-Type": "application/json"}
            try:
                async with session.post(url, json=payload, headers=headers) as resp:
                    raw_text = await resp.text()
                    if resp.status >= 400:
                        raise ApplicationError(502, f"视觉模型接口返回错误 (HTTP {resp.status})，请检查接口地址、API Key 与模型名。")
                    data = json.loads(raw_text)
            except ApplicationError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError):
                raise ApplicationError(504, "调用视觉模型接口超时或网络不可达。") from None
            try:
                content = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                raise ApplicationError(502, "视觉模型未返回有效识别内容。") from None
            parser_label = f"vision:openai_compatible:{model_name}"

    try:
        parsed_json = _extract_json_block(content)
    except Exception:
        raise ApplicationError(502, "视觉模型返回的 JSON 无法解析，请重试或补充文字说明。") from None

    ops = parsed_json.get("operations")
    if not isinstance(ops, list):
        raise ApplicationError(502, "视觉模型返回缺少 operations 列表。")
    warnings = [str(w) for w in (parsed_json.get("warnings") or []) if w]
    return [o for o in ops if isinstance(o, dict)], warnings, parser_label
