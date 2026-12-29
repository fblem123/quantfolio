"""API endpoints for smart portfolio reconciliation and daily semi-automated checkups."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from features.automation import service
from features.automation.schemas import (
    DailyCheckupResponse,
    ReconcileApplyRequest,
    ReconcileApplyResponse,
    ReconcilePreviewRequest,
    ReconcilePreviewResponse,
)

router = APIRouter(prefix="/api/automation", tags=["automation"])


@router.post("/portfolio/preview", response_model=ReconcilePreviewResponse)
async def preview_portfolio_reconcile(body: ReconcilePreviewRequest):
    return await service.preview_reconcile(body)


@router.post("/portfolio/apply", response_model=ReconcileApplyResponse)
def apply_portfolio_reconcile(body: ReconcileApplyRequest, db: Session = Depends(get_db)):
    return service.apply_reconcile(body, db)


@router.post("/checkup", response_model=DailyCheckupResponse)
async def run_daily_checkup():
    return await service.run_daily_checkup()
