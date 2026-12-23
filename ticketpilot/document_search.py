"""Manager-only catalog lookups and extractive summaries over authorized page text."""
from __future__ import annotations

import re
import unicodedata


# Normalize the name for comparison only. Preserve the stored filename and the original quotes.
def normalized(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\.jpeg\b", ".jpg", " ".join(value.split()))


EXTENSION = re.compile(r"\.(?:pdf|jpg|png)\b")
UNIT = re.compile(r"\b(?:unit\s*#?\s*)?([0-9]{1,2})[\s-]*([a-z])\b", re.I)
INVENTORY = re.compile(
    r"\b(?:documents?|docs?|files?|scans?|uploads?|attachments?|dokumento|na-upload|naka-upload)\b"
)
LIST_WORDS = set("""a all an and are available ba can catalog current currently do documents document docs doc
    files file for former from give have here how i in inventory is list me my of on our please scans scan
    see show stored tenant tenants resident residents occupant occupants tenancy the there these this to unit units upload uploaded uploads vault
    what which you your we with many attachments attachment any moved out active past
    ano anong anu ang akin ko kami mayroon meron merong may nandito na naka ninyo yung ito nandoon inupload mga dokumento sa ng natin
    paki pakita ipakita po ilang lahat nakasave nalagay niyo""".split())


def unit_refs(question):
    return {number + letter.lower() for number, letter in UNIT.findall(question)}


def tenancy_filter(question):
    """Only apply explicit tenant qualifiers, never infer a move-out from a date."""
    text = normalized(question)
    former = re.search(r"\b(?:former|past|moved[ -]out) (?:tenants?|residents?|occupants?)\b", text)
    current = re.search(r"\b(?:current|active) (?:tenants?|residents?|occupants?)\b", text)
    if bool(former) == bool(current):
        return "all"
    return "moved_out" if former else "active"


def inventory_question(question):
    text = UNIT.sub(" ", normalized(question))
    words = set(re.findall(r"[^\W_]+", text))
    return bool(INVENTORY.search(text)) and not (words - LIST_WORDS)


def filename_query(question, records):
    """Resolve a full filename before parsing unit labels inside it. Never guess a missing file."""
    text = normalized(question)
    if not EXTENSION.search(text):
        return None, text
    matches = []
    for doc in records:
        name = normalized(doc["title"])
        # Whitespace inside filenames is allowed. Prefer the longest match (e.g. rent vs June rent).
        if not name or not EXTENSION.search(name):
            continue
        match = re.search(r"(?<![\w.-])" + re.escape(name) + r"(?!\w)", text)
        if match:
            prefix = text[:match.start()].strip(" \"'“‘(`")
            if not prefix or re.search(r"\b(?:is|s|does|about|of|in|from|for|file|document|scan|"
                                       r"named|called|summari[sz]e|explain|describe|ng|ang|sa|yung|ito)\s*:?$", prefix):
                matches.append((len(name), match, doc))
    if not matches:
        return [], text
    _, longest, _ = max(matches, key=lambda item: item[0])
    remainder = text[:longest.start()] + " " + text[longest.end():]
    if EXTENSION.search(remainder):
        return [], remainder
    return [doc for _, match, doc in matches if match.span() == longest.span()], remainder


def overview_question(question):
    text = UNIT.sub(" ", normalized(question))
    words = set(re.findall(r"[^\W_]+", text))
    return not (words - LIST_WORDS - {
        "about", "brief", "briefly", "contains", "content", "contents", "describe", "does", "explain",
        "inside", "its", "it", "overview", "provide", "say", "says", "summarise", "summarize",
        "summary", "tell", "s", "tungkol", "saan", "laman", "nito", "ito", "pakiusap",
        "ibuod", "buod", "nakasulat", "ang", "yung", "ng", "nasa",
    })


def listing(records, *, ambiguous=False):
    items = [{k: doc[k] for k in ("id", "unit", "title", "status", "uploaded_at")} for doc in records]
    items.sort(key=lambda doc: doc["uploaded_at"], reverse=True)
    if ambiguous:
        message = "Several files have this name. Choose the right file below or narrow the unit and tenancy filters."
    elif items:
        message = f"{len(items)} " + ("document" if len(items) == 1 else "documents") + " in this selection."
    else:
        message = "No documents in this selection. Check the filters or upload a file first."
    return {"mode": "inventory", "answer": message, "documents": items, "sources": []}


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


def overview(doc):
    """Pick short, distinct blocks spread across pages. Never infer an amount, identity or legal status."""
    blocks = []
    seen = set()
    for page in doc["pages"]:
        for index, quote in enumerate(passages(page["text"])):
            key = normalized(quote)
            if key in seen or not any(char.isalpha() for char in key):
                continue
            seen.add(key)
            # Keep the opening text, headings, dated clauses and amounts ahead of boilerplate.
            score = 5 * (index == 0) + 2 * bool(re.search(r"\d", key)) + min(len(quote), 100) / 100
            if re.search(r"\b(lease|agreement|receipt|rent|contract|renewal|term|tenant|lessee|deposit|"
                         r"expires?|payment|cheque|check|due|notice|invoice|kontrata|upa|bayad|resibo)\b", key):
                score += 3
            blocks.append((score, page["page"], index, quote))
    selected = []
    for _, page, index, quote in sorted(blocks, key=lambda row: -row[0]):
        if any(p == page and (quote in q or q in quote) for p, _, q in selected):
            continue
        selected.append((page, index, quote))
        if len(selected) == 4:
            break
    sources = [{k: doc[k] for k in ("id", "unit", "status", "title")} | {"page": page, "quote": quote}
               for page, _, quote in sorted(selected)]
    if not sources:
        return {"mode": "no_match", "answer": "There is too little readable text to summarize. "
                "Open the original or upload a clearer scan.", "sources": []}
    topics = []
    for label, pattern in (
        ("Lease or tenancy", r"lease|rental agreement|tenancy|lessee|kontrata|umuupa"),
        ("Rent or payment", r"rent|rental|payment|receipt|cheque|tseke|bayad|upa|resibo"),
        ("Deposit", r"deposit|deposits|deposito"),
        ("Renewal", r"renewal|renew|extension"),
        ("Repairs", r"repair|repairs|maintenance|pagkukumpuni"),
        ("Utilities", r"water|electricity|utility|utilities|tubig|kuryente"),
    ):
        for ref, source in enumerate(sources, 1):
            if re.search(r"\b(?:" + pattern + r")\b", normalized(source["quote"])):
                topics.append(f"{label} [{ref}]")
                break
    summary = "Topics in the scan: " + " · ".join(topics) if topics else "Key excerpts from the selected file."
    return {"mode": "overview", "answer": summary, "sources": sources}
