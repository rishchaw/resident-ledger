"""Bounded single-use native parser. Protocol is private bytes in, page JSON out."""
import io
import json
import math
import os
import sys
from enum import IntEnum

MAX_BYTES = 3 * 1024 * 1024
MAX_PAGES = 8
MAX_PIXELS = 24_000_000
MAX_PAGE_POINTS = 14_400
OCR_EDGE = 2300
MAX_RENDER_PIXELS = 3_000_000
MAX_TEXT = 40_000


class ExitCode(IntEnum):
    INVALID = 2
    RUNTIME_UNAVAILABLE = 3
    PASSWORD = 4
    PAGE_LIMIT = 5
    ACTIVE_PDF = 6
    IMAGE_DIMENSIONS = 7
    PDF_DIMENSIONS = 8
    NO_TEXT = 9
    TEXT_LIMIT = 10
    PROCESSING_LIMIT = 11
    ANIMATED_IMAGE = 12


class Rejected(ValueError):
    def __init__(self, code):
        self.code = code


class RuntimeMissing(Exception):
    pass


def local_page_view(value, pages):
    """Allow a catalog opening view that only selects a real page and zoom."""
    import pikepdf

    if (not isinstance(value, pikepdf.Array) or len(value) < 2
            or getattr(value[0], "objgen", None) not in pages):
        return False
    value_counts = {"/Fit": 0, "/FitB": 0, "/FitH": 1, "/FitBH": 1, "/FitV": 1,
                    "/FitBV": 1, "/FitR": 4, "/XYZ": 3}
    if not isinstance(value[1], pikepdf.Name):
        return False
    mode = str(value[1])
    if mode not in value_counts or len(value) != 2 + value_counts[mode]:
        return False
    from decimal import Decimal
    return all(item is None or (type(item) in (int, Decimal) and math.isfinite(item))
               for item in list(value)[2:])


def check_pdf(data):
    import pikepdf
    forbidden = {"/AA", "/OpenAction", "/JavaScript", "/JS", "/Launch", "/EmbeddedFiles",
                 "/EmbeddedFile", "/RichMedia", "/XFA", "/AcroForm", "/FileAttachment", "/URI",
                 "/SubmitForm", "/GoToR", "/GoToE", "/ImportData", "/Rendition"}
    def inspect(value, level=0):
        if level > 30:
            raise Rejected(ExitCode.PROCESSING_LIMIT)
        if isinstance(value, (pikepdf.Dictionary, pikepdf.Stream)):
            for key, child in value.items():
                if value.objgen == root_id:
                    if key == "/OpenAction" and local_page_view(child, page_ids):
                        continue
                    if key == "/AcroForm" and isinstance(child, pikepdf.Dictionary) and set(child.keys()) == {"/Fields"}:
                        fields = child["/Fields"]
                        if isinstance(fields, pikepdf.Array) and len(fields) == 0:
                            continue
                if key in forbidden or (isinstance(child, pikepdf.Name) and str(child) in forbidden):
                    raise Rejected(ExitCode.ACTIVE_PDF)
                # All indirect objects are visited independently, including cyclic references.
                if not getattr(child, "is_indirect", False):
                    inspect(child, level + 1)
        elif isinstance(value, pikepdf.Array):
            for child in value:
                if not getattr(child, "is_indirect", False):
                    inspect(child, level + 1)

    try:
        with pikepdf.open(io.BytesIO(data), attempt_recovery=False) as doc:
            if doc.is_encrypted:
                raise Rejected(ExitCode.PASSWORD)
            if not 1 <= len(doc.pages) <= MAX_PAGES:
                raise Rejected(ExitCode.PAGE_LIMIT)
            if len(doc.objects) > 8000:
                raise Rejected(ExitCode.PROCESSING_LIMIT)
            root_id = doc.Root.objgen
            page_ids = {page.obj.objgen for page in doc.pages}
            for obj in doc.objects:
                inspect(obj)
    except pikepdf.PasswordError:
        raise Rejected(ExitCode.PASSWORD) from None


def read_scan(im):
    from PIL import ImageOps
    import tesserocr
    if im.width * im.height > MAX_PIXELS or min(im.size) < 16:
        raise Rejected(ExitCode.IMAGE_DIMENSIONS)
    # Use a reduced JPEG decode when available and cap the image sent to OCR.
    if im.format == "JPEG" and max(im.size) > OCR_EDGE:
        im.draft("L", (OCR_EDGE // 2, OCR_EDGE // 2))
    im.thumbnail((OCR_EDGE, OCR_EDGE))
    im = ImageOps.exif_transpose(im).convert("L")
    path = os.getenv("TESSDATA_PREFIX")
    if not path:
        raise RuntimeMissing()
    try:
        with tesserocr.PyTessBaseAPI(path=path, lang="eng+fil") as engine:
            engine.SetImage(im)
            return engine.GetUTF8Text()
    except RuntimeError:
        raise RuntimeMissing() from None


def read_pages(data, media_type):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    if media_type in ("image/jpeg", "image/png"):
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.format != {"image/png": "PNG", "image/jpeg": "JPEG"}[media_type]:
                    raise Rejected(ExitCode.INVALID)
                if getattr(im, "n_frames", 1) != 1:
                    raise Rejected(ExitCode.ANIMATED_IMAGE)
                if im.width * im.height > MAX_PIXELS or min(im.size) < 16:
                    raise Rejected(ExitCode.IMAGE_DIMENSIONS)
                im.verify()
            with Image.open(io.BytesIO(data)) as im:
                yield read_scan(im)
        except Image.DecompressionBombError:
            raise Rejected(ExitCode.IMAGE_DIMENSIONS) from None
        return
    import pypdfium2 as pdfium
    check_pdf(data)
    with pdfium.PdfDocument(data) as doc:
        for page in doc:
            try:
                width, height = page.get_size()
                if not (2 <= width <= MAX_PAGE_POINTS and 2 <= height <= MAX_PAGE_POINTS):
                    raise Rejected(ExitCode.PDF_DIMENSIONS)
                textpage = page.get_textpage()
                try:
                    if textpage.count_chars() > MAX_TEXT:
                        raise Rejected(ExitCode.TEXT_LIMIT)
                    text = textpage.get_text_bounded()
                finally:
                    textpage.close()
                # Documents with a partial text layer may contain a scanned attachment.
                # Use visible page OCR on every page with images to capture the scanned terms.
                has_images = any(True for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=10))
                if len(text.strip()) < 12 or has_images:
                    scale = min(2.4, math.sqrt(MAX_RENDER_PIXELS / (width * height)))
                    bitmap = page.render(scale=scale, grayscale=True)
                    try:
                        observed = read_scan(bitmap.to_pil())
                        if observed.strip():
                            text = observed
                    finally:
                        bitmap.close()
                yield text
            finally:
                page.close()


def run():
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (380 * 1024**2, 380 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (14, 15))
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError()
    pages = []
    total = 0
    for index, text in enumerate(read_pages(data, sys.argv[1]), 1):
        text = "\n".join(" ".join(line.split()) for line in text.replace("\x00", "").splitlines() if line.strip())
        total += len(text)
        if total > MAX_TEXT:
            raise Rejected(ExitCode.TEXT_LIMIT)
        if text:
            pages.append({"page": index, "text": text})
    if not pages or not any(any(c.isalnum() for c in p["text"]) for p in pages):
        raise Rejected(ExitCode.NO_TEXT)
    sys.stdout.buffer.write(json.dumps(pages, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    try:
        run()
    except Rejected as error:
        sys.exit(error.code)
    except (ImportError, RuntimeMissing):
        sys.exit(ExitCode.RUNTIME_UNAVAILABLE)
    except MemoryError:
        sys.exit(ExitCode.PROCESSING_LIMIT)
    except Exception:
        sys.exit(ExitCode.INVALID)
