"""Hybrid portfolio parser: zero-key Chinese instruction/table rules + BYOK multimodal Vision LLM."""
from __future__ import annotations

import asyncio
import base64
import csv
import io
import ipaddress
import json
import logging
import math
import re
import socket
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from features.automation.schemas import (
    HoldingDiffItem,
    ReconcilePreviewRequest,
    ReconcilePreviewResponse,
    VisionModelConfig,
)
from integrations.market.client import search_fund, search_stock
from shared.assets.codes import classify_asset_code, normalize_fund_code, normalize_stock_code
from shared.errors import ApplicationError

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 4 * 1024 * 1024
_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_DATA_URL_RE = re.compile(r"^data:(image/(?:png|jpeg|jpg|webp));base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
_CODE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])((?:sh|sz|bj)\d{6}|\d{6}(?:\.(?:sh|sz|bj|of))?)(?![A-Za-z0-9])", re.IGNORECASE)

_DELETE_KEYWORDS = ("清仓", "全部卖出", "卖完", "全部赎回", "删除", "移除", "清掉")
_ADD_KEYWORDS = ("加仓", "增持", "补仓", "定投", "申购")
_REDUCE_KEYWORDS = ("减仓", "减持", "赎回", "卖出")
_SET_KEYWORDS = ("新增", "添加", "建仓", "改为", "改成", "更新", "设为", "调整为", "修改为", "修改", "持有", "持仓")
_STOCK_HINTS = ("股", "股票", "股价", "成本价", "成本", "均价", "etf", "sh", "sz", "bj")
_FUND_HINTS = ("基金", "净值", "收益率", "持有金额", "持仓金额", "联接", "混合", "指数", "债券", "qdii", "lof", "货币")


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return round(f, 6) if math.isfinite(f) else None
    text = str(value).strip().replace(",", "").replace("¥", "").replace("￥", "").replace("元", "")
    if not text:
        return None
    mult = 1.0
    if text.endswith("万"):
        mult = 10000.0
        text = text[:-1].strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        f = float(text) * mult
    except ValueError:
        return None
    return round(f, 6) if math.isfinite(f) else None


def _safe_date(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(text[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _clean_name_text(text: str) -> str:
    return re.sub(r"[\s\(\)（）【】\[\]·\-—_]+", "", (text or "").lower())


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


def _match_existing_holding(
    holdings: list[Any],
    code: str | None = None,
    asset_type: str | None = None,
    name: str | None = None,
    raw_clause: str = "",
) -> Any | None:
    if code:
        raw_c = code.strip().lower()
        stock_norm = normalize_stock_code(raw_c)
        fund_norm = normalize_fund_code(raw_c)
        digits = re.sub(r"\D", "", raw_c)
        for h in holdings:
            if asset_type and h.type != asset_type:
                continue
            hc = (h.code or "").strip().lower()
            if hc in {raw_c, stock_norm, fund_norm} or (len(digits) == 6 and hc.endswith(digits)):
                return h
        # Fallback ignoring asset_type if code uniquely matches one holding
        for h in holdings:
            hc = (h.code or "").strip().lower()
            if hc in {raw_c, stock_norm, fund_norm} or (len(digits) == 6 and hc.endswith(digits)):
                return h

    # Fuzzy match by name or raw clause text
    candidates_text = [t for t in (name, raw_clause) if t]
    for query in candidates_text:
        q_clean = _clean_name_text(query)
        if len(q_clean) < 2:
            continue
        best = None
        best_score = 0
        for h in holdings:
            h_clean = _clean_name_text(h.name or "")
            if not h_clean:
                continue
            if h_clean == q_clean:
                return h
            if h_clean in q_clean:
                score = len(h_clean) * 3
            elif q_clean in h_clean and len(q_clean) >= 2:
                score = len(q_clean) * 2
            else:
                # Longest common contiguous substring
                longest = 0
                for start in range(len(q_clean)):
                    for end in range(start + 3, len(q_clean) + 1):
                        sub = q_clean[start:end]
                        if sub in h_clean and (end - start) > longest:
                            longest = end - start
                score = longest if longest >= 3 else 0
            if score > best_score:
                best_score = score
                best = h
        if best is not None and best_score >= 4:
            return best
    return None


def _looks_like_delimited_table(text: str) -> bool:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 1:
        return False
    tab_lines = sum(1 for ln in lines if "\t" in ln)
    if tab_lines >= 1 and (tab_lines == len(lines) or len(lines) >= 2):
        return True
    first = lines[0].lower()
    if any(sep in first for sep in (",", "|", "\t")) and any(k in first for k in ("code", "代码", "持有金额", "股数", "成本")):
        return True
    return False


def _parse_delimited_table(text: str, holdings: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    delimiter = "\t" if any("\t" in ln for ln in lines) else ("|" if any("|" in ln for ln in lines) else ",")
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    rows = [[cell.strip() for cell in r] for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return [], []

    header_aliases = {
        "type": {"type", "类型", "资产类型", "品种"},
        "code": {"code", "代码", "证券代码", "基金代码", "股票代码"},
        "name": {"name", "名称", "简称", "证券名称", "基金名称", "股票名称", "标的"},
        "holding_amount": {"holding_amount", "持有金额", "持仓金额", "市值", "金额", "参考市值", "最新市值"},
        "yield_rate": {"yield_rate", "持有收益率", "收益率", "盈亏率", "盈亏比例", "收益率(%)"},
        "shares": {"shares", "股数", "持仓", "持仓数量", "持有股数", "当前持仓", "证券数量", "数量"},
        "cost_price": {"cost_price", "成本价", "成本", "参考成本价", "持仓成本", "均价"},
        "buy_date": {"buy_date", "买入日期", "建仓日期", "日期"},
    }

    col_map: dict[int, str] = {}
    first_row = rows[0]
    for idx, cell in enumerate(first_row):
        norm = cell.lower().replace("（", "(").replace("）", ")").strip()
        for field, aliases in header_aliases.items():
            if norm in aliases or any(alias in norm for alias in aliases if len(alias) >= 2):
                col_map[idx] = field
                break

    has_header = len(col_map) >= 2
    data_rows = rows[1:] if has_header else rows
    parsed: list[dict[str, Any]] = []
    unmatched: list[str] = []

    for row_idx, cells in enumerate(data_rows, start=2 if has_header else 1):
        if has_header:
            entry: dict[str, Any] = {"intent": "set", "confidence": 0.96, "note": f"表格第 {row_idx} 行"}
            for idx, field in col_map.items():
                if idx >= len(cells):
                    continue
                val = cells[idx]
                if not val:
                    continue
                if field == "type":
                    low = val.lower()
                    if low in {"stock", "股票", "a股", "etf"}:
                        entry["type"] = "stock"
                    elif low in {"fund", "基金", "场外基金", "公募基金"}:
                        entry["type"] = "fund"
                elif field in {"code", "name"}:
                    entry[field] = val
                elif field == "buy_date":
                    entry["buy_date"] = _safe_date(val)
                else:
                    entry[field] = _safe_float(val)
            if entry.get("code") or entry.get("name"):
                parsed.append(entry)
            else:
                unmatched.append(f"表格第 {row_idx} 行缺少代码或名称：{' / '.join(cells[:4])}")
        else:
            # Headerless table row: treat as a single natural-language/structured line
            line_text = " ".join(cells)
            line_ops, line_unmatched = _parse_nl_clauses(line_text, holdings)
            parsed.extend(line_ops)
            unmatched.extend(line_unmatched)
    return parsed, unmatched


def _extract_nl_fields(clause: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    code_match = _CODE_TOKEN_RE.search(clause)
    if code_match:
        out["code"] = code_match.group(1)

    # Buy date
    m_date = re.search(r"(?:买入日期|建仓日期|日期)?\s*[:：为是]?\s*(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})", clause)
    if m_date:
        out["buy_date"] = _safe_date(m_date.group(1))

    # Shares
    m_shares = re.search(
        r"(?:(?:股数|持仓股数|持股|数量|加仓|增持|补仓|买入|减仓|减持|卖出)\s*[:：为是]?\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*股|"
        r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*股|"
        r"(?:股数|持仓股数|持股数量)\s*[:：为是]?\s*(\d+(?:,\d{3})*(?:\.\d+)?))",
        clause,
    )
    if m_shares:
        raw = next(g for g in m_shares.groups() if g is not None)
        out["shares"] = _safe_float(raw)

    # Cost price
    m_cost = re.search(
        r"(?:成本价|成本|均价|买入价|成交价|单价|价格|@)\s*[:：为是]?\s*[¥￥]?\s*(\d+(?:,\d{3})*(?:\.\d+)?)",
        clause,
    )
    if m_cost:
        out["cost_price"] = _safe_float(m_cost.group(1))

    # Yield rate
    m_yield = re.search(
        r"(?:持有收益率|收益率|盈亏率|收益|涨跌幅)\s*[:：为是]?\s*([+-]?\d+(?:\.\d+)?)\s*%?",
        clause,
    )
    if not m_yield:
        m_yield = re.search(r"([+-]?\d+(?:\.\d+)?)\s*%", clause)
    if m_yield:
        out["yield_rate"] = _safe_float(m_yield.group(1))

    # Holding amount (explicit label or `<num>元/万元` when not cost price)
    m_amt = re.search(
        r"(?:持有金额|持仓金额|金额|市值|持仓|加仓|增持|补仓|定投|申购|减仓|赎回|买入)\s*[:：为是]?\s*[¥￥]?\s*(\d+(?:,\d{3})*(?:\.\d+)?)(万)?\s*(?:元|块)?(?!\s*股)",
        clause,
    )
    if m_amt:
        # Avoid capturing the bare 6-digit code or cost price
        matched_str = m_amt.group(0)
        num_text = m_amt.group(1) + (m_amt.group(2) or "")
        if not (out.get("code") and num_text == re.sub(r"\D", "", out["code"]) and "元" not in matched_str and "金额" not in matched_str and "市值" not in matched_str):
            if "股" not in matched_str and not re.search(r"(?:成本|均价|价格|单价)", matched_str):
                out["holding_amount"] = _safe_float(num_text)
    if "holding_amount" not in out:
        m_yuan = re.search(r"(?<![成本价格均单@])(\d+(?:,\d{3})*(?:\.\d+)?)(万)?\s*元", clause)
        if m_yuan:
            # Make sure this isn't immediately after cost_price label
            prefix = clause[max(0, m_yuan.start() - 5):m_yuan.start()]
            if not any(k in prefix for k in ("成本", "均价", "价格", "单价", "买入价", "成交价")):
                out["holding_amount"] = _safe_float(m_yuan.group(1) + (m_yuan.group(2) or ""))

    # Fallback: if headerless space-separated line like `011144 华安汇宏 5500.20 -18.5%`
    if "holding_amount" not in out and "shares" not in out and out.get("code"):
        remainder = clause.replace(out["code"], " ")
        remainder = re.sub(r"[+-]?\d+(?:\.\d+)?\s*%", " ", remainder)
        bare_nums = re.findall(r"(?<![A-Za-z0-9.])\d+(?:,\d{3})*(?:\.\d+)?(?![A-Za-z0-9.%])", remainder)
        if len(bare_nums) == 1:
            out["holding_amount"] = _safe_float(bare_nums[0])

    # Extract candidate Chinese/English name text
    stripped = _CODE_TOKEN_RE.sub(" ", clause)
    stripped = re.sub(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}", " ", stripped)
    stripped = re.sub(r"[+-]?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:万元|万|元|股|%)?", " ", stripped)
    for kw in (
        *_DELETE_KEYWORDS, *_ADD_KEYWORDS, *_REDUCE_KEYWORDS, *_SET_KEYWORDS,
        "持有金额", "持仓金额", "金额", "市值", "收益率", "盈亏率", "收益", "股数",
        "成本价", "成本", "均价", "价格", "买入价", "买入", "把", "将", "的", "为", "到", "成", "股票", "基金",
    ):
        stripped = stripped.replace(kw, " ")
    name_tokens = [tok.strip(" ，,、:：()（）") for tok in re.split(r"[\s,，:：]+", stripped) if len(tok.strip(" ，,、:：")) >= 2]
    if name_tokens:
        out["name"] = max(name_tokens, key=len)

    return out


def _parse_nl_clauses(text: str, holdings: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    clauses = [c.strip() for c in re.split(r"[\n;；。]+", text) if c.strip()]
    parsed: list[dict[str, Any]] = []
    unmatched: list[str] = []

    for clause in clauses:
        low = clause.lower()
        fields = _extract_nl_fields(clause)
        existing = _match_existing_holding(
            holdings,
            code=fields.get("code"),
            name=fields.get("name"),
            raw_clause=clause,
        )

        # Determine intent
        if any(kw in clause for kw in _DELETE_KEYWORDS):
            intent = "delete"
        elif any(kw in clause for kw in _ADD_KEYWORDS):
            intent = "add_delta"
        elif any(kw in clause for kw in _REDUCE_KEYWORDS):
            intent = "reduce_delta"
        elif "买入" in clause:
            if existing is not None and not any(kw in clause for kw in ("改为", "改成", "设为", "总共", "现有", "新增", "建仓")):
                intent = "add_delta"
            else:
                intent = "set"
        else:
            intent = "set"

        # Infer asset type
        inferred_type: str | None = None
        if existing is not None:
            inferred_type = existing.type
        elif fields.get("code") and re.match(r"^(sh|sz|bj)\d{6}$", fields["code"].lower()):
            inferred_type = "stock"
        elif fields.get("shares") is not None or fields.get("cost_price") is not None or any(k in low for k in ("股票", "a股", "股数", "成本价")):
            inferred_type = "stock"
        elif fields.get("holding_amount") is not None or fields.get("yield_rate") is not None or any(k in low for k in _FUND_HINTS):
            inferred_type = "fund"

        if not existing and not fields.get("code") and not fields.get("name"):
            unmatched.append(f"未能识别标的：{clause}")
            continue

        if intent != "delete" and not any(
            fields.get(k) is not None for k in ("holding_amount", "yield_rate", "shares", "cost_price", "buy_date")
        ):
            unmatched.append(f"指令缺少具体数值（金额/股数/成本/收益率）：{clause}")
            continue

        op: dict[str, Any] = {
            "intent": intent,
            "type": inferred_type,
            "code": fields.get("code") or (existing.code if existing else None),
            "name": fields.get("name") or (existing.name if existing else None),
            "holding_amount": fields.get("holding_amount"),
            "yield_rate": fields.get("yield_rate"),
            "shares": fields.get("shares"),
            "cost_price": fields.get("cost_price"),
            "buy_date": fields.get("buy_date"),
            "confidence": 0.95 if existing or fields.get("code") else 0.78,
            "note": clause[:80],
            "_matched_id": existing.id if existing else None,
        }
        parsed.append(op)
    return parsed, unmatched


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


async def _resolve_unknown_asset(
    asset_type: str | None, code: str | None, name: str | None
) -> tuple[str | None, str | None, str | None]:
    """Resolve canonical (type, code, name) using code rules and online symbol search if needed."""
    # 1. Code provided
    if code:
        raw = code.strip()
        if asset_type in {"stock", "fund"}:
            norm, err = classify_asset_code(asset_type, raw)
            if norm and not err:
                return asset_type, norm, name
        # Try inferring from prefix
        if re.match(r"^(sh|sz|bj)\d{6}$", raw.lower()) or re.match(r"^\d{6}\.(sh|sz|bj)$", raw.lower()):
            norm, err = classify_asset_code("stock", raw)
            if norm and not err:
                return "stock", norm, name
        if raw.upper().endswith(".OF"):
            norm, err = classify_asset_code("fund", raw)
            if norm and not err:
                return "fund", norm, name

    # 2. Online lookup by keyword (code or name)
    keyword = (code or name or "").strip()
    if not keyword:
        return asset_type, None, name

    search_order = [asset_type] if asset_type in {"stock", "fund"} else ["fund", "stock"]
    for kind in search_order:
        try:
            hits = await (search_stock(keyword) if kind == "stock" else search_fund(keyword))
        except Exception:
            hits = []
        if hits:
            top = hits[0]
            hit_code = top.get("code")
            hit_name = top.get("name") or name
            norm, err = classify_asset_code(kind, str(hit_code or ""))
            if norm and not err:
                return kind, norm, hit_name

    # 3. Last resort: if 6 digits and type known/fallback
    if code and re.fullmatch(r"\d{6}", code.strip()):
        fallback_kind = asset_type or "fund"
        norm, err = classify_asset_code(fallback_kind, code.strip())
        if norm and not err:
            return fallback_kind, norm, name
    return asset_type, None, name


def _holding_snapshot(h: Any) -> dict[str, Any]:
    return {
        "name": h.name,
        "holding_amount": h.holding_amount,
        "yield_rate": h.yield_rate,
        "shares": h.shares,
        "cost_price": h.cost_price,
        "buy_date": str(h.buy_date) if h.buy_date else None,
    }


def _fmt_num(val: float | None, suffix: str = "") -> str:
    if val is None:
        return "—"
    return f"{val:.2f}{suffix}"


def _numbers_equal(a: float | None, b: float | None, tol: float = 1e-4) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(a - b) <= tol


async def build_reconcile_preview(
    req: ReconcilePreviewRequest,
    holdings: list[Any],
) -> ReconcilePreviewResponse:
    if not req.instruction.strip() and not req.images:
        raise ApplicationError(422, "请至少输入一条持仓更新指令、粘贴表格，或上传持仓截图。")

    warnings: list[str] = []
    unmatched: list[str] = []

    if req.images:
        if req.vision is None:
            raise ApplicationError(
                422,
                "已上传截图，请先点击下方「视觉大模型设置」填写你自己的 Gemini 或 OpenAI 兼容 API Key（仅存于本机浏览器），或直接粘贴持仓文字/表格。",
            )
        raw_ops, llm_warnings, parser_used = await _parse_with_vision_llm(
            req.vision, req.instruction, req.images, holdings, req.reconcile_mode
        )
        warnings.extend(llm_warnings)
    elif req.vision is not None and not _looks_like_delimited_table(req.instruction) and len(req.instruction) > 200:
        # User explicitly configured AI model and pasted long free-form text
        raw_ops, llm_warnings, parser_used = await _parse_with_vision_llm(
            req.vision, req.instruction, [], holdings, req.reconcile_mode
        )
        warnings.extend(llm_warnings)
    elif _looks_like_delimited_table(req.instruction):
        raw_ops, unmatched = _parse_delimited_table(req.instruction, holdings)
        parser_used = "rules:table"
    else:
        raw_ops, unmatched = _parse_nl_clauses(req.instruction, holdings)
        parser_used = "rules:chinese_nl"

    holdings_by_id = {h.id: h for h in holdings}
    seen_existing_ids: set[int] = set()
    items: list[HoldingDiffItem] = []

    for idx, raw in enumerate(raw_ops, start=1):
        intent = str(raw.get("intent") or "set").lower()
        if intent not in {"set", "add_delta", "reduce_delta", "delete"}:
            intent = "set"

        existing = holdings_by_id.get(raw.get("_matched_id")) if raw.get("_matched_id") else None
        if existing is None:
            existing = _match_existing_holding(
                holdings,
                code=raw.get("code"),
                asset_type=raw.get("type"),
                name=raw.get("name"),
                raw_clause=str(raw.get("note") or ""),
            )

        raw_type = raw.get("type") if raw.get("type") in {"stock", "fund"} else None
        raw_code = str(raw.get("code")).strip() if raw.get("code") else None
        raw_name = str(raw.get("name")).strip() if raw.get("name") else None
        amt = _safe_float(raw.get("holding_amount"))
        yld = _safe_float(raw.get("yield_rate"))
        shares = _safe_float(raw.get("shares"))
        cost = _safe_float(raw.get("cost_price"))
        buy_date = _safe_date(raw.get("buy_date"))
        conf = float(raw.get("confidence") or 0.9)
        note = str(raw.get("note") or "").strip()

        if existing is not None:
            seen_existing_ids.add(existing.id)
            before = _holding_snapshot(existing)

            if intent == "delete":
                items.append(HoldingDiffItem(
                    item_id=f"op-{idx}",
                    action="delete",
                    holding_id=existing.id,
                    type=existing.type,
                    code=existing.code,
                    name=existing.name,
                    holding_amount=existing.holding_amount,
                    yield_rate=existing.yield_rate,
                    shares=existing.shares,
                    cost_price=existing.cost_price,
                    buy_date=str(existing.buy_date) if existing.buy_date else None,
                    before=before,
                    changes=["清仓并移除该持仓"],
                    reason=note or "根据指令清仓删除",
                    confidence=conf,
                    selected=True,
                ))
                continue

            new_name = raw_name or existing.name
            new_amt = existing.holding_amount
            new_yld = existing.yield_rate
            new_shares = existing.shares
            new_cost = existing.cost_price
            new_date = str(existing.buy_date) if existing.buy_date else None
            reason = note

            if intent == "add_delta":
                if existing.type == "stock":
                    if shares is None or shares <= 0:
                        unmatched.append(f"股票 {existing.name or existing.code} 加仓缺少有效股数：{note}")
                        continue
                    old_sh = existing.shares or 0.0
                    new_shares = round(old_sh + shares, 4)
                    if cost is not None and cost > 0:
                        if old_sh > 0 and existing.cost_price is not None and existing.cost_price > 0:
                            new_cost = round((old_sh * existing.cost_price + shares * cost) / new_shares, 4)
                            reason = f"加仓 {shares:g} 股 @ {cost:.2f}，加权成本 {existing.cost_price:.2f} → {new_cost:.2f}"
                        else:
                            new_cost = cost
                            reason = f"加仓 {shares:g} 股 @ {cost:.2f}"
                    else:
                        reason = f"加仓 {shares:g} 股（保持原成本价）"
                else:
                    if amt is None or amt <= 0:
                        unmatched.append(f"基金 {existing.name or existing.code} 加仓缺少有效金额：{note}")
                        continue
                    old_amt = existing.holding_amount or 0.0
                    new_amt = round(old_amt + amt, 2)
                    if yld is not None:
                        new_yld = yld
                    reason = f"申购/加仓 ¥{amt:.2f}，持有金额 ¥{old_amt:.2f} → ¥{new_amt:.2f}"
            elif intent == "reduce_delta":
                if existing.type == "stock":
                    if shares is None or shares <= 0:
                        unmatched.append(f"股票 {existing.name or existing.code} 减仓缺少有效股数：{note}")
                        continue
                    old_sh = existing.shares or 0.0
                    rem = round(old_sh - shares, 4)
                    if rem <= 1e-4:
                        items.append(HoldingDiffItem(
                            item_id=f"op-{idx}",
                            action="delete",
                            holding_id=existing.id,
                            type=existing.type,
                            code=existing.code,
                            name=existing.name,
                            shares=0.0,
                            cost_price=existing.cost_price,
                            before=before,
                            changes=[f"股数 {old_sh:g} → 0（触发清仓删除）"],
                            reason=f"减仓 {shares:g} 股后剩余为 0，转为清仓",
                            confidence=conf,
                            selected=True,
                        ))
                        continue
                    new_shares = rem
                    reason = f"减仓 {shares:g} 股，剩余 {new_shares:g} 股"
                else:
                    if amt is None or amt <= 0:
                        unmatched.append(f"基金 {existing.name or existing.code} 赎回缺少有效金额：{note}")
                        continue
                    old_amt = existing.holding_amount or 0.0
                    rem = round(old_amt - amt, 2)
                    if rem <= 0.01:
                        items.append(HoldingDiffItem(
                            item_id=f"op-{idx}",
                            action="delete",
                            holding_id=existing.id,
                            type=existing.type,
                            code=existing.code,
                            name=existing.name,
                            holding_amount=0.0,
                            yield_rate=existing.yield_rate,
                            before=before,
                            changes=[f"金额 ¥{old_amt:.2f} → ¥0（触发清仓删除）"],
                            reason=f"赎回 ¥{amt:.2f} 后剩余为 0，转为清仓",
                            confidence=conf,
                            selected=True,
                        ))
                        continue
                    new_amt = rem
                    if yld is not None:
                        new_yld = yld
                    reason = f"赎回/减仓 ¥{amt:.2f}，持有金额 ¥{old_amt:.2f} → ¥{new_amt:.2f}"
            else:
                # intent == "set"
                if amt is not None:
                    new_amt = round(amt, 2)
                if yld is not None:
                    new_yld = round(yld, 4)
                if shares is not None:
                    new_shares = round(shares, 4)
                if cost is not None:
                    new_cost = round(cost, 4)
                if buy_date is not None:
                    new_date = buy_date

            changes: list[str] = []
            if existing.type == "fund":
                if not _numbers_equal(existing.holding_amount, new_amt):
                    changes.append(f"金额 {_fmt_num(existing.holding_amount)} → {_fmt_num(new_amt)}")
                if not _numbers_equal(existing.yield_rate, new_yld):
                    changes.append(f"收益率 {_fmt_num(existing.yield_rate, '%')} → {_fmt_num(new_yld, '%')}")
            else:
                if not _numbers_equal(existing.shares, new_shares):
                    changes.append(f"股数 {_fmt_num(existing.shares)} → {_fmt_num(new_shares)}")
                if not _numbers_equal(existing.cost_price, new_cost):
                    changes.append(f"成本价 {_fmt_num(existing.cost_price)} → {_fmt_num(new_cost)}")
                if new_date != before["buy_date"]:
                    changes.append(f"买入日 {before['buy_date'] or '—'} → {new_date or '—'}")

            action = "update" if changes else "noop"
            items.append(HoldingDiffItem(
                item_id=f"op-{idx}",
                action=action,
                holding_id=existing.id,
                type=existing.type,
                code=existing.code,
                name=existing.name or new_name,
                holding_amount=new_amt,
                yield_rate=new_yld,
                shares=new_shares,
                cost_price=new_cost,
                buy_date=new_date,
                before=before,
                changes=changes or ["数据一致，无变动"],
                reason=reason or ("更新已有持仓" if action == "update" else "与当前账本一致"),
                confidence=conf,
                selected=action == "update",
            ))
        else:
            # New asset (not in existing holdings)
            if intent in {"delete", "reduce_delta"}:
                unmatched.append(f"当前持仓中未找到待删除/减仓标的：{raw_name or raw_code or note}")
                continue
            resolved_type, resolved_code, resolved_name = await _resolve_unknown_asset(raw_type, raw_code, raw_name)
            if not resolved_type or not resolved_code:
                unmatched.append(f"无法确定标的官方代码，请补充 6 位代码：{raw_name or raw_code or note}")
                continue
            # Double-check if resolved code actually matches an existing holding!
            rematched = _match_existing_holding(holdings, code=resolved_code, asset_type=resolved_type)
            if rematched is not None:
                seen_existing_ids.add(rematched.id)
                before = _holding_snapshot(rematched)
                new_amt = round(amt, 2) if amt is not None else rematched.holding_amount
                new_yld = round(yld, 4) if yld is not None else rematched.yield_rate
                new_shares = round(shares, 4) if shares is not None else rematched.shares
                new_cost = round(cost, 4) if cost is not None else rematched.cost_price
                new_date = buy_date or (str(rematched.buy_date) if rematched.buy_date else None)
                changes = []
                if rematched.type == "fund":
                    if not _numbers_equal(rematched.holding_amount, new_amt):
                        changes.append(f"金额 {_fmt_num(rematched.holding_amount)} → {_fmt_num(new_amt)}")
                    if not _numbers_equal(rematched.yield_rate, new_yld):
                        changes.append(f"收益率 {_fmt_num(rematched.yield_rate, '%')} → {_fmt_num(new_yld, '%')}")
                else:
                    if not _numbers_equal(rematched.shares, new_shares):
                        changes.append(f"股数 {_fmt_num(rematched.shares)} → {_fmt_num(new_shares)}")
                    if not _numbers_equal(rematched.cost_price, new_cost):
                        changes.append(f"成本价 {_fmt_num(rematched.cost_price)} → {_fmt_num(new_cost)}")
                action = "update" if changes else "noop"
                items.append(HoldingDiffItem(
                    item_id=f"op-{idx}",
                    action=action,
                    holding_id=rematched.id,
                    type=rematched.type,
                    code=rematched.code,
                    name=rematched.name or resolved_name,
                    holding_amount=new_amt,
                    yield_rate=new_yld,
                    shares=new_shares,
                    cost_price=new_cost,
                    buy_date=new_date,
                    before=before,
                    changes=changes or ["数据一致，无变动"],
                    reason=note or "通过名称检索匹配到已有持仓",
                    confidence=conf,
                    selected=action == "update",
                ))
                continue

            create_changes = (
                [f"新增基金 金额 {_fmt_num(amt)}，收益率 {_fmt_num(yld, '%')}"]
                if resolved_type == "fund"
                else [f"新增股票 股数 {_fmt_num(shares)}，成本价 {_fmt_num(cost)}"]
            )
            items.append(HoldingDiffItem(
                item_id=f"op-{idx}",
                action="create",
                holding_id=None,
                type=resolved_type,
                code=resolved_code,
                name=resolved_name or resolved_code,
                holding_amount=round(amt, 2) if amt is not None else None,
                yield_rate=round(yld, 4) if yld is not None else None,
                shares=round(shares, 4) if shares is not None else None,
                cost_price=round(cost, 4) if cost is not None else None,
                buy_date=buy_date,
                before=None,
                changes=create_changes,
                reason=note or "识别为新增持仓",
                confidence=conf,
                selected=True,
            ))

    # Full snapshot reconciliation: flag holdings absent from snapshot as opt-in delete candidates
    if req.reconcile_mode == "full_snapshot" and seen_existing_ids:
        for h in holdings:
            if h.id in seen_existing_ids:
                continue
            items.append(HoldingDiffItem(
                item_id=f"missing-{h.id}",
                action="delete",
                holding_id=h.id,
                type=h.type,
                code=h.code,
                name=h.name,
                holding_amount=h.holding_amount,
                yield_rate=h.yield_rate,
                shares=h.shares,
                cost_price=h.cost_price,
                buy_date=str(h.buy_date) if h.buy_date else None,
                before=_holding_snapshot(h),
                changes=["未出现在本次全量快照中（默认不勾选）"],
                reason="全量对账模式下未识别到此持仓，如确认已清仓请手动勾选",
                confidence=0.7,
                selected=False,
            ))
        if any(it.item_id.startswith("missing-") for it in items):
            warnings.append("全量快照对账检测到部分原有持仓未出现在本次输入中，为防误删已默认取消勾选，请核对后再决定是否删除。")

    summary = {
        "create": sum(1 for i in items if i.action == "create"),
        "update": sum(1 for i in items if i.action == "update"),
        "delete": sum(1 for i in items if i.action == "delete"),
        "noop": sum(1 for i in items if i.action == "noop"),
    }
    return ReconcilePreviewResponse(
        parser_used=parser_used,
        reconcile_mode=req.reconcile_mode,
        summary=summary,
        items=items,
        warnings=warnings,
        unmatched=unmatched,
    )
