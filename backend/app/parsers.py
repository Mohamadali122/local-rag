"""Format parsers. Every file is untrusted: parsed in a separate process with an idle timeout, a total time cap,
CPU and address-space limits, and never executed.

Formats: text and source code (structure-aware boundaries for common languages and configs), Markdown (heading-aware),
PDF (text layer; pages without one are OCR'd), images (OCR), DOCX / XLSX / PPTX (Office Open XML).
OCR = Tesseract with the 'best' models for Arabic, English and French (TESSDATA_PREFIX in the image)."""
import multiprocessing as mp
import os
import re
import subprocess
import time
import zipfile
from dataclasses import dataclass, asdict
from pathlib import Path, PurePosixPath

PARSER_VERSION = "3"

CODE_EXT = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cs",
    ".rb", ".php", ".sh", ".ps1", ".sql",
}
TEXT_EXT = CODE_EXT | {
    ".txt", ".log", ".ini", ".cfg", ".conf", ".toml", ".env.example",
    ".css", ".html", ".htm", ".xml", ".json", ".yaml", ".yml", ".csv", ".tsv",
}
MD_EXT = {".md", ".markdown"}
PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
OFFICE_EXT = {".docx", ".xlsx", ".pptx"}
SUPPORTED = TEXT_EXT | MD_EXT | PDF_EXT | IMAGE_EXT | OFFICE_EXT

OCR_MIN_CHARS = 20          # a PDF page with fewer text-layer characters is treated as scanned
OCR_DPI = 300
ZIP_MAX_BYTES = 300 << 20   # total uncompressed size allowed for an Office file (zip-bomb guard)
ZIP_MAX_RATIO = 200         # per-member compression ratio above which a large member is refused
XLSX_MAX_CELLS = 2_000_000


@dataclass
class Segment:
    text: str
    line_start: int | None = None   # 1-based line of first line of text (row number for spreadsheets)
    page: int | None = None         # PDF page / slide number
    heading: str | None = None
    method: str = "text"


class ParseError(Exception):
    pass


def _noop(*_):
    pass


def _decode(data: bytes) -> str:
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ParseError("binary content in text file")
    for enc in ("utf-8-sig", "utf-16"):
        try:
            if enc == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")  # ponytail: no charset sniffing; add when cp1256/latin-1 files show up mangled


# ---------------------------------------------------------------- text and code: structure-aware boundaries
_C_LIKE = r"^[ \t]{0,4}(?:(?:public|private|protected|internal|static|final|abstract|override|virtual|async|sealed|partial|export|default)\s+)*" \
          r"(?:class|interface|enum|struct|record)\s+(\w+)"
_C_FUNC = r"^[ \t]{0,4}(?:(?:public|private|protected|internal|static|final|abstract|override|virtual|async|inline|extern|const)\s+)+[\w<>\[\],.*&? ]+?\s+\*?(\w+)\s*\([^;]*$"
_BOUNDARY = {
    ".py": r"^(?:async\s+def|def|class)\s+(\w+)",
    ".js": r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\*?|class|interface|type|enum)\s+(\w+)|^(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=",
    ".go": r"^func\s+(?:\([^)]*\)\s*)?(\w+)|^type\s+(\w+)",
    ".rs": r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl|mod)\s+([\w<>]+)",
    ".rb": r"^\s{0,2}(?:def|class|module)\s+([\w.:?!]+)",
    ".php": r"^\s{0,4}(?:(?:abstract|final|public|private|protected|static)\s+)*(?:function|class|interface|trait)\s+(\w+)",
    ".sh": r"^(?:function\s+)?([\w-]+)\s*\(\)\s*\{?|^function\s+([\w-]+)",
    ".ps1": r"^function\s+([\w-]+)",
    ".sql": r"(?i)^(?:CREATE|ALTER)\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE|INDEX|TRIGGER|SCHEMA)\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.\"`]+)",
    ".yaml": r"^([^\s#:-][^:#]*?)\s*:(?:\s|$)",
    ".toml": r"^\[\[?([^\]]+)\]",
    ".java": _C_LIKE + "|" + _C_FUNC,
    ".c": r"^(?:[A-Za-z_][\w \t*&:<>,]*?\s\**)?(\w+)\s*\([^;]*$|^(?:struct|enum|union|class|namespace)\s+(\w+)",
}
for _alias, _base in {".mjs": ".js", ".cjs": ".js", ".ts": ".js", ".tsx": ".js", ".jsx": ".js", ".yml": ".yaml",
                      ".ini": ".toml", ".cfg": ".toml", ".conf": ".toml", ".cs": ".java", ".h": ".c", ".cpp": ".c",
                      ".hpp": ".c"}.items():
    _BOUNDARY[_alias] = _BOUNDARY[_base]
_BOUNDARY = {k: re.compile(v) for k, v in _BOUNDARY.items()}
_COMMENT_PREFIX = ("#", "//", "--", "/*", "*", "@", "///", "<#")
PACK_TOKENS = 300  # consecutive small definitions are packed into one segment up to roughly this size


def _approx_tokens(s: str) -> int:
    return max(int(len(re.findall(r"\w+|[^\w\s]", s)) * 1.3), len(s) // 4) + 1


def _json_boundary(lines: list[str]):
    """Top-level keys of pretty-printed JSON: key lines at the smallest indentation that has more than one key."""
    keys = [(i, len(m.group(1)), m.group(2)) for i, ln in enumerate(lines) if (m := re.match(r'^(\s+)"([^"]{1,120})"\s*:', ln))]
    if not keys:
        return {}
    for indent in sorted({k[1] for k in keys}):
        level = {i: name for i, ind, name in keys if ind == indent}
        if len(level) > 1:
            return level
    return {}


def _structured(text: str, ext: str) -> list[Segment]:
    """Split at top-level definitions / sections so chunks follow the file's structure. Line numbers stay exact;
    leading comments and decorators stay with their definition; small neighbours are packed together."""
    lines = text.split("\n")
    if ext == ".json":
        starts = _json_boundary(lines)
    elif ext in (".csv", ".tsv"):
        header = lines[0].strip()[:300] if lines else ""
        return [Segment(text, line_start=1, heading=f"columns: {header}" if header else None)]
    elif ext in _BOUNDARY:
        rx = _BOUNDARY[ext]
        starts = {}
        for i, ln in enumerate(lines):
            m = rx.match(ln)
            if m and (ext in (".py", ".yaml", ".toml", ".sql") or not ln.rstrip().endswith(";")):  # skip C prototypes
                starts[i] = ln.strip()[:100]
    else:
        return [Segment(text, line_start=1)]
    if not starts:
        return [Segment(text, line_start=1)]

    bounds = {}
    for i, head in starts.items():  # pull attached comments/decorators above a definition into it
        j = i
        while j > 0 and lines[j - 1].strip() and lines[j - 1].lstrip().startswith(_COMMENT_PREFIX) and (j - 1) not in starts:
            j -= 1
        bounds[j] = head
    order = sorted(bounds)
    blocks = []
    if order[0] > 0:
        blocks.append((0, order[0], None))  # preamble: imports, module docstring, constants
    for a, b in zip(order, order[1:] + [len(lines)]):
        blocks.append((a, b, bounds[a]))

    segs: list[Segment] = []
    cur = None  # [start, end, [headings], tokens]
    for a, b, head in blocks:
        body = "\n".join(lines[a:b])
        t = _approx_tokens(body)
        if cur and head and cur[2] and cur[3] + t <= PACK_TOKENS:
            cur[1], cur[3] = b, cur[3] + t
            cur[2].append(head)
            continue
        if cur:
            segs.append(cur)
        cur = [a, b, [head] if head else [], t]
    segs.append(cur)
    out = []
    for a, b, heads, _ in segs:
        body = "\n".join(lines[a:b])
        if body.strip():
            head = " · ".join(heads)[:200] if heads else None
            out.append(Segment(body, line_start=a + 1, heading=head))
    return out


def _parse_text(path: Path) -> list[Segment]:
    ext = path.suffix.lower()
    return _structured(_decode(path.read_bytes()), ext)


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _parse_markdown(path: Path) -> list[Segment]:
    lines = _decode(path.read_bytes()).splitlines()
    segs: list[Segment] = []
    stack: list[str] = []
    buf: list[str] = []
    start = 1
    in_fence = False

    def flush(next_start):
        nonlocal buf, start
        body = buf[1:] if buf and _HEADING.match(buf[0]) else buf
        if any(s.strip() for s in body):  # heading-only sections add no evidence; children keep the heading path
            segs.append(Segment("\n".join(buf), line_start=start, heading=" > ".join(stack) or None))
        buf, start = [], next_start

    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m:
            flush(i)
            level = len(m.group(1))
            stack[:] = stack[: level - 1] + [m.group(2)]
        buf.append(line)
    flush(len(lines) + 1)
    return segs


# ---------------------------------------------------------------- OCR
def _tesseract(src: str, langs: str, stdin: bytes | None = None, dpi: int | None = None) -> str:
    cmd = ["tesseract", src, "stdout", "-l", langs, "--oem", "1", "--psm", "3"]
    if dpi:
        cmd += ["--dpi", str(dpi)]
    r = subprocess.run(cmd, input=stdin, capture_output=True, timeout=600, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    if r.returncode != 0:
        raise ParseError(f"OCR failed: {r.stderr.decode(errors='replace').strip()[-200:]}")
    return r.stdout.decode("utf-8", errors="replace")


def _clean_ocr(text: str) -> str:
    text = text.replace("\r", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_image(path: Path, langs: str, progress) -> list[Segment]:
    # A multi-page TIFF comes back as pages separated by form feeds.
    pages = _tesseract(str(path), langs).split("\f")
    progress(len(pages))
    return [Segment(t, page=i if len(pages) > 1 else None, method="image-ocr")
            for i, p in enumerate(pages, 1) if (t := _clean_ocr(p))]


def _ocr_pdf_page(page, langs: str) -> str:
    import numpy as np
    rgb = page.render(scale=OCR_DPI / 72).to_numpy()
    gray = rgb[..., :3].mean(axis=2).astype(np.uint8) if rgb.ndim == 3 else rgb.astype(np.uint8)
    h, w = gray.shape
    pgm = f"P5\n{w} {h}\n255\n".encode() + gray.tobytes()  # raw greyscale image, read by Tesseract from stdin
    return _clean_ocr(_tesseract("stdin", langs, stdin=pgm, dpi=OCR_DPI))


def _has_image(page) -> bool:
    import pypdfium2.raw as pdfium_c
    return any(o.type == pdfium_c.FPDF_PAGEOBJ_IMAGE for o in page.get_objects(max_depth=3))


def _parse_pdf(path: Path, langs: str, progress) -> list[Segment]:
    import pypdfium2 as pdfium  # imported in the child process only

    segs = []
    pdf = pdfium.PdfDocument(str(path))
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            tp = page.get_textpage()
            text = tp.get_text_range().replace("\r\n", "\n").replace("\r", "\n")
            tp.close()
            chars = len(re.sub(r"\s", "", text))
            if chars >= OCR_MIN_CHARS or not _has_image(page):
                if chars:
                    segs.append(Segment(text, page=i + 1, method="pdf-text"))
            else:  # little or no text layer but an image on the page: a scan, OCR it
                ocr = _ocr_pdf_page(page, langs)
                if ocr:
                    segs.append(Segment(ocr, page=i + 1, method="pdf-ocr"))
            page.close()
            progress(i + 1)
    finally:
        pdf.close()
    return segs


# ---------------------------------------------------------------- Office Open XML
_NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
_W = "{%s}" % _NS["w"]


def _open_zip(path: Path) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise ParseError(f"not a valid Office file: {e}")
    total = 0
    for info in z.infolist():
        total += info.file_size
        if info.file_size > (10 << 20) and info.file_size > ZIP_MAX_RATIO * max(info.compress_size, 1):
            raise ParseError("refused: suspicious compression ratio (zip bomb guard)")
    if total > ZIP_MAX_BYTES:
        raise ParseError("refused: uncompressed content too large")
    return z


def _xml(z: zipfile.ZipFile, name: str):
    from defusedxml.ElementTree import fromstring  # no entities, no external references
    try:
        return fromstring(z.read(name))
    except KeyError:
        return None


def _docx_para_text(p) -> str:
    out = []
    for node in p.iter():
        tag = node.tag
        if tag == _W + "t":
            out.append(node.text or "")
        elif tag == _W + "tab":
            out.append("\t")
        elif tag in (_W + "br", _W + "cr"):
            out.append("\n")
    return "".join(out)


def _parse_docx(path: Path) -> list[Segment]:
    z = _open_zip(path)
    doc = _xml(z, "word/document.xml")
    if doc is None:
        raise ParseError("not a Word document (word/document.xml missing)")
    # Heading level per style id from styles.xml (style ids are localised in some Word versions; names are not).
    levels: dict[str, int] = {}
    styles = _xml(z, "word/styles.xml")
    if styles is not None:
        for st in styles.iter(_W + "style"):
            sid = st.get(_W + "styleId")
            name = (st.find("w:name", _NS).get(_W + "val") if st.find("w:name", _NS) is not None else "").lower()
            lvl = st.find("w:pPr/w:outlineLvl", _NS)
            if m := re.fullmatch(r"heading (\d)", name):
                levels[sid] = int(m.group(1))
            elif name == "title":
                levels[sid] = 1
            elif lvl is not None:
                levels[sid] = int(lvl.get(_W + "val", "8")) + 1

    segs: list[Segment] = []
    stack: list[str] = []
    buf: list[str] = []

    def flush():
        if any(b.strip() for b in buf):
            segs.append(Segment("\n".join(buf), heading=" > ".join(stack) or None, method="docx"))
        buf.clear()

    body = doc.find("w:body", _NS)
    for el in list(body if body is not None else []):
        if el.tag == _W + "p":
            text = _docx_para_text(el)
            ps = el.find("w:pPr/w:pStyle", _NS)
            ol = el.find("w:pPr/w:outlineLvl", _NS)
            level = levels.get(ps.get(_W + "val")) if ps is not None else None
            if level is None and ol is not None:
                level = int(ol.get(_W + "val", "8")) + 1
            if level and level <= 6 and text.strip():
                flush()
                stack[:] = stack[: level - 1] + [text.strip()[:120]]
            elif text.strip():
                buf.append(text)
        elif el.tag == _W + "tbl":
            for tr in el.iter(_W + "tr"):
                cells = [" ".join(_docx_para_text(p) for p in tc.iter(_W + "p")).strip() for tc in tr.iter(_W + "tc")]
                if any(cells):
                    buf.append(" | ".join(cells))
            buf.append("")
    flush()
    for part, title in (("word/footnotes.xml", "Footnotes"), ("word/endnotes.xml", "Endnotes")):
        x = _xml(z, part)
        if x is not None:
            notes = [t for p in x.iter(_W + "p") if (t := _docx_para_text(p).strip())]
            if notes:
                segs.append(Segment("\n".join(notes), heading=title, method="docx"))
    return segs


def _cell(v) -> str:
    import datetime
    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        return v.date().isoformat() if v.time() == datetime.time() else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, (datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _parse_xlsx(path: Path, progress) -> list[Segment]:
    _open_zip(path).close()  # bomb guard before openpyxl reads it
    from openpyxl import load_workbook
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise ParseError(f"not a readable spreadsheet: {type(e).__name__}")
    segs, cells = [], 0
    try:
        for si, ws in enumerate(wb.worksheets, 1):
            header: list[str] | None = None
            lines: list[str] = []
            first_row = None
            for r_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                vals = [_cell(v) for v in row]
                cells += len(vals)
                if cells > XLSX_MAX_CELLS:
                    raise ParseError(f"spreadsheet larger than {XLSX_MAX_CELLS} cells")
                if not any(vals):
                    continue
                if header is None and all(isinstance(v, str) for v in row if v is not None):
                    header = vals  # first non-empty all-text row = column names
                    first_row = r_idx + 1
                    continue
                if first_row is None:
                    first_row = r_idx
                while len(lines) < r_idx - first_row:  # blank line per skipped row: line offset = row number
                    lines.append("")
                lines.append(" | ".join(f"{header[i]}: {v}" if header and i < len(header) and header[i] else v
                                        for i, v in enumerate(vals) if v))
            if any(l.strip() for l in lines):
                head = f"sheet: {ws.title}" + (f" (columns: {', '.join(h for h in header if h)[:200]})" if header else "")
                segs.append(Segment("\n".join(lines), line_start=first_row, heading=head, method="xlsx"))
            progress(si)
    finally:
        wb.close()
    return segs


def _rels(z, part: str) -> dict[str, str]:
    """Relationship id -> target part path for one OOXML part."""
    p = PurePosixPath(part)
    x = _xml(z, str(p.parent / "_rels" / (p.name + ".rels")))
    out = {}
    for r in (x.iter("{%s}Relationship" % _NS["rel"]) if x is not None else []):
        target = r.get("Target", "")
        out[r.get("Id")] = os.path.normpath(str(p.parent / target)).replace("\\", "/") if not target.startswith("/") else target[1:]
    return out


def _pptx_texts(x, skip_types=("sldNum", "dt", "ftr", "hdr")) -> tuple[str | None, list[str]]:
    title, texts = None, []
    for sp in x.iter("{%s}sp" % _NS["p"]):
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", _NS)
        ptype = ph.get("type") if ph is not None else None
        if ptype in skip_types:
            continue
        paras = ["".join(t.text or "" for t in p.iter("{%s}t" % _NS["a"])) for p in sp.iter("{%s}p" % _NS["a"])]
        paras = [p for p in paras if p.strip()]
        if ptype in ("title", "ctrTitle") and paras and title is None:
            title = " ".join(paras)[:200]
        else:
            texts.extend(paras)
    for tbl in x.iter("{%s}tbl" % _NS["a"]):
        for tr in tbl.iter("{%s}tr" % _NS["a"]):
            cells = ["".join(t.text or "" for t in tc.iter("{%s}t" % _NS["a"])).strip() for tc in tr.iter("{%s}tc" % _NS["a"])]
            if any(cells):
                texts.append(" | ".join(cells))
    return title, texts


def _parse_pptx(path: Path, progress) -> list[Segment]:
    z = _open_zip(path)
    pres = _xml(z, "ppt/presentation.xml")
    if pres is None:
        raise ParseError("not a PowerPoint file (ppt/presentation.xml missing)")
    rels = _rels(z, "ppt/presentation.xml")
    segs = []
    for n, sid in enumerate(pres.iter("{%s}sldId" % _NS["p"]), 1):
        part = rels.get(sid.get("{%s}id" % _NS["r"]))
        x = _xml(z, part) if part else None
        if x is None:
            continue
        title, texts = _pptx_texts(x)
        notes_part = next((t for t in _rels(z, part).values() if "notesSlide" in t), None)
        nx = _xml(z, notes_part) if notes_part else None
        if nx is not None:
            _, notes = _pptx_texts(nx, skip_types=("sldNum", "dt", "ftr", "hdr", "sldImg"))
            if notes:
                texts += ["Notes:"] + notes
        if title or texts:
            segs.append(Segment("\n".join(([title] if title else []) + texts), page=n,
                                heading=title or f"slide {n}", method="pptx"))
        progress(n)
    return segs


# ---------------------------------------------------------------- dispatch + sandbox
def parse(path: Path, ocr_langs: str = "ara+eng+fra", progress=_noop) -> tuple[str, list[Segment]]:
    ext = path.suffix.lower()
    if ext in PDF_EXT:
        segs = _parse_pdf(path, ocr_langs, progress)
        return ("pdf+ocr" if any(s.method == "pdf-ocr" for s in segs) else "pdf"), segs
    if ext in IMAGE_EXT:
        return "image-ocr", _parse_image(path, ocr_langs, progress)
    if ext == ".docx":
        return "docx", _parse_docx(path)
    if ext == ".xlsx":
        return "xlsx", _parse_xlsx(path, progress)
    if ext == ".pptx":
        return "pptx", _parse_pptx(path, progress)
    if ext in MD_EXT:
        return "markdown", _parse_markdown(path)
    if ext in TEXT_EXT:
        return ("code" if ext in CODE_EXT else "text"), _parse_text(path)
    raise ParseError(f"unsupported extension {ext}")


def _child(path_str: str, conn, cpu_s: int, mem_mb: int, ocr_langs: str) -> None:
    try:
        os.setpgrp()  # own process group: the parent kills it whole, so an OCR subprocess cannot outlive a timeout
    except OSError:
        pass
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        if mem_mb:  # inherited by the OCR subprocess too
            resource.setrlimit(resource.RLIMIT_AS, (mem_mb << 20, mem_mb << 20))
    except Exception:
        pass
    try:
        name, segs = parse(Path(path_str), ocr_langs, progress=lambda i: conn.send(("progress", i)))
        conn.send(("ok", name, [asdict(s) for s in segs]))
    except MemoryError:
        conn.send(("error", "MemoryError", f"exceeded the {mem_mb} MB parser memory limit"))
    except Exception as e:  # report, never raise across the process boundary
        conn.send(("error", type(e).__name__, str(e)[:300]))
    finally:
        conn.close()


def _kill_group(p) -> None:
    """SIGKILL the child's whole process group (child + any tesseract it started). Group id = child pid (setpgrp).
    Falls back to the child alone if it exited or had not yet created its group."""
    if p.pid is None:
        return
    try:
        if os.getpgid(p.pid) == p.pid:
            os.killpg(p.pid, 9)
            return
    except (OSError, AttributeError):  # already gone, or no process groups (non-POSIX dev run)
        pass
    if p.is_alive():
        p.terminate()


_ctx = mp.get_context("forkserver") if "forkserver" in mp.get_all_start_methods() else mp.get_context("spawn")


def parse_sandboxed(path: Path, timeout_s: float, max_total_s: float = 1800, mem_mb: int = 1536,
                    ocr_langs: str = "ara+eng+fra") -> tuple[str, list[Segment]]:
    """Parse in a child process. It must report progress (a page, a slide, a sheet) at least every timeout_s and
    finish within max_total_s, else it is killed: a hung parser or a slow OCR job cannot take the app down."""
    parent, child = _ctx.Pipe(duplex=False)
    p = _ctx.Process(target=_child, args=(str(path), child, int(max_total_s) + 1, mem_mb, ocr_langs), daemon=True)
    p.start()
    child.close()
    end = time.monotonic() + max_total_s
    try:
        while True:
            wait = min(timeout_s, end - time.monotonic())
            if wait <= 0:
                raise ParseError(f"parser exceeded the total limit of {max_total_s:.0f}s")
            if not parent.poll(wait):
                if time.monotonic() >= end - 0.05:
                    raise ParseError(f"parser exceeded the total limit of {max_total_s:.0f}s")
                raise ParseError(f"parser timeout: no progress for {timeout_s:.0f}s")
            try:
                msg = parent.recv()
            except EOFError:
                raise ParseError(f"parser crashed (exit code {p.exitcode})")
            if msg[0] != "progress":
                break
    finally:
        _kill_group(p)
        p.join(5)
        if p.is_alive():
            p.kill()
        parent.close()
    if msg[0] != "ok":
        raise ParseError(f"{msg[1]}: {msg[2]}")
    return msg[1], [Segment(**s) for s in msg[2]]
