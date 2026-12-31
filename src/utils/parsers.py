from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from pypdf import PdfReader


MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_EXTRACTED_CHARS = 200_000
SUPPORTED_EXTENSIONS = {".txt", ".pdf", ".docx"}


@dataclass(frozen=True)
class ParseResult:
    text: str
    status: str
    error: str | None = None


def _truncate(text: str) -> str:
    text = text.replace("\x00", "").strip()
    if len(text) <= MAX_EXTRACTED_CHARS:
        return text
    return text[:MAX_EXTRACTED_CHARS].rstrip() + "\n\n[Текст обрезан по лимиту размера.]"


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Файл не удалось прочитать как UTF-8 или CP1251.")


def _parse_pdf(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    text = "\n\n".join(page for page in pages if page)
    if not text:
        raise ValueError("В PDF нет извлекаемого текстового слоя; OCR не поддерживается.")
    return text


def _parse_docx(content: bytes) -> str:
    document = Document(io.BytesIO(content))
    parts = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    if not parts:
        raise ValueError("В DOCX не найден текст.")
    return "\n\n".join(parts)


def extract_text(filename: str, content: bytes) -> ParseResult:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return ParseResult("", "error", "Поддерживаются только файлы TXT, PDF и DOCX.")
    if len(content) > MAX_FILE_SIZE:
        return ParseResult("", "error", "Файл превышает ограничение 10 МБ.")
    if not content:
        return ParseResult("", "error", "Файл пустой.")
    try:
        if suffix == ".txt":
            text = _decode_text(content)
        elif suffix == ".pdf":
            text = _parse_pdf(content)
        else:
            text = _parse_docx(content)
        text = _truncate(text)
        if not text:
            return ParseResult("", "error", "После извлечения текст пуст.")
        return ParseResult(text, "extracted")
    except Exception as exc:  # parser libraries expose several format-specific exceptions
        return ParseResult("", "error", f"Не удалось извлечь текст: {exc}")

