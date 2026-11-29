"""Structure-aware chunking: sections/pages/paragraphs are packed up to a token budget, never mixing pages
or Markdown sections. Line ranges are preserved for citations."""
import hashlib
from dataclasses import dataclass

from .parsers import Segment
from .textnorm import approx_tokens, normalize

PIPELINE_VERSION = "chunk-1"


@dataclass
class Chunk:
    ord: int
    text: str
    norm: str
    chunk_hash: str
    page: int | None
    heading: str | None
    line_start: int | None
    line_end: int | None
    method: str

    @property
    def embed_text(self) -> str:
        return f"{self.heading}\n{self.text}" if self.heading else self.text


def _units(seg: Segment):
    """Yield (text, first_line, last_line) blocks separated by blank lines."""
    lines = seg.text.split("\n")
    base = seg.line_start or 1
    buf, first = [], None
    for i, line in enumerate(lines):
        if line.strip():
            if first is None:
                first = i
            buf.append(line)
        elif buf:
            yield "\n".join(buf), base + first, base + i - 1
            buf, first = [], None
    if buf:
        yield "\n".join(buf), base + first, base + len(lines) - 1


def _split_big(text, a, b, max_tokens):
    """Split an oversized block by lines; a single huge line is split by characters."""
    lines = text.split("\n")
    if len(lines) == 1:
        step = max(200, max_tokens * 3)
        for i in range(0, len(text), step):
            yield text[i:i + step], a, b
        return
    buf, start = [], a
    for off, line in enumerate(lines):
        if buf and approx_tokens("\n".join(buf + [line])) > max_tokens:
            yield "\n".join(buf), start, a + off - 1
            buf, start = [], a + off
        buf.append(line)
    if buf:
        yield "\n".join(buf), start, b


def chunk_segments(segments: list[Segment], max_tokens: int, overlap: int) -> list[Chunk]:
    out: list[Chunk] = []

    def emit(parts, seg):
        text = "\n\n".join(p[0] for p in parts).strip()
        if not text:
            return
        has_lines = seg.line_start is not None
        out.append(Chunk(
            ord=len(out), text=text, norm=normalize(f"{seg.heading or ''}\n{text}"),
            chunk_hash=hashlib.sha256(text.encode()).hexdigest(),
            page=seg.page, heading=seg.heading,
            line_start=parts[0][1] if has_lines else None, line_end=parts[-1][2] if has_lines else None,
            method=seg.method,
        ))

    for seg in segments:
        units = []
        for u in _units(seg):
            units.extend(_split_big(*u, max_tokens) if approx_tokens(u[0]) > max_tokens else [u])
        parts, size = [], 0
        for u in units:
            t = approx_tokens(u[0])
            if parts and size + t > max_tokens:
                emit(parts, seg)
                # carry trailing units as overlap
                carry, csize = [], 0
                for p in reversed(parts):
                    pt = approx_tokens(p[0])
                    if csize + pt > overlap:
                        break
                    carry.insert(0, p)
                    csize += pt
                parts, size = carry, csize
            parts.append(u)
            size += t
        if parts:
            emit(parts, seg)
    return out
