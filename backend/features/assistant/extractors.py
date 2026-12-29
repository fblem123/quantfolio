"""Multi-format document text extractors for the QuantFolio RAG knowledge base."""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

import chardet

from features.assistant.knowledge import MAX_DOCUMENT_CHARS
from shared.errors import ApplicationError

MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MiB raw upload limit
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".md", ".markdown", ".txt", ".csv", ".json")


def decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    detected = (chardet.detect(raw) or {}).get("encoding") or "utf-8"
    return raw.decode(detected, errors="replace")


def _normalize_text(text: str) -> str:
    cleaned = text.replace("\x00", "").removeprefix("\ufeff")
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


MAX_PDF_PAGES = 120


def _extract_pdf(raw: bytes) -> tuple[str, list[str]]:
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ApplicationError(500, "服务端缺少 PDF 解析组件（pypdf）。") from None

    warnings: list[str] = []
    stream = io.BytesIO(raw)
    try:
        reader = PdfReader(stream)
    except Exception:
        stream.close()
        raise ApplicationError(422, "无法打开此 PDF 文件，请确认文件未损坏。") from None

    try:
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception:
                decrypted = 0
            if not decrypted:
                raise ApplicationError(422, "该 PDF 已加密，请先解除密码保护后再上传。")

        sections: list[str] = []
        empty_pages = 0
        total_pages = len(reader.pages)
        extracted_chars = 0
        stopped_early_page: int | None = None
        page_limit = min(total_pages, MAX_PDF_PAGES)

        for page_idx in range(1, page_limit + 1):
            try:
                page_text = (reader.pages[page_idx - 1].extract_text() or "").strip()
            except Exception:
                page_text = ""
            if not page_text:
                empty_pages += 1
                continue
            block = f"## 第 {page_idx} 页\n{page_text}"
            sections.append(block)
            extracted_chars += len(block) + 2
            if extracted_chars >= MAX_DOCUMENT_CHARS + 2000 and page_idx < total_pages:
                stopped_early_page = page_idx
                break

        if not sections:
            raise ApplicationError(
                422,
                "未从 PDF 中提取到可选中文字（可能是纯扫描图片版 PDF）。请先转为文字版 PDF 或复制正文后粘贴。",
            )
        if stopped_early_page is not None:
            warnings.append(
                f"PDF 共 {total_pages} 页，已在第 {stopped_early_page} 页达到单篇字数上限并提前停止解析以节省内存。"
            )
        elif total_pages > MAX_PDF_PAGES:
            warnings.append(f"PDF 共 {total_pages} 页，为保护服务器内存仅解析前 {MAX_PDF_PAGES} 页。")
        if empty_pages > 0:
            warnings.append(f"PDF 中有 {empty_pages} 页未提取到文字（可能为纯图页）。")
        return "\n\n".join(sections), warnings
    finally:
        stream.close()


def _extract_docx(raw: bytes) -> tuple[str, list[str]]:
    warnings: list[str] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise ApplicationError(422, "无效的 .docx 文件格式。") from None

    with zf:
        if "word/document.xml" not in zf.namelist():
            raise ApplicationError(422, ".docx 文件缺少正文结构（word/document.xml）。")
        info = zf.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise ApplicationError(413, ".docx 内部正文体积超过上限。")
        xml_bytes = zf.read("word/document.xml")

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        raise ApplicationError(422, ".docx 正文 XML 解析失败。") from None

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    body = root.find("w:body", ns)
    if body is None:
        raise ApplicationError(422, ".docx 未包含正文内容。")

    blocks: list[str] = []
    for child in body:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            texts = [t.text for t in child.findall(".//w:t", ns) if t.text]
            line = "".join(texts).strip()
            if not line:
                continue
            style_el = child.find("./w:pPr/w:pStyle", ns)
            style_val = style_el.attrib.get(f"{{{ns['w']}}}val", "") if style_el is not None else ""
            m_head = re.match(r"^(?:Heading|标题)\s*([1-6])$", style_val, re.IGNORECASE)
            if m_head:
                level = int(m_head.group(1))
                blocks.append(f"{'#' * level} {line}")
            else:
                blocks.append(line)
        elif tag == "tbl":
            rows_md: list[str] = []
            for tr in child.findall("./w:tr", ns):
                cells = []
                for tc in tr.findall("./w:tc", ns):
                    cell_text = " ".join(
                        "".join(t.text for t in p.findall(".//w:t", ns) if t.text).strip()
                        for p in tc.findall(".//w:p", ns)
                    ).strip().replace("|", "｜")
                    cells.append(cell_text)
                if any(cells):
                    rows_md.append("| " + " | ".join(cells) + " |")
            if rows_md:
                if len(rows_md) >= 1:
                    col_count = max(1, rows_md[0].count("|") - 1)
                    sep = "| " + " | ".join(["---"] * col_count) + " |"
                    blocks.append("\n".join([rows_md[0], sep, *rows_md[1:]]))

    if not blocks:
        raise ApplicationError(422, ".docx 中未提取到有效文字内容。")
    return "\n\n".join(blocks), warnings


def _extract_csv(raw: bytes) -> tuple[str, list[str]]:
    text = decode_text_bytes(raw)
    reader = csv.reader(io.StringIO(text))
    rows = [[c.strip().replace("|", "｜") for c in row] for row in reader if any(c.strip() for c in row)]
    if not rows:
        raise ApplicationError(422, "CSV 文件为空。")
    width = max(len(r) for r in rows)
    normalized = [r + [""] * (width - len(r)) for r in rows]
    lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join(["---"] * width) + " |",
        *("| " + " | ".join(r) + " |" for r in normalized[1:]),
    ]
    return "\n".join(lines), []


def _extract_json(raw: bytes) -> tuple[str, list[str]]:
    text = decode_text_bytes(raw)
    try:
        parsed = json.loads(text)
    except ValueError:
        raise ApplicationError(422, "JSON 文件格式无效。") from None
    return json.dumps(parsed, ensure_ascii=False, indent=2), []


def extract_uploaded_document(filename: str, raw: bytes) -> tuple[str, str, list[str]]:
    """Extract normalized Markdown/text content from an uploaded file.

    Returns (normalized_filename, content, warnings).
    """
    if len(raw) == 0:
        raise ApplicationError(422, "上传的文件为空。")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ApplicationError(413, "上传文件不能超过 8 MiB。")

    clean_name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if not clean_name or len(clean_name) > 160:
        raise ApplicationError(422, "文件名无效或过长。")

    lower = clean_name.lower()
    if not lower.endswith(SUPPORTED_EXTENSIONS):
        raise ApplicationError(
            422,
            "暂不支持该文件格式，目前支持：PDF、Word(.docx)、Markdown(.md)、纯文本(.txt)、CSV、JSON。",
        )

    warnings: list[str] = []
    if lower.endswith(".pdf"):
        content, w = _extract_pdf(raw)
        warnings.extend(w)
        stored_filename = f"{clean_name}.md" if len(clean_name) + 3 <= 160 else clean_name[:157] + ".md"
    elif lower.endswith(".docx"):
        content, w = _extract_docx(raw)
        warnings.extend(w)
        stored_filename = f"{clean_name}.md" if len(clean_name) + 3 <= 160 else clean_name[:157] + ".md"
    elif lower.endswith(".csv"):
        content, w = _extract_csv(raw)
        warnings.extend(w)
        stored_filename = f"{clean_name}.md" if len(clean_name) + 3 <= 160 else clean_name[:157] + ".md"
    elif lower.endswith(".json"):
        content, w = _extract_json(raw)
        warnings.extend(w)
        stored_filename = f"{clean_name}.txt" if len(clean_name) + 4 <= 160 else clean_name[:156] + ".txt"
    else:
        content = decode_text_bytes(raw)
        stored_filename = clean_name

    content = _normalize_text(content)
    if not content:
        raise ApplicationError(422, "提取后的正文为空。")

    if len(content) > MAX_DOCUMENT_CHARS:
        warnings.append(
            f"文档正文共 {len(content):,} 字，超过单篇 {MAX_DOCUMENT_CHARS:,} 字上限，已自动截取前 {MAX_DOCUMENT_CHARS:,} 字入库。"
        )
        content = content[:MAX_DOCUMENT_CHARS]

    return stored_filename, content, warnings
