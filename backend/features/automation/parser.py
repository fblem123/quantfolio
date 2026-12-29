"""Hybrid portfolio parser: zero-key Chinese instruction/table rules + BYOK multimodal Vision LLM."""
from __future__ import annotations

import logging
import re
from typing import Any

from features.automation.schemas import (
    HoldingDiffItem,
    ReconcilePreviewRequest,
    ReconcilePreviewResponse,
)
from features.automation.text_parser import (
    _ADD_KEYWORDS,
    _CODE_TOKEN_RE,
    _DELETE_KEYWORDS,
    _FUND_HINTS,
    _REDUCE_KEYWORDS,
    _SET_KEYWORDS,
    _STOCK_HINTS,
    _clean_name_text,
    _extract_nl_fields,
    _looks_like_delimited_table,
    _match_existing_holding,
    _parse_delimited_table,
    _parse_nl_clauses,
    _safe_date,
    _safe_float,
)
from features.automation.vision_parser import (
    MAX_IMAGE_BYTES,
    _DATA_URL_RE,
    _GEMINI_MODEL_RE,
    _build_vision_prompt,
    _decode_image,
    _extract_json_block,
    _is_forbidden_ip,
    _parse_with_vision_llm,
    validate_vision_endpoint,
)
from integrations.market.client import search_fund, search_stock
from shared.assets.codes import classify_asset_code
from shared.errors import ApplicationError

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_IMAGE_BYTES",
    "validate_vision_endpoint",
    "build_reconcile_preview",
    "_safe_float",
    "_safe_date",
    "_clean_name_text",
    "_is_forbidden_ip",
    "_decode_image",
    "_match_existing_holding",
    "_looks_like_delimited_table",
    "_parse_delimited_table",
    "_extract_nl_fields",
    "_parse_nl_clauses",
    "_extract_json_block",
    "_build_vision_prompt",
    "_parse_with_vision_llm",
    "_resolve_unknown_asset",
    "_holding_snapshot",
    "_fmt_num",
    "_numbers_equal",
    "_CODE_TOKEN_RE",
    "_DATA_URL_RE",
    "_GEMINI_MODEL_RE",
    "_DELETE_KEYWORDS",
    "_ADD_KEYWORDS",
    "_REDUCE_KEYWORDS",
    "_SET_KEYWORDS",
    "_STOCK_HINTS",
    "_FUND_HINTS",
]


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
