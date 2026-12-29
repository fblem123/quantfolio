"""Regression tests for smart portfolio reconciliation, SSRF guard, atomic apply, and daily checkup."""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("FIREBASE_AUTH_MODE", "false")
os.environ.setdefault("WORKSPACE_ISOLATION", "false")

TMP_DB = Path(tempfile.mkdtemp(prefix="qf_auto_reg_")) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TMP_DB}"

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database
from database import Base, SessionLocal, engine, init_db
from features.automation import parser as auto_parser
from features.automation import service as auto_service
from features.automation.schemas import ReconcileApplyOperation, ReconcileApplyRequest, ReconcilePreviewRequest
from models import Holding
from shared.errors import ApplicationError


def seed_holdings():
    database._DEFAULT_DATA_DIR = str(TMP_DB.parent)
    init_db()
    with SessionLocal() as db:
        db.add_all([
            Holding(id=1, type="fund", code="011144", name="华安汇宏精选混合A", holding_amount=5245.78, yield_rate=-22.41),
            Holding(id=2, type="fund", code="009505", name="富国上海金ETF联接C", holding_amount=0.26, yield_rate=-23.53),
            Holding(id=3, type="stock", code="sh600036", name="招商银行", shares=100.0, cost_price=42.45),
        ])
        db.commit()


async def run_tests():
    seed_holdings()

    # 1. SSRF protection rejects private, loopback, and metadata URLs
    for bad_url in (
        "http://api.openai.com/v1/chat/completions",
        "https://127.0.0.1/v1/chat/completions",
        "https://169.254.169.254/computeMetadata/v1/",
        "https://10.0.0.5/v1/chat/completions",
        "https://localhost/v1/chat/completions",
        "https://metadata.google.internal/computeMetadata/v1/",
    ):
        try:
            auto_parser.validate_vision_endpoint(bad_url)
            raise AssertionError(f"Expected SSRF rejection for {bad_url}")
        except ApplicationError as exc:
            assert exc.status_code == 422
    print("[OK] SSRF protection rejected all private/loopback/metadata/non-HTTPS URLs")

    # 2. Chinese natural language preview: add_delta (weighted avg cost), set fund, delete fund, create new stock
    req = ReconcilePreviewRequest(
        instruction=(
            "招商银行加仓 100 股，成本 42.05；\n"
            "华安汇宏精选混合A 持有金额改为 5500 元，收益率 -18.5%；\n"
            "清仓 009505；\n"
            "新增 sh600519 贵州茅台 10 股 成本 1520"
        ),
        reconcile_mode="patch",
    )
    preview = await auto_service.preview_reconcile(req)
    assert preview.parser_used == "rules:chinese_nl", preview.parser_used
    assert preview.summary == {"create": 1, "update": 2, "delete": 1, "noop": 0}, preview.summary

    by_code = {item.code: item for item in preview.items}
    assert by_code["sh600036"].action == "update"
    assert by_code["sh600036"].shares == 200.0
    assert by_code["sh600036"].cost_price == 42.25  # (100*42.45 + 100*42.05) / 200
    assert by_code["011144"].action == "update"
    assert by_code["011144"].holding_amount == 5500.0
    assert by_code["011144"].yield_rate == -18.5
    assert by_code["009505"].action == "delete" and by_code["009505"].selected is True
    assert by_code["sh600519"].action == "create" and by_code["sh600519"].shares == 10.0 and by_code["sh600519"].cost_price == 1520.0
    print("[OK] Chinese NL preview computed weighted cost, fund update, delete, and create accurately")

    # 3. Pasted TSV table + full_snapshot safety (unmentioned holdings flagged delete with selected=False)
    tsv_req = ReconcilePreviewRequest(
        instruction="代码\t名称\t持有金额\t收益率\n011144\t华安汇宏精选混合A\t5600\t-17.2%",
        reconcile_mode="full_snapshot",
    )
    tsv_preview = await auto_service.preview_reconcile(tsv_req)
    assert tsv_preview.parser_used == "rules:table"
    missing_items = [i for i in tsv_preview.items if i.item_id.startswith("missing-")]
    assert len(missing_items) == 2 and all(i.action == "delete" and i.selected is False for i in missing_items)
    print("[OK] TSV table parsing and full_snapshot opt-in delete safety verified")

    # 4. Atomic apply (create + update + delete in one transaction)
    ops = [
        ReconcileApplyOperation(
            action=item.action,
            holding_id=item.holding_id,
            type=item.type,
            code=item.code,
            name=item.name,
            holding_amount=item.holding_amount,
            yield_rate=item.yield_rate,
            shares=item.shares,
            cost_price=item.cost_price,
            buy_date=item.buy_date,
        )
        for item in preview.items
        if item.selected and item.action != "noop"
    ]
    with SessionLocal() as db:
        applied = auto_service.apply_reconcile(ReconcileApplyRequest(operations=ops), db)
    assert applied.created == 1 and applied.updated == 2 and applied.deleted == 1 and applied.total_holdings == 3
    print("[OK] Atomic apply committed create/update/delete cleanly")

    # 5. Atomic rollback when one op in a batch is invalid
    with SessionLocal() as db:
        try:
            auto_service.apply_reconcile(
                ReconcileApplyRequest(operations=[
                    ReconcileApplyOperation(action="create", type="fund", code="015300", name="新基金", holding_amount=1000.0),
                    ReconcileApplyOperation(action="update", holding_id=99999, type="stock", code="sz000001", shares=100.0),
                ]),
                db,
            )
            raise AssertionError("Expected 404 rollback")
        except ApplicationError as exc:
            assert exc.status_code == 404
        codes_after = sorted(h.code for h in db.query(Holding).all())
    assert "015300" not in codes_after and len(codes_after) == 3
    print("[OK] Failed batch operation rolled back atomically")

    # 6. Screenshot without vision config gives clear 422 prompt
    try:
        await auto_service.preview_reconcile(ReconcilePreviewRequest(images=["data:image/png;base64,iVBORw0KGgo="]))
        raise AssertionError("Expected 422 when images uploaded without vision config")
    except ApplicationError as exc:
        assert exc.status_code == 422
    print("[OK] Screenshot without BYOK vision key returns clear 422 guidance")

    # 7. Daily checkup runs with mocked market fetchers (offline deterministic test)
    import features.portfolio.service as portfolio_svc
    orig_indices = auto_service.fetch_market_indices
    orig_stocks = portfolio_svc.fetch_stocks
    orig_funds = portfolio_svc.fetch_funds
    try:
        async def fake_indices():
            return [{"code": c, "name": c, "price": 3200.0} for c in ("sh000001", "sz399001", "sz399006", "sh000300")]
        async def fake_stocks(codes):
            return {c: {"code": c, "price": 43.0, "prev_close": 42.5, "quote_status": "available", "quote_time": "20261228150000"} for c in codes}
        async def fake_funds(codes):
            return {c: {"code": c, "nav": 2.15, "previous_nav": 2.12, "nav_date": "2026-12-28", "previous_nav_date": "2026-12-25", "quote_status": "available"} for c in codes}
        auto_service.fetch_market_indices = fake_indices
        portfolio_svc.fetch_stocks = fake_stocks
        portfolio_svc.fetch_funds = fake_funds
        report = await auto_service.run_daily_checkup()
        assert report.score >= 80, report.model_dump()
        assert report.summary["total_holdings"] == 3
        assert report.summary["ledger_issues"] == 0
        assert any(c.key == "ledger_audit" and c.status == "pass" for c in report.checks)
        print(f"[OK] Daily checkup passed with score={report.score}, checks={len(report.checks)}, suggestions={len(report.suggestions)}")
    finally:
        auto_service.fetch_market_indices = orig_indices
        portfolio_svc.fetch_stocks = orig_stocks
        portfolio_svc.fetch_funds = orig_funds

    print("ALL AUTOMATION REGRESSION TESTS PASSED!")


if __name__ == "__main__":
    asyncio.run(run_tests())
