"""Private document intake and evidence extraction for the apartment manager."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

from ticketpilot.document_generation import RELATED, tokens

MAX_UPLOAD_BYTES = 3 * 1024 * 1024
_SIGNATURES = {"application/pdf": b"%PDF-", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
_OCR_SLOT = threading.BoundedSemaphore(1)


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
    if result.returncode == 3:
        raise DocumentProcessingUnavailable("The OCR runtime needs configuration.")
    if result.returncode or len(result.stdout) > 500_000:
        raise DocumentInputError("Upload a readable, static PDF or image. Split long documents into smaller files.")
    try:
        return json.loads(result.stdout)
    except (UnicodeError, ValueError):
        raise DocumentProcessingUnavailable("The OCR runtime returned an unreadable result.") from None


def passages(text):
    """Group adjacent short lines such as a form label and its value."""
    lines = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n+", text)
    for index, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        if len(line) <= 42 and index + 1 < len(lines) and not line.endswith((".", "!", "?")):
            line += " " + lines[index + 1].strip()
        # Preserve words at passage boundaries, including in long OCR paragraphs.
        words, length = [], 0
        for word in line.split():
            if words and length + len(word) > 480:
                yield " ".join(words)
                words, length = [], 0
            words.append(word[:480])
            length += len(words[-1]) + 1
        if words:
            yield " ".join(words)


def answer_question(question, documents):
    terms = tokens(question)
    if len(question) > 500:
        raise DocumentInputError("Keep the question under 501 characters.")
    unit_refs = set(re.findall(r"\b[1-3][abc]\b", question.casefold()))
    terms -= unit_refs | {"unit", "tenant", "document", "documents", "show", "tell"}
    expanded = terms.copy()
    for group in RELATED:
        if group & terms:
            expanded.update(group)
    corpus = []
    frequency = Counter()
    for doc in documents:
        if unit_refs and doc["unit"].casefold() not in unit_refs:
            continue
        for page in doc["pages"]:
            for quote in passages(page["text"]):
                words = tokens(quote)
                overlap = words & expanded
                frequency.update(overlap)
                corpus.append((doc, page["page"], quote, overlap))
    ranked = []
    for doc, page, quote, overlap in corpus:
        if not overlap:
            continue
        score = sum(math.log1p(len(corpus) / frequency[word]) * (2 if word in terms else 1)
                    for word in overlap)
        # A generic document noun by itself does not answer a question about an absent clause.
        specific = terms - {"lease", "contract", "agreement", "kontrata", "rental"}
        if specific and not (specific & overlap or any(g & specific and g & overlap for g in RELATED)):
            continue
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
        return {"mode": "no_match", "answer": "I could not find a supporting passage in the selected documents.", "sources": []}
    lines = []
    for i, src in enumerate(sources, 1):
        former = " (moved out)" if src["status"] == "moved_out" else ""
        lines.append(f'[{i}] Unit {src["unit"]}{former}: {src["quote"]}')
    return {"mode": "extractive", "answer": "\n".join(lines), "sources": sources}
