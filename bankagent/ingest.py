"""Load a results release (PDF, text or saved HTML page) into located chunks.

Every chunk has a location ("page 3" or "para 12") so that each extracted
number can be traced back to where it was found.
"""
import html
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Chunk:
    loc: str
    text: str


def _clean(text: str) -> str:
    text = text.replace(" ", " ").replace("’", "'")
    return re.sub(r"[ \t]+", " ", text)


def load(path: str) -> list[Chunk]:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        import pdfplumber
        chunks = []
        with pdfplumber.open(p) as pdf:
            for i, page in enumerate(pdf.pages, start=1):
                chunks.append(Chunk(f"page {i}", _clean(page.extract_text() or "")))
        return chunks
    raw = p.read_text(encoding="utf-8")
    if suffix in (".html", ".htm"):
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        raw = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>|</tr>", "\n", raw)
        raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    lines = [_clean(line).strip() for line in raw.splitlines()]
    return [Chunk(f"para {i}", line) for i, line in enumerate(lines, start=1) if line]


def full_text(chunks: list[Chunk]) -> str:
    return "\n".join(f"[{c.loc}]\n{c.text}" for c in chunks)


def normalise(s: str) -> str:
    """Lower-case, unify quotes and collapse whitespace, for quote matching."""
    s = s.replace("’", "'").replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def to_number(s: str) -> float:
    """'18,31,580' -> 1831580.0 (handles Indian digit grouping)."""
    return float(s.replace(",", "").strip())
