"""Deterministic Chinese instruction & delimited table parser for portfolio reconciliation."""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import datetime
from typing import Any

from shared.assets.codes import normalize_fund_code, normalize_stock_code

_CODE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:sh|sz|bj)\d{6}|\d{6}(?:\.(?:sh|sz|bj|of))?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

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
    if any(sep in first for sep in (",", "|", "\t")) and any(
        k in first for k in ("code", "代码", "持有金额", "股数", "成本")
    ):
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
        if not (
            out.get("code")
            and num_text == re.sub(r"\D", "", out["code"])
            and "元" not in matched_str
            and "金额" not in matched_str
            and "市值" not in matched_str
        ):
            if "股" not in matched_str and not re.search(r"(?:成本|均价|价格|单价)", matched_str):
                out["holding_amount"] = _safe_float(num_text)
    if "holding_amount" not in out:
        m_yuan = re.search(r"(?<![成本价格均单@])(\d+(?:,\d{3})*(?:\.\d+)?)(万)?\s*元", clause)
        if m_yuan:
            # Make sure this isn't immediately after cost_price label
            prefix = clause[max(0, m_yuan.start() - 5) : m_yuan.start()]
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
        *_DELETE_KEYWORDS,
        *_ADD_KEYWORDS,
        *_REDUCE_KEYWORDS,
        *_SET_KEYWORDS,
        "持有金额",
        "持仓金额",
        "金额",
        "市值",
        "收益率",
        "盈亏率",
        "收益",
        "股数",
        "成本价",
        "成本",
        "均价",
        "价格",
        "买入价",
        "买入",
        "把",
        "将",
        "的",
        "为",
        "到",
        "成",
        "股票",
        "基金",
    ):
        stripped = stripped.replace(kw, " ")
    name_tokens = [
        tok.strip(" ，,、:：()（）")
        for tok in re.split(r"[\s,，:：]+", stripped)
        if len(tok.strip(" ，,、:：")) >= 2
    ]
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
            if existing is not None and not any(
                kw in clause for kw in ("改为", "改成", "设为", "总共", "现有", "新增", "建仓")
            ):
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
        elif fields.get("shares") is not None or fields.get("cost_price") is not None or any(
            k in low for k in ("股票", "a股", "股数", "成本价")
        ):
            inferred_type = "stock"
        elif fields.get("holding_amount") is not None or fields.get("yield_rate") is not None or any(
            k in low for k in _FUND_HINTS
        ):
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
