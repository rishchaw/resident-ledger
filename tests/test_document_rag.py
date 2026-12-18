import io
import os
from pathlib import Path

import pikepdf
import pytest
from PIL import Image, ImageDraw, ImageFont

from ticketpilot import document_rag as rag


def pdf_bytes(pages=1, active=False, password=None, opening_view=False, empty_form=False):
    buffer = io.BytesIO()
    with pikepdf.Pdf.new() as pdf:
        for _ in range(pages):
            page = pdf.add_blank_page(page_size=(600, 400))
            font = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                                                        BaseFont=pikepdf.Name.Helvetica))
            page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
            page.Contents = pdf.make_stream(b"BT /F1 16 Tf 30 300 Td (Lease term expires in June 2029.) Tj ET")
        if opening_view:
            pdf.Root.OpenAction = pikepdf.Array([pdf.pages[0].obj, pikepdf.Name.Fit])
        if empty_form:
            pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array())
        if active:
            pdf.Root.OpenAction = pikepdf.Dictionary(S=pikepdf.Name.JavaScript, JS="example")
        pdf.save(buffer, encryption=pikepdf.Encryption(owner="demo-owner", user=password) if password else False)
    return buffer.getvalue()


def test_native_pdf_reader():
    result = rag.extract_pages(pdf_bytes(2), "application/pdf")
    assert [p["page"] for p in result] == [1, 2]
    assert all("June 2029" in p["text"] for p in result)


def test_static_pdf_with_opening_view_and_empty_form():
    result = rag.extract_pages(pdf_bytes(opening_view=True, empty_form=True), "application/pdf")
    assert "June 2029" in result[0]["text"]


@pytest.mark.parametrize(("settings", "message"), [
    ({"pages": 9}, "1 to 8 pages"),
    ({"active": True}, "interactive content"),
    ({"password": "demo-user"}, "password-protected"),
])
def test_reject_pdf_outside_intake_policy(settings, message):
    with pytest.raises(rag.DocumentInputError, match=message):
        rag.extract_pages(pdf_bytes(**settings), "application/pdf")


def test_link_and_nonempty_form_still_rejected():
    for field in (
        {"Annots": pikepdf.Array([pikepdf.Dictionary(
            Subtype=pikepdf.Name.Link, A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI="https://example.invalid")
        )])},
        {"AcroForm": pikepdf.Dictionary(Fields=pikepdf.Array([pikepdf.Dictionary(FT=pikepdf.Name.Tx)]))},
    ):
        buffer = io.BytesIO()
        with pikepdf.open(io.BytesIO(pdf_bytes())) as pdf:
            for key, value in field.items():
                target = pdf.pages[0].obj if key == "Annots" else pdf.Root
                target["/" + key] = value
            pdf.save(buffer)
        with pytest.raises(rag.DocumentInputError, match="interactive content"):
            rag.extract_pages(buffer.getvalue(), "application/pdf")


def test_blank_pdf_has_actionable_error():
    langs = Path(os.getenv("TESSDATA_PREFIX", ".missing-tessdata"))
    if not all((langs / f"{k}.traineddata").is_file() for k in ("eng", "fil")):
        pytest.skip("Install the OCR language packs to check blank pages.")
    buffer = io.BytesIO()
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(buffer)
    with pytest.raises(rag.DocumentInputError, match="No readable text"):
        rag.extract_pages(buffer.getvalue(), "application/pdf")


@pytest.mark.parametrize(("fmt", "mime"), [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("PDF", "application/pdf")])
def test_full_resolution_phone_scan(fmt, mime):
    langs = Path(os.getenv("TESSDATA_PREFIX", ".missing-tessdata"))
    if not all((langs / f"{k}.traineddata").is_file() for k in ("eng", "fil")):
        pytest.skip("Install the OCR language packs to check large scans.")
    image = Image.new("RGB", (4032, 3024), "white")
    ImageDraw.Draw(image).text((150, 250), "Fictional lease expires in 2029.",
                               font=ImageFont.load_default(size=160), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    assert len(buffer.getvalue()) < rag.MAX_UPLOAD_BYTES
    result = rag.extract_pages(buffer.getvalue(), mime)
    assert "2029" in result[0]["text"]


@pytest.mark.parametrize(("data", "kind"), [(b"not an image", "image/jpeg"), (b"%PDF-x", "image/png"),
                                           (b"%PDF-" + b"0" * rag.MAX_UPLOAD_BYTES, "application/pdf")])
def test_reject_invalid_format_and_size(data, kind):
    with pytest.raises(rag.DocumentInputError):
        rag.extract_pages(data, kind)


def test_unavailable_language_configuration(monkeypatch):
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    buffer = io.BytesIO()
    Image.new("RGB", (300, 200), "white").save(buffer, "PNG")
    with pytest.raises(rag.DocumentProcessingUnavailable):
        rag.extract_pages(buffer.getvalue(), "image/png")


@pytest.mark.parametrize(("fmt", "mime"), [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("PDF", "application/pdf")])
def test_raster_document_ocr(fmt, mime):
    langs = Path(os.getenv("TESSDATA_PREFIX", ".missing-tessdata"))
    if not all((langs / f"{k}.traineddata").is_file() for k in ("eng", "fil")):
        pytest.skip("Install the English and Filipino language packs to run real scan acceptance.")
    image = Image.new("RGB", (1000, 260), "white")
    draw = ImageDraw.Draw(image)
    draw.multiline_text((40, 35), "RENTAL AGREEMENT\nMonthly rent is 12500 pesos.\nLease expiry is June 2029.",
                        font=ImageFont.load_default(size=40), fill="black", spacing=12)
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    result = rag.extract_pages(buffer.getvalue(), mime)
    assert result[0]["page"] == 1
    assert "12500" in result[0]["text"] and "2029" in result[0]["text"]


def test_extract_pertinent_passages_and_forget_deleted_evidence():
    first = {"id": "fictional1", "unit": "1A", "title": "Letter", "status": "moved_out",
             "pages": [{"page": 2, "text": "Lease expiry date: June 30, 2029.\nMonthly rent is 12500 pesos."}]}
    second = {**first, "id": "fictional2", "unit": "1B", "status": "active"}
    result = rag.answer_question("Kailan matatapos ang kontrata ng unit 1A?", [first, second])
    assert "June 30" in result["answer"] and "moved out" in result["answer"]
    assert {s["page"] for s in result["sources"]} == {2}
    assert {s["id"] for s in result["sources"]} == {"fictional1"}
    assert rag.answer_question("Kailan matatapos ang kontrata ng unit 1A?", [second])["mode"] == "no_match"
    assert rag.answer_question("Does the lease allow pets?", [first])["sources"] == []
