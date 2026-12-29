"""Atomic portfolio reconciliation apply service and daily health/market checkup engine."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from math import isfinite
from typing import Any

logger = logging.getLogger(__name__)

from sqlalchemy import select
from sqlalchemy.orm import Session

from database import check_database, workspace_session
from features.automation.parser import build_reconcile_preview
from features.automation.schemas import (
    CheckupItem,
    CheckupSuggestion,
    DailyCheckupResponse,
    ReconcileApplyRequest,
    ReconcileApplyResponse,
    ReconcilePreviewRequest,
    ReconcilePreviewResponse,
)
from features.portfolio import repository as portfolio_repo
from features.portfolio.service import _parse_date_str, list_holdings
from features.portfolio.valuation import CHINA_TIME
from integrations.market.client import fetch_market_indices
from models import Holding, Transaction, WatchItem
from shared.assets.codes import classify_asset_code
from shared.assets.persistence import lock_asset, require_code, write_assets
from shared.assets.types import AssetType
from shared.errors import ApplicationError


async def preview_reconcile(req: ReconcilePreviewRequest) -> ReconcilePreviewResponse:
    holdings = await portfolio_repo.snapshot()
    return await build_reconcile_preview(req, holdings)


def _check_finite(value: float | None, label: str) -> float | None:
    if value is None:
        return None
    if not isfinite(value):
        raise ApplicationError(422, f"{label} 必须是有效数值。")
    return value


def apply_reconcile(req: ReconcileApplyRequest, db: Session) -> ReconcileApplyResponse:
    """Atomically apply user-confirmed create/update/delete portfolio operations."""
    normalized_ops: list[dict[str, Any]] = []
    for idx, op in enumerate(req.operations, start=1):
        asset_type = AssetType(op.type)
        code = require_code(asset_type, op.code, detail=f"第 {idx} 项资产代码无效：{op.code}")
        buy_date = _parse_date_str(op.buy_date) if op.buy_date else None
        if op.buy_date and buy_date is None:
            raise ApplicationError(422, f"第 {idx} 项买入日期格式无效：{op.buy_date}")
        normalized_ops.append({
            "action": op.action,
            "holding_id": op.holding_id,
            "type": asset_type,
            "code": code,
            "name": (op.name or "").strip() or None,
            "holding_amount": _check_finite(op.holding_amount, "持有金额"),
            "yield_rate": _check_finite(op.yield_rate, "收益率"),
            "shares": _check_finite(op.shares, "股数"),
            "cost_price": _check_finite(op.cost_price, "成本价"),
            "buy_date": buy_date,
        })

    created = 0
    updated = 0
    deleted = 0

    with write_assets(db, "holdings", 409, "批量同步持仓发生冲突，整批操作已回滚。"):
        for kind, code in sorted({(item["type"], item["code"]) for item in normalized_ops}):
            lock_asset(db, kind, code)

        for item in normalized_ops:
            action = item["action"]
            existing = None
            if item["holding_id"] is not None:
                existing = portfolio_repo.get(db, item["holding_id"], lock=True)
            if existing is None:
                existing = portfolio_repo.find(db, item["type"], item["code"], lock=True)

            if action == "delete":
                if existing is not None:
                    portfolio_repo.remove(db, existing)
                    deleted += 1
                continue

            if action == "create":
                if existing is not None:
                    # Idempotent upsert if the user created the asset in another tab concurrently
                    for field in ("name", "holding_amount", "yield_rate", "shares", "cost_price", "buy_date"):
                        if item[field] is not None:
                            setattr(existing, field, item[field])
                    updated += 1
                else:
                    portfolio_repo.add(db, {
                        "type": item["type"].value,
                        "code": item["code"],
                        "name": item["name"] or item["code"],
                        "holding_amount": item["holding_amount"],
                        "yield_rate": item["yield_rate"],
                        "shares": item["shares"],
                        "cost_price": item["cost_price"],
                        "buy_date": item["buy_date"],
                    })
                    created += 1
                continue

            if action == "update":
                if existing is None:
                    raise ApplicationError(404, f"待更新持仓不存在：{item['code']}")
                for field in ("name", "holding_amount", "yield_rate", "shares", "cost_price", "buy_date"):
                    if item[field] is not None:
                        setattr(existing, field, item[field])
                updated += 1

    total = len(portfolio_repo.all_holdings(db))
    return ReconcileApplyResponse(created=created, updated=updated, deleted=deleted, total_holdings=total)


def _audit_workspace_ledger() -> dict[str, Any]:
    """Run lightweight ledger integrity audit across holdings, transactions, and watchlist."""
    issues: list[str] = []
    with workspace_session() as db:
        holdings = db.scalars(select(Holding)).all()
        txs = db.scalars(select(Transaction)).all()
        watch = db.scalars(select(WatchItem)).all()

    seen_holdings: set[tuple[str, str]] = set()
    for h in holdings:
        norm, err = classify_asset_code(h.type, h.code)
        if err:
            issues.append(f"持仓 #{h.id}({h.code}) 代码不规范：{err}")
        elif (h.type, norm) in seen_holdings:
            issues.append(f"持仓存在重复标的：{h.type}:{norm}")
        else:
            seen_holdings.add((h.type, norm))
        if h.type == "stock" and (h.shares is None or h.shares <= 0):
            issues.append(f"股票 {h.name or h.code} 股数为 0 或缺失")
        if h.type == "fund" and (h.holding_amount is None or h.holding_amount < 0):
            issues.append(f"基金 {h.name or h.code} 持有金额缺失或为负")

    for tx in txs:
        _, err = classify_asset_code(tx.type, tx.code)
        if err:
            issues.append(f"交易流水 #{tx.id}({tx.code}) 代码不规范：{err}")
    for w in watch:
        _, err = classify_asset_code(w.type, w.code)
        if err:
            issues.append(f"自选 #{w.id}({w.code}) 代码不规范：{err}")

    return {
        "holdings_count": len(holdings),
        "transactions_count": len(txs),
        "watchlist_count": len(watch),
        "issues": issues,
    }


async def run_daily_checkup() -> DailyCheckupResponse:
    """Execute end-to-end daily checkup: DB, market indices, portfolio quotes, ledger audit, and suggestions."""
    now_cn = datetime.now(CHINA_TIME)
    checks: list[CheckupItem] = []
    suggestions: list[CheckupSuggestion] = []
    score = 100

    # 1. Database check
    t0 = time.perf_counter()
    db_ok = await asyncio.to_thread(check_database)
    db_ms = int((time.perf_counter() - t0) * 1000)
    checks.append(CheckupItem(
        key="database",
        title="数据库与持久化连通性",
        status="pass" if db_ok else "fail",
        detail="工作台存储连接正常" if db_ok else "数据库连接异常",
        latency_ms=db_ms,
    ))
    if not db_ok:
        score -= 40
        suggestions.append(CheckupSuggestion(
            severity="high",
            category="bug",
            title="数据库连接不可用",
            detail="后端数据库健康探针返回失败，可能导致持仓读取与保存异常。",
            action_hint="检查 Firestore / PostgreSQL 连通性与服务日志。",
        ))

    # 2. Market indices live probe
    t1 = time.perf_counter()
    indices_ok = 0
    indices_total = 4
    try:
        indices = await fetch_market_indices()
        indices_total = len(indices) or 4
        indices_ok = sum(1 for item in indices if item.get("price") is not None)
    except Exception as exc:
        indices = []
        logger.warning("Market indices checkup failed: %s", exc)
    idx_ms = int((time.perf_counter() - t1) * 1000)
    if indices_ok == indices_total and indices_ok > 0:
        idx_status = "pass"
        idx_detail = f"四大核心指数行情正常（{indices_ok}/{indices_total}），耗时 {idx_ms} ms"
    elif indices_ok > 0:
        idx_status = "warn"
        idx_detail = f"部分指数行情缺失（{indices_ok}/{indices_total}）"
        score -= 10
        suggestions.append(CheckupSuggestion(
            severity="medium",
            category="data",
            title="部分大盘指数报价缺失",
            detail=idx_detail,
            action_hint="检查上游腾讯行情源或稍后重新刷新。",
        ))
    else:
        idx_status = "fail"
        idx_detail = "大盘指数行情接口全部无报价"
        score -= 20
        suggestions.append(CheckupSuggestion(
            severity="high",
            category="bug",
            title="大盘指数行情获取失败",
            detail="无法从行情源拉取上证/深证/创业板/沪深300实时报价。",
            action_hint="排查云端出网策略或上游行情接口变更。",
        ))
    checks.append(CheckupItem(
        key="market_indices",
        title="A股核心指数行情源",
        status=idx_status,
        detail=idx_detail,
        latency_ms=idx_ms,
    ))

    # 3. Portfolio live quotes & valuation check
    t2 = time.perf_counter()
    portfolio_data = await list_holdings()
    val_ms = int((time.perf_counter() - t2) * 1000)
    rows = portfolio_data.get("holdings") or []
    summary = portfolio_data.get("summary") or {}
    stocks = [r for r in rows if r.get("type") == "stock"]
    funds = [r for r in rows if r.get("type") == "fund"]
    valued = [r for r in rows if r.get("valuation_status") == "available"]
    unvalued = [r for r in rows if r.get("valuation_status") != "available"]

    # Check stale fund NAV dates (> 5 calendar days old)
    stale_cutoff = (now_cn.date() - timedelta(days=5)).isoformat()
    stale_funds = [
        r for r in funds
        if r.get("fund_nav_date") and str(r.get("fund_nav_date"))[:10] < stale_cutoff
    ]
    missing_fund_period = [r for r in funds if "fund_period_evidence" in (r.get("missing_fields") or [])]

    if not rows:
        checks.append(CheckupItem(
            key="portfolio_quotes",
            title="持仓行情刷新与估值覆盖",
            status="warn",
            detail="当前工作台暂无持仓记录",
            latency_ms=val_ms,
        ))
    elif not unvalued and not stale_funds:
        checks.append(CheckupItem(
            key="portfolio_quotes",
            title="持仓行情刷新与估值覆盖",
            status="pass",
            detail=f"全部 {len(rows)} 只持仓（{len(stocks)} 股 / {len(funds)} 基）行情与估值完整",
            latency_ms=val_ms,
        ))
    else:
        status = "fail" if len(unvalued) > max(1, len(rows) // 2) else "warn"
        score -= 15 if status == "fail" else 8
        parts = [f"可估值 {len(valued)}/{len(rows)}"]
        if unvalued:
            parts.append(f"{len(unvalued)} 只暂缺实时行情")
        if stale_funds:
            parts.append(f"{len(stale_funds)} 只基金净值超过 5 天未更新")
        checks.append(CheckupItem(
            key="portfolio_quotes",
            title="持仓行情刷新与估值覆盖",
            status=status,
            detail="，".join(parts),
            latency_ms=val_ms,
        ))
        if unvalued:
            names = "、".join(r.get("name") or r.get("code") for r in unvalued[:5])
            suggestions.append(CheckupSuggestion(
                severity="high" if status == "fail" else "medium",
                category="data",
                title=f"{len(unvalued)} 只持仓暂缺有效行情",
                detail=f"涉及标的：{names}。可能导致总资产与盈亏统计不完整。",
                action_hint="检查标的代码是否停牌/退市，或排查行情采集源解析逻辑。",
            ))
        if stale_funds:
            names = "、".join(f"{r.get('name') or r.get('code')}({r.get('fund_nav_date')})" for r in stale_funds[:4])
            suggestions.append(CheckupSuggestion(
                severity="low",
                category="data",
                title=f"{len(stale_funds)} 只基金净值日期偏旧",
                detail=f"QDII 或延迟披露基金常见该现象：{names}。",
                action_hint="若为普通 A 股基金超过 3 个交易日未更新，建议核查天天基金/腾讯基金抓取源。",
            ))

    if val_ms > 5000:
        score -= 5
        suggestions.append(CheckupSuggestion(
            severity="low",
            category="optimization",
            title=f"持仓估值全量拉取耗时偏高（{val_ms} ms）",
            detail="当前单次刷新持仓行情超过 5 秒，云端直连上游行情源可能存在串行或超时重试。",
            action_hint="建议增大行情并发缓存或将常用基金净值接入独立行情缓存。",
        ))

    if missing_fund_period:
        suggestions.append(CheckupSuggestion(
            severity="low",
            category="optimization",
            title=f"{len(missing_fund_period)} 只基金缺少净值期间确认记录",
            detail="缺少期间申赎确认依据时，基金当日涨跌收益会显示「暂缺」，但不影响总资产与累计盈亏核算。",
            action_hint="如需查看基金逐日收益，可在「持仓总览」中点击基金卡片补充期间确认。",
        ))

    # 4. Ledger audit check
    t3 = time.perf_counter()
    audit = await asyncio.to_thread(_audit_workspace_ledger)
    audit_ms = int((time.perf_counter() - t3) * 1000)
    ledger_issues = audit["issues"]
    checks.append(CheckupItem(
        key="ledger_audit",
        title="账本代码规范与约束审计",
        status="pass" if not ledger_issues else "warn",
        detail="全部持仓/流水/自选代码与数值校验通过" if not ledger_issues else f"发现 {len(ledger_issues)} 项账本数据异常",
        latency_ms=audit_ms,
    ))
    if ledger_issues:
        score -= min(20, 5 * len(ledger_issues))
        suggestions.append(CheckupSuggestion(
            severity="medium",
            category="bug",
            title=f"账本审计发现 {len(ledger_issues)} 项数据异常",
            detail="；".join(ledger_issues[:5]),
            action_hint="使用「智能同步」修正或清理异常持仓记录。",
        ))

    # 5. Concentration & tiny-position risk check
    total_assets = summary.get("total_assets") or 0.0
    if total_assets > 0 and rows:
        concentrated = [r for r in rows if (r.get("value") or 0) / total_assets > 0.25]
        tiny = [r for r in rows if 0 < (r.get("value") or 0) < 10.0]
        risk_notes = []
        if concentrated:
            top_str = "、".join(
                f"{r.get('name') or r.get('code')}({(r.get('value') or 0) / total_assets * 100:.1f}%)"
                for r in concentrated[:3]
            )
            risk_notes.append(f"单一重仓超 25%：{top_str}")
            suggestions.append(CheckupSuggestion(
                severity="low",
                category="risk",
                title="单一标的仓位集中度较高",
                detail=f"{top_str} 占总资产超过 25%。",
                action_hint="定期关注行业分散度与单标的回撤风险。",
            ))
        if tiny:
            tiny_str = "、".join(f"{r.get('name') or r.get('code')}(¥{r.get('value'):.2f})" for r in tiny[:3])
            risk_notes.append(f"存在 {len(tiny)} 只残余碎仓：{tiny_str}")
            suggestions.append(CheckupSuggestion(
                severity="low",
                category="optimization",
                title=f"存在 {len(tiny)} 只极小额残余持仓（< ¥10）",
                detail=f"标的：{tiny_str}。可能是赎回后的尾差份额。",
                action_hint="如实际已清仓，可在「智能同步」输入「清仓 <代码>」一键移除。",
            ))
        checks.append(CheckupItem(
            key="portfolio_structure",
            title="仓位结构与碎仓巡检",
            status="warn" if risk_notes else "pass",
            detail="；".join(risk_notes) if risk_notes else "仓位分布均衡，无明显碎仓或异常集中",
        ))

    score = max(0, min(100, score))
    if any(c.status == "fail" for c in checks):
        overall = "error"
    elif any(c.status == "warn" for c in checks):
        overall = "warning"
    else:
        overall = "healthy"

    return DailyCheckupResponse(
        checked_at=now_cn.isoformat(timespec="seconds"),
        overall_status=overall,
        score=score,
        summary={
            "total_holdings": len(rows),
            "stocks": len(stocks),
            "funds": len(funds),
            "valued_count": len(valued),
            "unvalued_count": len(unvalued),
            "stale_funds": len(stale_funds),
            "ledger_issues": len(ledger_issues),
            "market_indices_ok": indices_ok,
            "market_indices_total": indices_total,
            "total_assets": summary.get("total_assets"),
            "total_profit": summary.get("total_profit"),
            "quote_refresh_ms": val_ms,
        },
        checks=checks,
        suggestions=suggestions,
    )
