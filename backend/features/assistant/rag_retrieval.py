"""BM25 lexical ranking, financial synonym expansion, and bounded embedding cache for RAG."""
from __future__ import annotations

from array import array
import hashlib
import json
import math
import os
import re
from collections import Counter, OrderedDict
from threading import Lock
from typing import Any, Literal, Optional
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from database import workspace_session
from features.assistant import retrieval as base_retrieval
from features.automation.vision_parser import validate_vision_endpoint
from models import AssistantChunk, AssistantDocument
from shared.errors import ApplicationError

_GEMINI_MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_CODE_RE = re.compile(r"\b(?:sh|sz|bj)\d{6}\b|\b\d{6}\b", re.IGNORECASE)

# Domain financial synonym groups for zero-key recall expansion
FINANCE_SYNONYMS: tuple[tuple[str, ...], ...] = (
    ("仓位", "占比", "权重", "配置比例", "单票上限", "集中度", "重仓"),
    ("止损", "止盈", "风控", "回撤", "最大回撤", "风险控制", "纪律"),
    ("估值", "市盈率", "pe", "pb", "市净率", "净值", "低估", "高估"),
    ("分红", "股息", "派息", "股息率", "高股息", "红利"),
    ("加仓", "补仓", "定投", "申购", "买入", "建仓", "增持"),
    ("减仓", "赎回", "卖出", "清仓", "减持", "调仓", "再平衡"),
    ("财报", "年报", "季报", "中报", "业绩", "营收", "净利润", "roe", "现金流"),
    ("行情", "报价", "实时价格", "净值更新", "行情缺失", "断档"),
    ("基金", "etf", "联接", "qdii", "指数基金", "主动基金", "混合"),
    ("银行", "招商银行", "sh600036", "高股息银行"),
    ("黄金", "上海金", "避险", "贵金属"),
    ("科技", "人工智能", "ai", "半导体", "芯片", "纳斯达克", "恒生科技"),
)

# Compact float32 array cache: 512 vectors * 1536 dims * 4 bytes ~= 3 MiB peak RAM (safe for 384 MiB API container).
_EMBED_CACHE_LOCK = Lock()
_EMBED_CACHE: OrderedDict[tuple[str, str, str], array] = OrderedDict()
_EMBED_CACHE_MAX = max(64, min(2048, int(os.getenv("RAG_EMBED_CACHE_MAX", "512"))))
MAX_SCAN_CHUNKS = max(200, min(5000, int(os.getenv("RAG_MAX_SCAN_CHUNKS", "1200"))))


class RagModelConfig(BaseModel):
    """Optional user-supplied BYOK LLM & Embedding config (never persisted or logged)."""
    provider: Literal["gemini", "openai_compatible"] = "gemini"
    api_key: str = Field(..., min_length=6, max_length=512)
    chat_model: Optional[str] = Field(default=None, max_length=120)
    embedding_model: Optional[str] = Field(default=None, max_length=120)
    base_url: Optional[str] = Field(default=None, max_length=512)
    embedding_base_url: Optional[str] = Field(default=None, max_length=512)
    enable_embeddings: bool = True

    @field_validator("api_key", "chat_model", "embedding_model", "base_url", "embedding_base_url", mode="before")
    @classmethod
    def strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value


def _rich_tokens(text: str) -> list[str]:
    """Tokenize Chinese/ASCII text into bigrams + ASCII words + 6-digit codes."""
    norm = base_retrieval.normalize(text)
    toks: list[str] = list(base_retrieval.tokens(norm))
    for m in _CODE_RE.finditer(norm):
        toks.append(m.group(0))
    return toks


def _expand_query_tokens(question: str) -> tuple[set[str], set[str]]:
    base = set(_rich_tokens(question))
    norm = base_retrieval.normalize(question)
    expanded: set[str] = set()
    for group in FINANCE_SYNONYMS:
        if any(alias in norm for alias in group):
            for alias in group:
                expanded.update(_rich_tokens(alias))
    return base, expanded - base


def _load_workspace_chunks(document_id: str | None = None) -> list[dict[str, Any]]:
    with workspace_session() as db:
        stmt = (
            select(
                AssistantChunk.id,
                AssistantChunk.document_id,
                AssistantChunk.ordinal,
                AssistantChunk.heading,
                AssistantChunk.start_line,
                AssistantChunk.end_line,
                AssistantChunk.content,
                AssistantDocument.title,
                AssistantDocument.filename,
                AssistantDocument.updated_at,
            )
            .join(AssistantDocument, AssistantChunk.document_id == AssistantDocument.id)
            .order_by(AssistantDocument.updated_at.desc(), AssistantChunk.ordinal.asc())
            .limit(MAX_SCAN_CHUNKS)
        )
        if document_id:
            stmt = stmt.where(AssistantChunk.document_id == document_id)
        rows = db.execute(stmt.execution_options(yield_per=64))
        result = [
            {
                "chunk_id": r.id,
                "document_id": r.document_id,
                "ordinal": r.ordinal,
                "heading": r.heading or "",
                "start_line": r.start_line,
                "end_line": r.end_line,
                "content": r.content,
                "title": r.title,
                "filename": r.filename,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ]
    return result


def _bm25_rank(question: str, chunks: list[dict[str, Any]]) -> list[tuple[dict[str, Any], float, list[str]]]:
    if not chunks:
        return []

    core_terms, syn_terms = _expand_query_tokens(question)
    all_q_terms = core_terms | syn_terms
    if not all_q_terms:
        return []

    n_docs = len(chunks)
    doc_tfs: list[Counter[str]] = []
    heading_sets: list[set[str]] = []
    doc_lens: list[int] = []
    df: Counter[str] = Counter()

    for ch in chunks:
        full_text = f"{ch['title']}\n{ch['heading']}\n{ch['content']}"
        toks = _rich_tokens(full_text)
        tf = Counter(toks)
        doc_tfs.append(tf)
        heading_sets.append(set(_rich_tokens(f"{ch['title']} {ch['heading']}")))
        doc_lens.append(max(1, len(toks)))
        for t in tf.keys():
            if t in all_q_terms:
                df[t] += 1

    avgdl = sum(doc_lens) / max(1, n_docs)
    k1 = 1.5
    b = 0.75
    norm_q = base_retrieval.normalize(question)
    q_codes = set(_CODE_RE.findall(norm_q))

    scored: list[tuple[dict[str, Any], float, list[str]]] = []
    for ch, tf, h_set, dl in zip(chunks, doc_tfs, heading_sets, doc_lens):
        score = 0.0
        matched: list[str] = []
        for term in core_terms:
            freq = tf.get(term, 0)
            if freq <= 0:
                continue
            matched.append(term)
            idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            bm25 = idf * (freq * (k1 + 1.0)) / (freq + k1 * (1.0 - b + b * dl / avgdl))
            if term in h_set:
                bm25 *= 1.35
            score += bm25

        for term in syn_terms:
            freq = tf.get(term, 0)
            if freq <= 0:
                continue
            idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            score += 0.35 * idf * (freq * (k1 + 1.0)) / (freq + k1 * (1.0 - b + b * dl / avgdl))

        # Exact asset code boost
        if q_codes:
            ch_codes = set(_CODE_RE.findall(base_retrieval.normalize(ch["content"] + " " + ch["title"])))
            if q_codes & ch_codes:
                score += 2.5

        if score > 0:
            scored.append((ch, score, sorted(set(matched))[:10]))

    scored.sort(key=lambda item: (-item[1], item[0]["chunk_id"]))
    return scored


def _cosine(a: Any, b: Any) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return dot / (na * nb)


def _derive_embeddings_url(chat_url: str) -> str:
    parsed = urlsplit(chat_url.strip())
    path = parsed.path.rstrip("/")
    if path.endswith("/chat/completions"):
        new_path = path[: -len("/chat/completions")] + "/embeddings"
    elif path.endswith("/completions"):
        new_path = path[: -len("/completions")] + "/embeddings"
    elif path.endswith("/embeddings"):
        new_path = path
    else:
        new_path = path + "/embeddings"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, "", ""))


async def _fetch_embeddings(
    model_cfg: RagModelConfig,
    texts: list[str],
    task_type: str = "RETRIEVAL_DOCUMENT",
) -> list[array]:
    if not texts:
        return []

    provider = model_cfg.provider
    embed_model = model_cfg.embedding_model or (
        "text-embedding-004" if provider == "gemini" else "text-embedding-3-small"
    )
    keys = [
        (provider, embed_model, hashlib.sha256(f"{task_type}:{t}".encode("utf-8")).hexdigest())
        for t in texts
    ]

    result: list[array | None] = [None] * len(texts)
    missing_indices: list[int] = []
    with _EMBED_CACHE_LOCK:
        for idx, k in enumerate(keys):
            vec = _EMBED_CACHE.get(k)
            if vec is not None:
                _EMBED_CACHE.move_to_end(k)
                result[idx] = vec
            else:
                missing_indices.append(idx)

    if missing_indices:
        timeout = aiohttp.ClientTimeout(total=25)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            # Small batch size (16) to keep transient memory low on 4GB/384MiB servers
            for start in range(0, len(missing_indices), 16):
                batch_idxs = missing_indices[start : start + 16]
                batch_texts = [texts[i][:2000] for i in batch_idxs]
                if provider == "gemini":
                    if not _GEMINI_MODEL_RE.fullmatch(embed_model):
                        raise ApplicationError(422, "Gemini Embedding 模型名格式无效。")
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{embed_model}:batchEmbedContents"
                    payload = {
                        "requests": [
                            {
                                "model": f"models/{embed_model}",
                                "taskType": task_type,
                                "content": {"parts": [{"text": txt}]},
                            }
                            for txt in batch_texts
                        ]
                    }
                    headers = {"x-goog-api-key": model_cfg.api_key, "Content-Type": "application/json"}
                    async with session.post(url, json=payload, headers=headers) as resp:
                        body = await resp.text()
                        if resp.status >= 400:
                            raise RuntimeError(f"Gemini Embedding HTTP {resp.status}")
                        data = json.loads(body)
                    vectors = [item["values"] for item in data.get("embeddings", [])]
                else:
                    raw_url = model_cfg.embedding_base_url or _derive_embeddings_url(
                        model_cfg.base_url or "https://api.openai.com/v1/chat/completions"
                    )
                    url = validate_vision_endpoint(raw_url)
                    payload = {"model": embed_model, "input": batch_texts}
                    headers = {"Authorization": f"Bearer {model_cfg.api_key}", "Content-Type": "application/json"}
                    async with session.post(url, json=payload, headers=headers) as resp:
                        body = await resp.text()
                        if resp.status >= 400:
                            raise RuntimeError(f"OpenAI-compatible Embedding HTTP {resp.status}")
                        data = json.loads(body)
                    ordered = sorted(data.get("data", []), key=lambda item: item.get("index", 0))
                    vectors = [item["embedding"] for item in ordered]

                if len(vectors) != len(batch_idxs):
                    raise RuntimeError("Embedding response count mismatch")

                with _EMBED_CACHE_LOCK:
                    for idx, vec in zip(batch_idxs, vectors):
                        compact = array("f", vec)
                        result[idx] = compact
                        _EMBED_CACHE[keys[idx]] = compact
                        _EMBED_CACHE.move_to_end(keys[idx])
                    while len(_EMBED_CACHE) > _EMBED_CACHE_MAX:
                        _EMBED_CACHE.popitem(last=False)

    return [v if v is not None else array("f") for v in result]


def _select_semantic_candidates(
    chunks: list[dict[str, Any]],
    bm25_ranked: list[tuple[dict[str, Any], float, list[str]]],
    limit: int,
) -> list[dict[str, Any]]:
    """Bound candidate chunks sent to embedding rerank to protect low-RAM servers."""
    if len(chunks) <= limit:
        return chunks
    picked: list[dict[str, Any]] = []
    seen: set[int] = set()
    for ch, _, _ in bm25_ranked[:limit]:
        picked.append(ch)
        seen.add(ch["chunk_id"])
    for ch in chunks:
        if len(picked) >= limit:
            break
        if ch["chunk_id"] not in seen:
            picked.append(ch)
            seen.add(ch["chunk_id"])
    return picked
