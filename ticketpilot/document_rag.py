"""Private document intake and evidence extraction for the apartment manager."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

from ticketpilot.document_generation import expanded_terms, question_terms, tokens
from ticketpilot.document_search import passages, unit_refs
from ticketpilot.document_reader import ExitCode, MAX_BYTES, MAX_PAGES, MAX_PIXELS

MAX_UPLOAD_BYTES = MAX_BYTES
_SIGNATURES = {"application/pdf": b"%PDF-", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
_OCR_SLOT = threading.BoundedSemaphore(1)


_SCAN_ERRORS = {
    ExitCode.INVALID: "The file could not be read. Open it on your device and export a fresh PDF, JPEG or PNG copy.",
    ExitCode.PASSWORD: "This PDF is password-protected or encrypted. Upload an unlocked copy.",
    ExitCode.PAGE_LIMIT: f"A PDF must contain 1 to {MAX_PAGES} pages. Split longer documents into parts.",
    ExitCode.ACTIVE_PDF: "This PDF contains a form, link, attachment or other interactive content. Export a static PDF copy and retry.",
    ExitCode.IMAGE_DIMENSIONS: f"Use an image of up to {MAX_PIXELS // 1_000_000} megapixels and at least 16 pixels on each edge.",
    ExitCode.PDF_DIMENSIONS: "A PDF page has unsupported dimensions. Export it at the original paper size and retry.",
    ExitCode.NO_TEXT: "No readable text was found. Use a clear, upright scan with all text visible.",
    ExitCode.TEXT_LIMIT: "The extracted text exceeds the search limit. Split the document into smaller parts.",
    ExitCode.PROCESSING_LIMIT: "This scan is too complex to process. Split it into parts or reduce the scan resolution.",
    ExitCode.ANIMATED_IMAGE: "The image contains multiple frames. Export a single still JPEG or PNG.",
}


class DocumentInputError(ValueError):
    """The upload cannot be safely indexed."""


class DocumentProcessingUnavailable(RuntimeError):
    """The OCR runtime is missing or busy."""


def extract_pages(data: bytes, media_type: str) -> list[dict]:
    signature = _SIGNATURES.get(media_type)
    if not signature or not isinstance(data, bytes) or not data.startswith(signature):
        raise DocumentInputError("Choose a PDF, JPEG or PNG whose contents match its file type.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise DocumentInputError("Split the document into files of 3 MiB or less.")
    if not _OCR_SLOT.acquire(blocking=False):
        raise DocumentProcessingUnavailable("Another document is being processed. Try again shortly.")
    # Keep input, extracted text, manager credentials and paths out of arguments and logs.
    allow = {"SYSTEMROOT", "WINDIR", "PATH", "TESSDATA_PREFIX", "LD_LIBRARY_PATH", "LANG"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allow}
    env.update(OMP_THREAD_LIMIT="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    try:
        worker = Path(__file__).with_name("document_reader.py")
        result = subprocess.run([sys.executable, "-I", str(worker), media_type], input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, timeout=16, check=False)
    except subprocess.TimeoutExpired:
        raise DocumentInputError("This scan took too long. Split the file or use a clearer scan.") from None
    except OSError:
        raise DocumentProcessingUnavailable("Document processing is temporarily unavailable.") from None
    finally:
        _OCR_SLOT.release()
    if result.returncode == ExitCode.RUNTIME_UNAVAILABLE:
        raise DocumentProcessingUnavailable("The OCR runtime needs configuration.")
    if result.returncode < 0:
        raise DocumentInputError(_SCAN_ERRORS[ExitCode.PROCESSING_LIMIT])
    if result.returncode:
        raise DocumentInputError(_SCAN_ERRORS.get(result.returncode, _SCAN_ERRORS[ExitCode.INVALID]))
    if len(result.stdout) > 500_000:
        raise DocumentInputError(_SCAN_ERRORS[ExitCode.TEXT_LIMIT])
    try:
        return json.loads(result.stdout)
    except (UnicodeError, ValueError):
        raise DocumentProcessingUnavailable("The OCR runtime returned an unreadable result.") from None


def answer_question(question, documents):
    if len(question) > 500:
        raise DocumentInputError("Keep the question under 501 characters.")
    units = unit_refs(question)
    terms = question_terms(question) - units
    expanded = expanded_terms(terms)
    specific = terms - {"lease", "contract", "agreement", "kontrata", "rental", "term", "tenant",
                        "monthly", "amount", "name", "allow", "allowed", "much"}
    required = expanded_terms(specific) if specific else expanded
    corpus = []
    frequency = Counter()
    for doc in documents:
        if units and doc["unit"].casefold() not in units:
            continue
        for page in doc["pages"]:
            for quote in passages(page["text"]):
                overlap = tokens(quote) & expanded
                # Don't return a generic lease or rent heading for an absent clause.
                if not overlap & required:
                    continue
                frequency.update(overlap)
                corpus.append((doc, page["page"], quote, overlap))
    ranked = []
    for doc, page, quote, overlap in corpus:
        score = sum(math.log1p(len(corpus) / frequency[word]) * (2 if word in terms else 1)
                    for word in sorted(overlap))
        ranked.append((score, doc, page, quote))
    ranked.sort(key=lambda item: item[0], reverse=True)
    sources = []
    seen = set()
    for _, doc, page, quote in ranked:
        key = (doc["id"], page)
        if key in seen:
            continue
        seen.add(key)
        sources.append({k: doc[k] for k in ("id", "unit", "status", "title")} | {"page": page, "quote": quote})
        if len(sources) == 4:
            break
    if not sources:
        return {"mode": "no_match", "answer": "No matching text found. Try a term from the scan or select Summarize beside a file.", "sources": []}
    lines = []
    for i, src in enumerate(sources, 1):
        former = " (moved out)" if src["status"] == "moved_out" else ""
        lines.append(f'[{i}] Unit {src["unit"]}{former}: {src["quote"]}')
    return {"mode": "extractive", "answer": "\n".join(lines), "sources": sources}
