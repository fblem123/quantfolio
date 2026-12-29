"""Regression tests for QuantFolio RAG v2: PDF/DOCX/CSV extraction, BM25+Vector hybrid search, portfolio-linked Q&A, and Firestore sharding."""
from __future__ import annotations

import asyncio
import copy
import io
import os
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("FIREBASE_AUTH_MODE", "false")
os.environ.setdefault("WORKSPACE_ISOLATION", "false")

TMP_DB = Path(tempfile.mkdtemp(prefix="qf_rag_v2_")) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TMP_DB}"

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
VENDOR_DIR = REPO_ROOT / "vendor"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if VENDOR_DIR.is_dir() and str(VENDOR_DIR) not in sys.path:
    sys.path.append(str(VENDOR_DIR))

import database
from database import SessionLocal, init_db
from features.assistant import extractors, knowledge, rag_engine
from features.assistant.rag_engine import RagModelConfig
from integrations import firebase_store as fs
from models import Holding
from shared.errors import ApplicationError


def make_sample_docx() -> bytes:
    buf = io.BytesIO()
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>2026年投资纪律</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>单只股票最大仓位不得超过20%，跌破成本12%必须复核止损。</w:t></w:r></w:p>"
        "<w:tbl>"
        "<w:tr><w:tc><w:p><w:r><w:t>品类</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>上限</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>单票</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>20%</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def make_sample_pdf() -> bytes:
    # Minimal valid PDF 1.4 with readable ASCII text stream
    content = b"BT /F1 12 Tf 72 720 Td (QuantFolio CMB sh600036 Dividend Report PB 0.88) Tj ET"
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())
    return bytes(out)


async def run_tests():
    database._DEFAULT_DATA_DIR = str(TMP_DB.parent)
    init_db()
    with SessionLocal() as db:
        db.add(Holding(id=1, type="stock", code="sh600036", name="招商银行", shares=100.0, cost_price=42.45))
        db.add(Holding(id=2, type="fund", code="011144", name="华安汇宏精选混合A", holding_amount=5245.78, yield_rate=-22.41))
        db.commit()

    # 1. Extractors: DOCX, PDF, GBK CSV, and unsupported format rejection
    docx_name, docx_text, docx_warn = extractors.extract_uploaded_document("投资纪律.docx", make_sample_docx())
    assert docx_name.endswith(".md") and "# 2026年投资纪律" in docx_text and "| 单票 | 20% |" in docx_text, docx_text
    print("[OK] DOCX heading and table extraction passed")

    pdf_name, pdf_text, _ = extractors.extract_uploaded_document("cmb_report.pdf", make_sample_pdf())
    assert pdf_name.endswith(".md") and "## 第 1 页" in pdf_text and "sh600036" in pdf_text, pdf_text
    print("[OK] PDF extraction with page heading marker passed")

    csv_raw = "代码,名称,逻辑\nsh600036,招商银行,高股息零售龙头\n".encode("gb18030")
    csv_name, csv_text, _ = extractors.extract_uploaded_document("notes.csv", csv_raw)
    assert csv_name.endswith(".md") and "| sh600036 | 招商银行 | 高股息零售龙头 |" in csv_text
    print("[OK] GB18030 CSV to Markdown table extraction passed")

    try:
        extractors.extract_uploaded_document("malware.exe", b"MZ123")
        raise AssertionError("Should reject .exe")
    except ApplicationError as exc:
        assert exc.status_code == 422
    print("[OK] Unsupported file type rejected with 422")

    # 2. Save documents, inspect stats & chunks
    doc1 = knowledge.save_document("2026年投资纪律", docx_name, docx_text)
    doc2 = knowledge.save_document(
        "招商银行跟踪笔记",
        "cmb.md",
        "# 招商银行 (sh600036)\n\n## 核心逻辑\n零售银行龙头，分红比例稳定在 35%，PB 低于 0.9 倍具备安全边际。\n",
    )
    stats_res = rag_engine.list_documents_with_stats()
    assert stats_res["stats"]["total_documents"] == 2
    assert stats_res["stats"]["total_chunks"] >= 2
    chunks_doc1 = rag_engine.list_document_chunks(doc1["id"])
    assert len(chunks_doc1) >= 1 and chunks_doc1[0]["heading"] == "2026年投资纪律"
    print(f"[OK] Document stats & chunk inspector verified ({stats_res['stats']})")

    # 3. BM25 + local ONNX hybrid search + document scoping
    sr1 = await rag_engine.hybrid_search("单票仓位上限与止损规则", top_k=3)
    expected_strategy = "hybrid_bm25_vector" if rag_engine.local_embeddings.enabled() else "bm25"
    assert sr1["strategy"] == expected_strategy and sr1["hits"][0]["document_id"] == doc1["id"], sr1
    if expected_strategy == "hybrid_bm25_vector":
        assert sr1["hits"][0]["semantic_score"] is not None and sr1["hits"][0]["semantic_score"] > 0.4
    sr2 = await rag_engine.hybrid_search("sh600036 股息与PB安全边际", top_k=3)
    assert sr2["hits"][0]["document_id"] == doc2["id"], sr2
    sr_scoped = await rag_engine.hybrid_search("投资", top_k=3, document_id=doc1["id"])
    assert all(h["document_id"] == doc1["id"] for h in sr_scoped["hits"])

    # Also explicitly test pure zero-key BM25 fallback when local ONNX is disabled (Cloud Run mode)
    orig_local_enabled = rag_engine.local_embeddings.enabled
    try:
        rag_engine.local_embeddings.enabled = lambda: False
        sr_bm25 = await rag_engine.hybrid_search("单票仓位上限与止损规则", top_k=3)
        assert sr_bm25["strategy"] == "bm25" and sr_bm25["hits"][0]["document_id"] == doc1["id"], sr_bm25
    finally:
        rag_engine.local_embeddings.enabled = orig_local_enabled
    print(f"[OK] Both {expected_strategy} and pure BM25 recall + document scoping passed")

    # 4. Zero-key Extractive Q&A with live portfolio linkage
    import features.portfolio.service as portfolio_svc
    orig_stocks, orig_funds = portfolio_svc.fetch_stocks, portfolio_svc.fetch_funds
    try:
        async def fake_stocks(codes):
            return {c: {"code": c, "price": 43.0, "prev_close": 42.5, "quote_status": "available", "quote_time": "20261229110000"} for c in codes}
        async def fake_funds(codes):
            return {c: {"code": c, "nav": 2.13, "previous_nav": 2.12, "nav_date": "2026-12-28", "previous_nav_date": "2026-12-25", "quote_status": "available"} for c in codes}
        portfolio_svc.fetch_stocks = fake_stocks
        portfolio_svc.fetch_funds = fake_funds
        ask_res = await rag_engine.ask_rag("招商银行 sh600036 核心逻辑是什么？", include_portfolio=True)
        assert ask_res["mode"] == "extractive"
        assert ask_res["portfolio_attached"] is True
        assert len(ask_res["citations"]) >= 1
        assert "招商银行" in ask_res["answer"] and "sh600036" in ask_res["answer"]
        print("[OK] Zero-key extractive Q&A + live portfolio linkage passed")
    finally:
        portfolio_svc.fetch_stocks, portfolio_svc.fetch_funds = orig_stocks, orig_funds

    # 5. Hybrid BM25 + Vector RRF search (mocked embeddings) + compact array('f') memory check
    from array import array
    orig_embed = rag_engine._fetch_embeddings
    try:
        async def fake_embed(_cfg, texts, task_type="RETRIEVAL_DOCUMENT"):
            vecs = []
            for t in texts:
                if "银行" in t or "分红" in t or "股息" in t:
                    vecs.append(array("f", [1.0, 0.0]))
                else:
                    vecs.append(array("f", [0.0, 1.0]))
            return vecs
        rag_engine._fetch_embeddings = fake_embed
        fake_cfg = RagModelConfig(provider="gemini", api_key="fake-test-key-1234", enable_embeddings=True)
        sr_vec = await rag_engine.hybrid_search("高股息分红标的", top_k=3, model_cfg=fake_cfg)
        assert sr_vec["strategy"] == "hybrid_bm25_vector", sr_vec
        assert sr_vec["hits"][0]["document_id"] == doc2["id"]
        assert sr_vec["hits"][0]["semantic_score"] == 1.0
        print("[OK] Hybrid BM25 + Vector RRF fusion passed")
    finally:
        rag_engine._fetch_embeddings = orig_embed

    # 6. Server-configured LLM synthesis + bounded local ONNX fallback check (384 MiB server mode)
    class FakeServerModel:
        async def generate(self, req):
            return rag_engine.ServerRagSynthesis(answer="根据资料，单票上限 20% [1]。")

    ask_server = await rag_engine.ask_rag("单票仓位上限是多少？", server_model=FakeServerModel())
    assert ask_server["mode"] == "llm" and "[1]" in ask_server["answer"] and len(ask_server["citations"]) == 1
    assert rag_engine._EMBED_CACHE_MAX <= 2048 and rag_engine.MAX_SCAN_CHUNKS <= 5000
    print("[OK] Server LLM synthesis & low-memory RAG bounds verified")

    # 7. Firestore large table sharding (>500KB) round-trip
    big_rows = [{"id": f"doc-{i}", "content": "投" * 40000} for i in range(10)]  # >1.2 MB UTF-8
    shards = fs._split_rows_for_firestore(big_rows)
    assert len(shards) >= 3, f"Expected >=3 shards, got {len(shards)}"
    assert [r["id"] for sh in shards for r in sh] == [r["id"] for r in big_rows]
    for sh in shards:
        assert len(fs._canonical_json(sh).encode("utf-8")) <= fs._FIRESTORE_SHARD_TARGET_BYTES + 200_000
    print(f"[OK] Firestore >500KB table sharding split 10 large docs into {len(shards)} shards cleanly")

    print("ALL RAG V2 REGRESSION TESTS PASSED!")


if __name__ == "__main__":
    asyncio.run(run_tests())
