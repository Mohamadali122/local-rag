import os
import time

import pytest

from app.parsers import ParseError, parse_sandboxed
from conftest import make_pdf


def test_pdf_pages_extracted(tmp_path):
    p = tmp_path / "r.pdf"
    p.write_bytes(make_pdf(["Invoice 4471 total due", "Second page about replication"]))
    name, segs = parse_sandboxed(p, 20)
    assert name == "pdf"
    assert [s.page for s in segs] == [1, 2]
    assert "Invoice 4471" in segs[0].text and segs[0].method == "pdf-text"


def test_corrupt_pdf_is_reported_not_raised_into_app(tmp_path):
    p = tmp_path / "bad.pdf"
    p.write_bytes(b"%PDF-1.4 garbage" * 10)
    with pytest.raises(ParseError):
        parse_sandboxed(p, 20)


def test_binary_file_with_text_extension_rejected(tmp_path):
    p = tmp_path / "x.txt"
    p.write_bytes(b"MZ\x00\x00\x01binary")
    with pytest.raises(ParseError, match="binary"):
        parse_sandboxed(p, 20)


def test_hung_parser_is_killed(tmp_path):
    fifo = tmp_path / "hang.txt"
    os.mkfifo(fifo)  # opening for read blocks forever: simulates a parser hang
    t0 = time.time()
    with pytest.raises(ParseError, match="timeout"):
        parse_sandboxed(fifo, 2)
    assert time.time() - t0 < 10
