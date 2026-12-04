"""私有教材切片解析器：支持 PDF / DOCX / MD / TXT 提取与本地切片库管理。"""

from __future__ import annotations

from datetime import datetime
import hashlib
import io
import json
import logging
from pathlib import Path
import re
import shutil
from typing import Any

SUPPORTED_EXTENSIONS: set[str] = {".pdf", ".docx", ".md", ".txt"}
DEFAULT_MAX_CHARS = 24000
_SAFE_DOC_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_OCR_ENGINE: Any = None


def _get_rapid_ocr() -> Any:
    """懒加载并缓存本地 RapidOCR 离线引擎实例。"""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR()
        except Exception as exc:
            logging.warning("RapidOCR 初始化失败，将跳过扫描版 PDF 识别：%s", exc)
            _OCR_ENGINE = False
    return None if _OCR_ENGINE is False else _OCR_ENGINE


def sanitize_filename(name: str) -> str:
    """净化上传文件名，移除路径分隔符及危险字符，防止目录穿越。"""
    base = Path(str(name or "document.txt")).name
    base = base.replace("\x00", "").strip()
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", base).strip(" ._")
    return cleaned or "document.txt"


def _make_doc_id(filename: str, file_bytes: bytes) -> str:
    stem = Path(filename).stem
    ascii_stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", stem).strip("-_").lower()[:24]
    if not ascii_stem:
        ascii_stem = "doc"
    sha1_6 = hashlib.sha1(file_bytes).hexdigest()[:6]
    return f"{ascii_stem}-{sha1_6}"


def _decode_text_bytes(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    if text.count("\ufffd") > max(3, len(text) // 40):
        try:
            text = raw.decode("gb18030", errors="replace")
        except Exception:
            pass
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _split_long_text(text: str, limit: int = 2000) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return []
    blocks: list[str] = []
    buf: list[str] = []
    cur_len = 0
    for para in paragraphs:
        if len(para) > limit:
            if buf:
                blocks.append("\n".join(buf))
                buf = []
                cur_len = 0
            for pos in range(0, len(para), limit):
                blocks.append(para[pos : pos + limit])
            continue
        if cur_len + len(para) + 1 > limit and buf:
            blocks.append("\n".join(buf))
            buf = [para]
            cur_len = len(para)
        else:
            buf.append(para)
            cur_len += len(para) + 1
    if buf:
        blocks.append("\n".join(buf))
    return blocks


def _extract_pdf_pages(file_bytes: bytes) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(stream=file_bytes, filetype="pdf")
        toc_map: dict[int, str] = {}
        try:
            for item in doc.get_toc(simple=True):
                if len(item) >= 3 and isinstance(item[2], int) and item[2] >= 1:
                    toc_map.setdefault(item[2], str(item[1]).strip())
        except Exception:
            pass

        total_pages = len(doc)
        raw_texts: list[str] = [(page.get_text("text") or "").strip() for page in doc]
        avg_chars = sum(len(t) for t in raw_texts) / max(1, total_pages)
        use_ocr = avg_chars < 30
        ocr_engine = _get_rapid_ocr() if use_ocr else None

        if use_ocr and ocr_engine is not None:
            import numpy as np
            from PIL import Image

            for idx, page in enumerate(doc, start=1):
                text = raw_texts[idx - 1]
                if len(text) < 15:
                    try:
                        pix = page.get_pixmap(dpi=125)
                        img = Image.open(io.BytesIO(pix.tobytes("png")))
                        result, _ = ocr_engine(np.array(img))
                        if result:
                            text = "\n".join(line[1] for line in result if len(line) >= 2).strip()
                    except Exception as exc:
                        logging.warning("第 %d 页 OCR 识别异常：%s", idx, exc)
                if idx == 1 or idx % 10 == 0 or idx == total_pages:
                    print(f"[EduForge OCR] 已离线识别 {idx}/{total_pages} 页...", flush=True)
                heading = toc_map.get(idx, "")
                label = f"P{idx} · {heading}" if heading else f"P{idx}"
                pages.append({"index": idx, "label": label, "text": text})
        else:
            for idx, text in enumerate(raw_texts, start=1):
                heading = toc_map.get(idx, "")
                label = f"P{idx} · {heading}" if heading else f"P{idx}"
                pages.append({"index": idx, "label": label, "text": text})

        doc.close()
        return pages
    except Exception:
        pass

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(file_bytes))
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        pages.append({"index": idx, "label": f"P{idx}", "text": text})
    return pages


def _extract_docx_pages(file_bytes: bytes) -> list[dict[str, Any]]:
    import docx

    document = docx.Document(io.BytesIO(file_bytes))
    sections: list[tuple[str, list[str]]] = []
    cur_title = "正文第 1 节"
    cur_lines: list[str] = []

    for para in document.paragraphs:
        txt = para.text.strip()
        if not txt:
            continue
        style_name = getattr(para.style, "name", "") or ""
        if style_name.startswith("Heading") and cur_lines:
            sections.append((cur_title, cur_lines))
            cur_title = txt[:40]
            cur_lines = []
        else:
            cur_lines.append(txt)

    for table in document.tables:
        for row in table.rows:
            row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if row_txt:
                cur_lines.append(row_txt)

    if cur_lines:
        sections.append((cur_title, cur_lines))

    pages: list[dict[str, Any]] = []
    idx = 1
    for title, lines in sections:
        for block in _split_long_text("\n".join(lines), limit=2000):
            pages.append({"index": idx, "label": f"第{idx}节 · {title}", "text": block})
            idx += 1
    return pages


def _extract_text_pages(file_bytes: bytes) -> list[dict[str, Any]]:
    text = _decode_text_bytes(file_bytes)
    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = []
    cur_title = "第 1 段"
    cur_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        m = _MD_HEADING_RE.match(stripped)
        if m and cur_lines:
            sections.append((cur_title, cur_lines))
            cur_title = m.group(2)[:40]
            cur_lines = [stripped]
        elif m and not cur_lines:
            cur_title = m.group(2)[:40]
            cur_lines.append(stripped)
        elif stripped:
            cur_lines.append(stripped)

    if cur_lines:
        sections.append((cur_title, cur_lines))

    pages: list[dict[str, Any]] = []
    idx = 1
    for title, sec_lines in sections:
        for block in _split_long_text("\n".join(sec_lines), limit=2000):
            pages.append({"index": idx, "label": f"P{idx} · {title}", "text": block})
            idx += 1
    return pages


def _build_chunks(pages: list[dict[str, Any]], target_chars: int = 2800) -> list[dict[str, Any]]:
    """将按页提取的文本合并切分为适合 AI 上下文消化的标准切片。"""
    chunks: list[dict[str, Any]] = []
    buf_texts: list[str] = []
    start_page: int | None = None
    end_page: int | None = None
    cur_len = 0

    def flush() -> None:
        nonlocal buf_texts, start_page, end_page, cur_len
        if not buf_texts or start_page is None or end_page is None:
            return
        joined = "\n\n".join(buf_texts).strip()
        chunk_idx = len(chunks) + 1
        page_span = f"P{start_page}" if start_page == end_page else f"P{start_page}-P{end_page}"
        chunks.append({
            "chunkId": f"chunk-{chunk_idx:03d}",
            "label": f"切片 {chunk_idx}（{page_span}）",
            "startPage": start_page,
            "endPage": end_page,
            "charCount": len(joined),
            "preview": joined[:140].replace("\n", " "),
            "text": joined,
        })
        buf_texts = []
        start_page = None
        end_page = None
        cur_len = 0

    for page in pages:
        p_txt = page["text"].strip()
        if not p_txt:
            continue
        tagged = f"[{page['label']}]\n{p_txt}"
        if len(tagged) > target_chars:
            flush()
            for part_idx, part in enumerate(_split_long_text(p_txt, limit=target_chars), start=1):
                chunk_idx = len(chunks) + 1
                chunks.append({
                    "chunkId": f"chunk-{chunk_idx:03d}",
                    "label": f"切片 {chunk_idx}（P{page['index']}-{part_idx}）",
                    "startPage": page["index"],
                    "endPage": page["index"],
                    "charCount": len(part),
                    "preview": part[:140].replace("\n", " "),
                    "text": f"[{page['label']}]\n{part}",
                })
            continue

        if cur_len + len(tagged) > target_chars and buf_texts:
            flush()
        if start_page is None:
            start_page = page["index"]
        end_page = page["index"]
        buf_texts.append(tagged)
        cur_len += len(tagged)

    flush()
    return chunks


def _validate_doc_id(doc_id: str) -> str:
    clean = str(doc_id or "").strip()
    if not _SAFE_DOC_ID_RE.match(clean):
        raise ValueError("非法的教材文档 ID。")
    return clean


def ingest_file(file_bytes: bytes, filename: str, library_dir: Path) -> dict[str, Any]:
    """解析上传教材，切片持久化至私有教材库，并返回文档摘要。"""
    if not file_bytes:
        raise ValueError("上传文件为空。")

    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"暂不支持的文件格式：{ext or '未知'}。支持 .pdf / .docx / .md / .txt。")

    if ext == ".pdf":
        pages = _extract_pdf_pages(file_bytes)
    elif ext == ".docx":
        pages = _extract_docx_pages(file_bytes)
    else:
        pages = _extract_text_pages(file_bytes)

    non_empty_chars = sum(len(p["text"].strip()) for p in pages)
    if non_empty_chars == 0:
        raise ValueError("未能从文件中提取到有效文字（若为纯图片扫描版 PDF，请先执行 OCR 或在 NotebookLM 处理）。")

    chunks = _build_chunks(pages)
    doc_id = _make_doc_id(safe_name, file_bytes)
    doc_dir = library_dir / doc_id
    doc_dir.mkdir(parents=True, exist_ok=True)
    # 超过 30 MB 的大型教材仅持久化文本与切片，避免冗余拷贝原文件占用磁盘
    if len(file_bytes) <= 30 * 1024 * 1024:
        (doc_dir / f"source{ext}").write_bytes(file_bytes)

    manifest = {
        "docId": doc_id,
        "filename": safe_name,
        "ext": ext,
        "pageCount": len(pages),
        "chunkCount": len(chunks),
        "totalChars": non_empty_chars,
        "ingestedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pages": pages,
        "chunks": chunks,
    }
    (doc_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return summarize_manifest(manifest)


def ingest_local_file(local_path: str | Path, library_dir: Path) -> dict[str, Any]:
    """直接读取本机磁盘上的教材文件并完成切片（免去浏览器大文件上传开销）。"""
    cleaned = str(local_path or "").strip().strip('"').strip("'")
    if not cleaned:
        raise ValueError("请输入本机教材文件的完整路径。")
    target = Path(cleaned)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"本机文件不存在：{target}")
    file_bytes = target.read_bytes()
    return ingest_file(file_bytes, target.name, library_dir)


def summarize_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """将完整文档清单裁剪为前端展示用的轻量摘要。"""
    return {
        "docId": manifest["docId"],
        "filename": manifest["filename"],
        "ext": manifest["ext"],
        "pageCount": manifest["pageCount"],
        "chunkCount": manifest["chunkCount"],
        "totalChars": manifest["totalChars"],
        "ingestedAt": manifest["ingestedAt"],
        "chunks": [
            {
                "chunkId": c["chunkId"],
                "label": c["label"],
                "startPage": c["startPage"],
                "endPage": c["endPage"],
                "charCount": c["charCount"],
                "preview": c["preview"],
            }
            for c in manifest.get("chunks", [])
        ],
    }


def list_documents(library_dir: Path) -> list[dict[str, Any]]:
    """列出私有教材库中的所有已解析教材及切片摘要。"""
    if not library_dir.exists():
        return []
    docs: list[dict[str, Any]] = []
    for manifest_file in library_dir.glob("*/manifest.json"):
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            docs.append(summarize_manifest(manifest))
        except Exception:
            continue
    docs.sort(key=lambda d: d.get("ingestedAt", ""), reverse=True)
    return docs


def delete_document(library_dir: Path, doc_id: str) -> bool:
    """删除指定教材及其私有切片。"""
    clean_id = _validate_doc_id(doc_id)
    doc_dir = library_dir / clean_id
    if doc_dir.exists() and doc_dir.is_dir():
        shutil.rmtree(doc_dir)
        return True
    return False


def get_chunk_text(
    library_dir: Path,
    doc_id: str,
    chunk_ids: list[str] | None = None,
    page_start: int | None = None,
    page_end: int | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> tuple[str, dict[str, Any]]:
    """按切片 ID 或页码范围精准提取私有教材原文，并执行长度安全保护。"""
    clean_id = _validate_doc_id(doc_id)
    manifest_file = library_dir / clean_id / "manifest.json"
    if not manifest_file.exists():
        raise FileNotFoundError(f"教材不存在或已被删除：{clean_id}")

    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    if page_start is not None or page_end is not None:
        start = page_start if page_start is not None else 1
        end = page_end if page_end is not None else manifest.get("pageCount", start)
        if start > end:
            start, end = end, start
        selected = [
            f"[{p['label']}]\n{p['text']}"
            for p in manifest.get("pages", [])
            if start <= p["index"] <= end and p.get("text", "").strip()
        ]
        source_desc = f"{manifest['filename']} (P{start}-P{end})"
    else:
        chunks = manifest.get("chunks", [])
        if chunk_ids:
            id_set = set(chunk_ids)
            chosen = [c for c in chunks if c["chunkId"] in id_set]
        else:
            chosen = chunks
        selected = [c["text"] for c in chosen if c.get("text", "").strip()]
        if chosen:
            p_min = min(c["startPage"] for c in chosen)
            p_max = max(c["endPage"] for c in chosen)
            source_desc = f"{manifest['filename']} (P{p_min}-P{p_max})"
        else:
            source_desc = manifest["filename"]

    combined = "\n\n".join(selected).strip()
    if not combined:
        raise ValueError("所选页码区间或切片不包含有效文字内容。")
    if len(combined) > max_chars:
        raise ValueError(
            f"所选教材文本共 {len(combined)} 字，超过单次上限 {max_chars} 字；请缩小页码范围或减少切片勾选。"
        )
    return combined, {"filename": manifest["filename"], "sourceDesc": source_desc}
