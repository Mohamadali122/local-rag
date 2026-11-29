"""P3 formats on the Arabic fixture set (tests/fixtures/corpus-ar) plus synthetic edge cases. Runs offline."""
import io
import zipfile
from pathlib import Path

import pytest

from app.parsers import ParseError, _structured, parse_sandboxed
from app.textnorm import normalize

AR = Path(__file__).parent / "fixtures" / "corpus-ar"


def parsed(name, **kw):
    return parse_sandboxed(AR / name, 120, **kw)


def has(segs, *facts):
    text = normalize("\n".join(s.text for s in segs))
    missing = [f for f in facts if normalize(f) not in text]
    assert not missing, f"missing {missing}"


def test_scanned_pdf_is_ocrd_per_page():
    name, segs = parsed("محضر_اجتماع_ممسوح.pdf")
    assert name == "pdf+ocr" and [s.page for s in segs] == [1, 2] and {s.method for s in segs} == {"pdf-ocr"}
    has(segs[:1], "تمديد عقد صيانة الخوادم", "سنتين", "خمسة وسبعون ألف")
    has(segs[1:], "الثالث من ديسمبر", "التحقق الثنائي")


def test_image_ocr():
    name, segs = parsed("إعلان_الصيانة.png")
    assert name == "image-ocr" and segs[0].method == "image-ocr"
    has(segs, "بوابة الموظفين", "4455", "الحادية عشرة مساء")


def test_docx_sections_and_tables():
    name, segs = parsed("سياسة_العمل_عن_بعد.docx")
    heads = [s.heading for s in segs]
    assert name == "docx" and "سياسة العمل عن بعد > الأهلية" in heads
    elig = segs[heads.index("سياسة العمل عن بعد > الأهلية")]
    has([elig], "يومين في الأسبوع", "HR-12")
    has(segs, "بدل تجهيز المكتب المنزلي (مرة واحدة) | 1500 ريال")


def test_xlsx_rows_headers_dates():
    name, segs = parsed("ميزانية_تقنية_المعلومات_2026.xlsx")
    assert name == "xlsx" and segs[0].heading.startswith("sheet: الميزانية") and segs[0].line_start == 2
    has(segs[:1], "التكلفة السنوية (ريال): 48000", "تاريخ التجديد: 2026-06-30")
    has(segs[1:], "سحابة الخليج")


def test_pptx_slides_titles_notes():
    name, segs = parsed("خطة_ترحيل_البريد.pptx")
    assert name == "pptx" and [s.page for s in segs] == [1, 2, 3] and segs[1].heading == "الجدول الزمني"
    has(segs[1:2], "15 مارس", "Notes:", "48 ساعة")


def test_python_code_split_at_definitions_with_exact_lines():
    name, segs = parsed("حساب_الرواتب.py")
    assert name == "code" and segs[0].heading is None and segs[0].line_start == 1  # module preamble
    defs = segs[1]
    assert defs.line_start == 8 and "def overtime_pay" in defs.heading
    src = (AR / "حساب_الرواتب.py").read_text(encoding="utf-8").split("\n")
    assert src[defs.line_start - 1].startswith("def hourly_rate")


def test_big_definitions_are_not_packed_and_decorators_stay_attached():
    body = "\n".join(f"    x{i} = {i}" for i in range(120))
    src = f"import os\n\n@cache\ndef big():\n{body}\n\n\nclass Small:\n    pass\n"
    segs = _structured(src, ".py")
    assert [s.heading.split("(")[0] if s.heading else None for s in segs] == [None, "def big", "class Small:"]
    assert segs[1].text.startswith("@cache") and segs[1].line_start == 3


def test_json_top_level_keys_and_csv_header():
    js = '{\n  "server": {\n    "port": 8080\n  },\n  "database": {\n    "host": "db"\n  }\n}'
    segs = _structured(js, ".json")
    assert segs[0].heading is None or segs[0].text.strip() == "{"
    assert any(s.heading and "database" in s.heading for s in segs)
    csv = _structured("name,age\nalice,3\nbob,4", ".csv")
    assert csv[0].heading == "columns: name,age"


def test_zip_bomb_guard(tmp_path):
    p = tmp_path / "bomb.docx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"<a/>" + b" " * (40 << 20))
    with pytest.raises(ParseError, match="zip bomb|too large"):
        parse_sandboxed(p, 60)


def test_xml_entities_refused(tmp_path):
    p = tmp_path / "evil.docx"
    xml = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>&e;</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", xml)
    with pytest.raises(ParseError):
        parse_sandboxed(p, 60)


def test_not_a_zip_is_a_clean_error(tmp_path):
    p = tmp_path / "fake.pptx"
    p.write_bytes(b"this is not a zip")
    with pytest.raises(ParseError, match="not a valid Office file"):
        parse_sandboxed(p, 60)


def _tesseract_pids():
    out = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                if (d / "cmdline").read_bytes().split(b"\0")[0].endswith(b"tesseract"):
                    out.append(int(d.name))
            except OSError:
                pass
    return out


def test_total_time_cap_kills_long_ocr_and_its_subprocess():
    import time
    with pytest.raises(ParseError, match="total limit"):
        parsed("محضر_اجتماع_ممسوح.pdf", max_total_s=1)
    time.sleep(0.5)
    assert _tesseract_pids() == []  # OCR process killed with the sandbox, not orphaned
