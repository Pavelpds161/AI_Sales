from __future__ import annotations

from io import BytesIO

from docx import Document

from src.utils.parsers import MAX_FILE_SIZE, extract_text


def test_txt_supports_utf8_bom_and_cp1251() -> None:
    assert extract_text("notes.txt", "Привет".encode("utf-8-sig")).text == "Привет"
    assert extract_text("notes.txt", "Привет".encode("cp1251")).text == "Привет"


def test_docx_extracts_paragraphs_and_tables() -> None:
    document = Document()
    document.add_paragraph("Hola Claro")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "START"
    table.cell(0, 1).text = "A0–A1"
    output = BytesIO()
    document.save(output)

    result = extract_text("catalog.docx", output.getvalue())
    assert result.status == "extracted"
    assert "Hola Claro" in result.text
    assert "START | A0–A1" in result.text


def test_unsupported_and_oversized_files_are_rejected() -> None:
    assert extract_text("image.png", b"data").status == "error"
    result = extract_text("large.txt", b"x" * (MAX_FILE_SIZE + 1))
    assert result.status == "error"
    assert "10 МБ" in (result.error or "")


def test_pdf_without_text_layer_reports_controlled_error() -> None:
    result = extract_text("scan.pdf", b"not a pdf")
    assert result.status == "error"
    assert "извлечь" in (result.error or "")

