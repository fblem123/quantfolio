"""Dedicated RAG Knowledge Base APIs: multi-format upload, chunk inspection, hybrid search, and grounded Q&A."""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from features.assistant import knowledge, knowledge_repository as repository
from features.assistant.api import owner_dependency
from features.assistant.extractors import MAX_UPLOAD_BYTES, extract_uploaded_document
from features.assistant.rag_engine import (
    RagModelConfig,
    ask_rag,
    hybrid_search,
    list_document_chunks,
    list_documents_with_stats,
)
from features.portfolio.service import list_holdings
from features.portfolio.valuation import CHINA_TIME

router = APIRouter(
    prefix="/api/rag",
    tags=["rag"],
    dependencies=[Depends(owner_dependency)],
)


class RagSearchRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    top_k: int = Field(default=6, ge=1, le=20)
    document_id: Optional[str] = None
    model: Optional[RagModelConfig] = None


class RagAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=12)
    document_id: Optional[str] = None
    include_portfolio: bool = False
    model: Optional[RagModelConfig] = None


@router.get("/documents")
async def rag_list_documents(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(list_documents_with_stats)


@router.get("/documents/{document_id}/chunks")
async def rag_document_chunks(document_id: UUID, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(list_document_chunks, str(document_id))


@router.post("/upload", status_code=201)
async def rag_upload_document(
    response: Response,
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
):
    response.headers["Cache-Control"] = "no-store"
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "上传文件不能超过 8 MiB。")

    orig_name = file.filename or "untitled.txt"
    stored_filename, content, warnings = await run_in_threadpool(extract_uploaded_document, orig_name, raw)

    clean_title = (title or "").strip()
    if not clean_title:
        clean_title = orig_name.rsplit(".", 1)[0].strip() if "." in orig_name else orig_name.strip()
    clean_title = (clean_title or "未命名资料")[:160]

    try:
        saved = await run_in_threadpool(knowledge.save_document, clean_title, stored_filename, content)
    except repository.DuplicateDocument:
        raise HTTPException(409, "该文档内容已存在于知识库中（内容哈希相同）。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None

    chunks = await run_in_threadpool(list_document_chunks, saved["id"])
    return {
        "document": {
            **saved,
            "char_count": len(content),
            "chunk_count": len(chunks),
        },
        "warnings": warnings,
    }


@router.post("/archive-portfolio", status_code=201)
async def rag_archive_portfolio(response: Response):
    """Snapshot the live portfolio holdings and valuation into the RAG knowledge base as a Markdown document."""
    response.headers["Cache-Control"] = "no-store"
    now_cn = datetime.now(CHINA_TIME)
    data = await list_holdings()
    rows = data.get("holdings") or []
    summary = data.get("summary") or {}
    if not rows:
        raise HTTPException(422, "当前持仓为空，无法归档持仓快照。")

    total_assets = summary.get("total_assets") or 0.0
    total_profit = summary.get("total_profit") or 0.0
    total_rate = summary.get("total_profit_rate")

    lines = [
        f"# 持仓组合快照（{now_cn.strftime('%Y-%m-%d %H:%M')} 北京时间）",
        "",
        "## 组合总览",
        f"- 持仓总数：{len(rows)} 只",
        f"- 估值总资产：¥{total_assets:,.2f}",
        f"- 持有累计盈亏：¥{total_profit:+,.2f}" + (f"（{total_rate:+.2f}%）" if total_rate is not None else ""),
        "",
        "## 持仓明细与权重",
        "| 类型 | 代码 | 名称 | 估值金额(元) | 仓位占比 | 累计收益率 | 备注 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    sorted_rows = sorted(rows, key=lambda r: -(r.get("value") or r.get("holding_amount") or 0.0))
    for r in sorted_rows:
        val = r.get("value") or r.get("holding_amount") or 0.0
        weight = f"{val / total_assets * 100:.2f}%" if total_assets > 0 else "—"
        pr = r.get("profit_rate")
        pr_str = f"{pr:+.2f}%" if pr is not None else "—"
        if r.get("type") == "stock":
            note = f"{r.get('shares')}股 @ 成本 {r.get('cost_price')}"
            kind = "股票"
        else:
            note = f"净值日 {r.get('fund_nav_date') or '—'}"
            kind = "基金"
        lines.append(
            f"| {kind} | {r.get('code')} | {r.get('name') or r.get('code')} | {val:,.2f} | {weight} | {pr_str} | {note} |"
        )

    content = "\n".join(lines)
    ts_label = now_cn.strftime("%Y-%m-%d %H:%M")
    title = f"持仓组合快照 {ts_label}"
    filename = f"portfolio-snapshot-{now_cn.strftime('%Y%m%d-%H%M%S')}.md"
    try:
        saved = await run_in_threadpool(knowledge.save_document, title, filename, content)
    except repository.DuplicateDocument:
        raise HTTPException(409, "当前持仓快照内容与知识库中已有快照完全一致，无需重复归档。") from None

    chunks = await run_in_threadpool(list_document_chunks, saved["id"])
    return {
        "document": {
            **saved,
            "char_count": len(content),
            "chunk_count": len(chunks),
        }
    }


@router.post("/search")
async def rag_search(body: RagSearchRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await hybrid_search(
        body.question,
        top_k=body.top_k,
        document_id=body.document_id,
        model_cfg=body.model,
    )


@router.post("/ask")
async def rag_ask(request: Request, body: RagAskRequest, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await ask_rag(
        body.question,
        top_k=body.top_k,
        document_id=body.document_id,
        include_portfolio=body.include_portfolio,
        model_cfg=body.model,
        server_model=getattr(request.app.state, "assistant_model", None),
    )
