"""Bounded single-use native parser. Protocol is private bytes in, page JSON out."""
import io
import json
import math
import os
import sys

MAX_BYTES = 3 * 1024 * 1024
MAX_PAGES = 8
MAX_PIXELS = 12_000_000
MAX_RENDER_PIXELS = 3_000_000
MAX_TEXT = 40_000


class RuntimeMissing(Exception):
    pass


def check_pdf(data):
    import pikepdf
    forbidden = {"/AA", "/OpenAction", "/JavaScript", "/JS", "/Launch", "/EmbeddedFiles",
                 "/EmbeddedFile", "/RichMedia", "/XFA", "/AcroForm", "/FileAttachment", "/URI",
                 "/SubmitForm", "/GoToR", "/GoToE", "/ImportData", "/Rendition"}
    def inspect(value, level=0):
        if level > 30:
            raise ValueError()
        if isinstance(value, (pikepdf.Dictionary, pikepdf.Stream)):
            for key, child in value.items():
                if key in forbidden or (isinstance(child, pikepdf.Name) and str(child) in forbidden):
                    raise ValueError()
                # All indirect objects are visited independently, including cyclic references.
                if not getattr(child, "is_indirect", False):
                    inspect(child, level + 1)
        elif isinstance(value, pikepdf.Array):
            for child in value:
                if not getattr(child, "is_indirect", False):
                    inspect(child, level + 1)
    with pikepdf.open(io.BytesIO(data), attempt_recovery=False) as doc:
        if doc.is_encrypted or not 1 <= len(doc.pages) <= MAX_PAGES or len(doc.objects) > 8000:
            raise ValueError()
        for obj in doc.objects:
            inspect(obj)


def read_scan(im):
    from PIL import ImageOps
    import tesserocr
    if im.width * im.height > MAX_PIXELS or min(im.size) < 16:
        raise ValueError()
    # A phone picture can contain 12MP. Downsample before sending pixels to Tesseract.
    im.thumbnail((2300, 2300))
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
        with Image.open(io.BytesIO(data)) as im:
            if im.format != {"image/png": "PNG", "image/jpeg": "JPEG"}[media_type] or getattr(im, "n_frames", 1) != 1:
                raise ValueError()
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            yield read_scan(im)
        return
    import pypdfium2 as pdfium
    check_pdf(data)
    with pdfium.PdfDocument(data) as doc:
        for page in doc:
            try:
                textpage = page.get_textpage()
                try:
                    if textpage.count_chars() > MAX_TEXT:
                        raise ValueError()
                    text = textpage.get_text_bounded()
                finally:
                    textpage.close()
                # Documents with a partial text layer may contain a scanned attachment.
                # Use visible page OCR on every page with images to capture the scanned terms.
                has_images = any(True for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=10))
                if len(text.strip()) < 12 or has_images:
                    width, height = page.get_size()
                    if not (2 <= width <= 4000 and 2 <= height <= 4000):
                        raise ValueError()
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
            raise ValueError()
        if text:
            pages.append({"page": index, "text": text})
    if not pages or not any(any(c.isalnum() for c in p["text"]) for p in pages):
        raise ValueError()
    sys.stdout.buffer.write(json.dumps(pages, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    try:
        run()
    except (ImportError, RuntimeMissing):
        sys.exit(3)
    except Exception:
        sys.exit(2)
