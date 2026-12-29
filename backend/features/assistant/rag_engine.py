"""Hybrid BM25 + optional BYOK/local ONNX Vector Semantic RAG retrieval and grounded Q&A engine."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

from sqlalchemy import func, select

from database import workspace_session
from features.assistant.rag_retrieval import (
    FINANCE_SYNONYMS,
    MAX_SCAN_CHUNKS,
    RagModelConfig,
    _CODE_RE,
    _EMBED_CACHE,
    _EMBED_CACHE_LOCK,
    _EMBED_CACHE_MAX,
    _GEMINI_MODEL_RE,
    _bm25_rank,
    _cosine,
    _derive_embeddings_url,
    _expand_query_tokens,
    _fetch_embeddings,
    _load_workspace_chunks,
    _rich_tokens,
    _select_semantic_candidates,
)
from features.assistant.rag_synthesis import (
    RAG_SYSTEM_PROMPT,
    ServerRagSynthesis,
    _build_extractive_answer,
    _build_portfolio_context_text,
    _build_rag_user_prompt,
    _call_byok_llm,
    _extract_citations,
)
from features.portfolio.service import list_holdings
from integrations.model import embeddings as local_embeddings
from models import AssistantChunk, AssistantDocument
from shared.errors import ApplicationError
from shared.generation import GenerationRequest, ModelError

logger = logging.getLogger(__name__)

__all__ = [
    "FINANCE_SYNONYMS",
    "MAX_SCAN_CHUNKS",
    "_EMBED_CACHE",
    "_EMBED_CACHE_LOCK",
    "_EMBED_CACHE_MAX",
    "_CODE_RE",
    "_GEMINI_MODEL_RE",
    "RagModelConfig",
    "ServerRagSynthesis",
    "RAG_SYSTEM_PROMPT",
    "local_embeddings",
    "_rich_tokens",
    "_expand_query_tokens",
    "_load_workspace_chunks",
    "_bm25_rank",
    "_cosine",
    "_derive_embeddings_url",
    "_fetch_embeddings",
    "_select_semantic_candidates",
    "_local_semantic_scores",
    "_call_byok_llm",
    "_build_portfolio_context_text",
    "_build_extractive_answer",
    "hybrid_search",
    "ask_rag",
    "list_documents_with_stats",
    "list_document_chunks",
]


def _local_semantic_scores(question: str, candidate_chunks: list[dict[str, Any]]) -> dict[int, float]:
    """Score bounded candidates in micro-batches of 8 via local ONNX embeddings (safe for 384MiB RAM)."""
    q_vec = local_embeddings.query_vector(question)
    scores: dict[int, float] = {}
    for start in range(0, len(candidate_chunks), 8):
        batch = candidate_chunks[start : start + 8]
        texts = [f"{c['title']}\n{c['heading']}\n{c['content']}" for c in batch]
        vals = local_embeddings.passage_scores(q_vec, texts)
        for ch, val in zip(batch, vals):
            scores[ch["chunk_id"]] = float(val)
    return scores


async def hybrid_search(
    question: str,
    *,
    top_k: int = 6,
    document_id: str | None = None,
    model_cfg: RagModelConfig | None = None,
) -> dict[str, Any]:
    """Run BM25 lexical search + optional BYOK or local ONNX vector semantic RRF fusion."""
    t0 = time.perf_counter()
    chunks = await asyncio.to_thread(_load_workspace_chunks, document_id)
    warnings: list[str] = []
    if not chunks:
        return {
            "strategy": "bm25",
            "total_chunks": 0,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "hits": [],
            "warnings": [],
        }

    bm25_ranked = _bm25_rank(question, chunks)
    max_bm25 = bm25_ranked[0][1] if bm25_ranked else 1.0
    lexical_by_id = {ch["chunk_id"]: (score, matched) for ch, score, matched in bm25_ranked}
    lexical_rank = {ch["chunk_id"]: idx for idx, (ch, _, _) in enumerate(bm25_ranked, start=1)}

    semantic_by_id: dict[int, float] = {}
    semantic_rank: dict[int, int] = {}
    strategy = "bm25"

    if model_cfg is not None and model_cfg.enable_embeddings:
        candidate_chunks = _select_semantic_candidates(chunks, bm25_ranked, limit=80)
        try:
            q_vecs = await _fetch_embeddings(model_cfg, [question], task_type="RETRIEVAL_QUERY")
            c_texts = [f"{c['title']}\n{c['heading']}\n{c['content']}" for c in candidate_chunks]
            c_vecs = await _fetch_embeddings(model_cfg, c_texts, task_type="RETRIEVAL_DOCUMENT")
            q_vec = q_vecs[0]
            sem_pairs = []
            for ch, vec in zip(candidate_chunks, c_vecs):
                sim = _cosine(q_vec, vec)
                semantic_by_id[ch["chunk_id"]] = sim
                if sim >= 0.35:
                    sem_pairs.append((ch["chunk_id"], sim))
            sem_pairs.sort(key=lambda item: -item[1])
            semantic_rank = {cid: idx for idx, (cid, _) in enumerate(sem_pairs, start=1)}
            strategy = "hybrid_bm25_vector"
        except Exception as exc:
            logger.warning("BYOK vector embedding fallback to BM25: %s", type(exc).__name__)
            warnings.append("向量语义检索调用失败（已自动回退为 BM25 关键词混合检索，可检查 Embedding 模型名或接口）。")
    elif model_cfg is None and local_embeddings.enabled():
        candidate_chunks = _select_semantic_candidates(chunks, bm25_ranked, limit=48)
        try:
            semantic_by_id = await asyncio.to_thread(_local_semantic_scores, question, candidate_chunks)
            sem_pairs = [(cid, sim) for cid, sim in semantic_by_id.items() if sim >= 0.42]
            sem_pairs.sort(key=lambda item: -item[1])
            semantic_rank = {cid: idx for idx, (cid, _) in enumerate(sem_pairs, start=1)}
            strategy = "hybrid_bm25_vector"
        except Exception as exc:
            logger.warning("Local ONNX vector embedding fallback to BM25: %s", type(exc).__name__)

    chunks_by_id = {ch["chunk_id"]: ch for ch in chunks}
    candidate_ids = set(lexical_rank.keys()) | set(semantic_rank.keys())

    # Reciprocal Rank Fusion (RRF)
    rrf_k = 20
    fused: list[tuple[int, float]] = []
    for cid in candidate_ids:
        score = 0.0
        if cid in lexical_rank:
            score += 1.0 / (rrf_k + lexical_rank[cid])
        if cid in semantic_rank:
            score += 1.25 / (rrf_k + semantic_rank[cid])
        fused.append((cid, score))

    fused.sort(key=lambda item: (-item[1], item[0]))
    max_fused = fused[0][1] if fused else 1.0

    hits = []
    for rank, (cid, f_score) in enumerate(fused[:top_k], start=1):
        ch = chunks_by_id[cid]
        lex_raw, matched = lexical_by_id.get(cid, (0.0, []))
        lex_norm = round(lex_raw / max_bm25, 4) if max_bm25 > 0 and lex_raw > 0 else 0.0
        sem_val = round(semantic_by_id[cid], 4) if cid in semantic_by_id else None
        hits.append({
            "id": rank,
            "chunk_id": cid,
            "document_id": ch["document_id"],
            "title": ch["title"],
            "filename": ch["filename"],
            "heading": ch["heading"],
            "ordinal": ch["ordinal"],
            "start_line": ch["start_line"],
            "end_line": ch["end_line"],
            "excerpt": ch["content"],
            "lexical_score": lex_norm,
            "semantic_score": sem_val,
            "combined_score": round(f_score / max_fused, 4) if max_fused > 0 else 0.0,
            "matched_terms": matched,
        })

    return {
        "strategy": strategy,
        "total_chunks": len(chunks),
        "latency_ms": int((time.perf_counter() - t0) * 1000),
        "hits": hits,
        "warnings": warnings,
    }


async def ask_rag(
    question: str,
    *,
    top_k: int = 5,
    document_id: str | None = None,
    include_portfolio: bool = False,
    model_cfg: RagModelConfig | None = None,
    server_model: Any = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    search_res = await hybrid_search(
        question, top_k=top_k, document_id=document_id, model_cfg=model_cfg
    )
    hits = search_res["hits"]
    warnings = list(search_res["warnings"])

    portfolio_data = await list_holdings() if include_portfolio else None

    if model_cfg is None and server_model is None:
        answer_text, citations = _build_extractive_answer(question, hits, portfolio_data)
        return {
            "answer": answer_text,
            "citations": citations,
            "hits": hits,
            "mode": "extractive",
            "strategy": search_res["strategy"],
            "portfolio_attached": include_portfolio,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "warnings": warnings,
        }

    if not hits and not include_portfolio:
        return {
            "answer": "知识库中暂未检索到足够依据回答该问题。请先导入相关投研资料，或开启「结合当前持仓联动分析」。",
            "citations": [],
            "hits": [],
            "mode": "llm",
            "strategy": search_res["strategy"],
            "portfolio_attached": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "warnings": warnings,
        }

    full_user_prompt = _build_rag_user_prompt(question, hits, portfolio_data)
    if model_cfg is not None:
        answer_text = await _call_byok_llm(model_cfg, RAG_SYSTEM_PROMPT, full_user_prompt)
    else:
        try:
            synth = await server_model.generate(
                GenerationRequest(
                    RAG_SYSTEM_PROMPT + '\n返回 JSON 对象：{"answer": "你的中文Markdown回答"}。',
                    full_user_prompt,
                    ServerRagSynthesis,
                    "rag_synthesis",
                    900,
                )
            )
            answer_text = synth.answer.strip()
        except (ModelError, Exception) as exc:
            logger.warning("Server LLM RAG synthesis failed, falling back to extractive: %s", type(exc).__name__)
            warnings.append("服务端大模型暂时不可用，已自动回退为零 Key 原文证据摘录模式。")
            answer_text, citations = _build_extractive_answer(question, hits, portfolio_data)
            return {
                "answer": answer_text,
                "citations": citations,
                "hits": hits,
                "mode": "extractive",
                "strategy": search_res["strategy"],
                "portfolio_attached": include_portfolio,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "warnings": warnings,
            }

    return {
        "answer": answer_text,
        "citations": _extract_citations(answer_text, hits),
        "hits": hits,
        "mode": "llm",
        "strategy": search_res["strategy"],
        "portfolio_attached": include_portfolio,
        "latency_ms": int((time.perf_counter() - t0) * 1000),
        "warnings": warnings,
    }


def list_documents_with_stats() -> dict[str, Any]:
    with workspace_session() as db:
        docs = db.scalars(
            select(AssistantDocument).order_by(AssistantDocument.updated_at.desc(), AssistantDocument.id)
        ).all()
        counts_rows = db.execute(
            select(AssistantChunk.document_id, func.count(AssistantChunk.id))
            .group_by(AssistantChunk.document_id)
        ).all()
        chunk_counts = {doc_id: cnt for doc_id, cnt in counts_rows}

    items = []
    total_chars = 0
    total_chunks = 0
    for d in docs:
        ch_cnt = int(chunk_counts.get(d.id, 0))
        c_len = len(d.content or "")
        total_chars += c_len
        total_chunks += ch_cnt
        preview = re.sub(r"\s+", " ", (d.content or "")).strip()[:140]
        items.append({
            "id": d.id,
            "title": d.title,
            "filename": d.filename,
            "digest": d.digest,
            "char_count": c_len,
            "chunk_count": ch_cnt,
            "preview": preview,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        })

    return {
        "stats": {
            "total_documents": len(items),
            "total_chunks": total_chunks,
            "total_chars": total_chars,
        },
        "documents": items,
    }


def list_document_chunks(document_id: str) -> list[dict[str, Any]]:
    with workspace_session() as db:
        doc = db.get(AssistantDocument, document_id)
        if doc is None:
            raise ApplicationError(404, "未找到此资料。")
        rows = db.scalars(
            select(AssistantChunk)
            .where(AssistantChunk.document_id == document_id)
            .order_by(AssistantChunk.ordinal.asc())
        ).all()
    return [
        {
            "id": ch.id,
            "ordinal": ch.ordinal,
            "heading": ch.heading,
            "start_line": ch.start_line,
            "end_line": ch.end_line,
            "content": ch.content,
            "char_count": len(ch.content or ""),
            "term_count": len((ch.terms or "").split()),
        }
        for ch in rows
    ]
