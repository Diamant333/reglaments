import os
import re
import logging
from typing import List, Dict

logger = logging.getLogger(__name__)


def extract_text_from_pdf(filepath: str) -> str:
    try:
        import PyPDF2
        text = []
        with open(filepath, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    text.append(page_text)
        return "\n".join(text)
    except Exception as e:
        logger.error(f"PDF extraction error {filepath}: {e}")
        return ""


def extract_text_from_docx(filepath: str) -> str:
    try:
        from docx import Document
        doc = Document(filepath)
        paragraphs = []
        for para in doc.paragraphs:
            if para.text.strip():
                paragraphs.append(para.text.strip())
        # Also extract tables
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    paragraphs.append(row_text)
        return "\n".join(paragraphs)
    except Exception as e:
        logger.error(f"DOCX extraction error {filepath}: {e}")
        return ""


def extract_text_from_txt(filepath: str) -> str:
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception as e:
        logger.error(f"TXT extraction error {filepath}: {e}")
        return ""


def extract_text_from_xlsx(filepath: str) -> str:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(filepath, data_only=True)
        rows = []
        for sheet in wb.worksheets:
            rows.append(f"[Лист: {sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                row_vals = [str(v) for v in row if v is not None]
                if row_vals:
                    rows.append(" | ".join(row_vals))
        return "\n".join(rows)
    except Exception as e:
        logger.error(f"XLSX extraction error {filepath}: {e}")
        return ""


def extract_text(filepath: str, file_type: str) -> str:
    ext = file_type.lower()
    if ext == "pdf":
        return extract_text_from_pdf(filepath)
    elif ext in ("docx", "doc"):
        return extract_text_from_docx(filepath)
    elif ext == "txt":
        return extract_text_from_txt(filepath)
    elif ext in ("xlsx", "xls"):
        return extract_text_from_xlsx(filepath)
    return ""


def clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_into_chunks(text: str, chunk_size: int = 800, overlap: int = 100) -> List[str]:
    """Split text into overlapping chunks by word boundaries."""
    words = text.split()
    if not words:
        return []

    chunks = []
    start = 0
    while start < len(words):
        end = min(start + chunk_size, len(words))
        chunk = " ".join(words[start:end])
        if chunk.strip():
            chunks.append(chunk)
        if end == len(words):
            break
        start += chunk_size - overlap

    return chunks


def process_document(filepath: str, file_type: str, doc_meta: Dict,
                     chunk_size: int = 800, overlap: int = 100) -> List[Dict]:
    """Extract and chunk a document, return list of chunk dicts."""
    raw = extract_text(filepath, file_type)
    if not raw:
        return []

    text = clean_text(raw)
    chunks = split_into_chunks(text, chunk_size, overlap)

    result = []
    for i, chunk in enumerate(chunks):
        result.append({
            "text": chunk,
            "metadata": {
                "doc_id": str(doc_meta.get("id", "")),
                "doc_name": doc_meta.get("original_name", ""),
                "category": doc_meta.get("category", ""),
                "chunk_index": i,
                "total_chunks": len(chunks),
            },
        })
    return result
