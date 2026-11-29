from app.chunking import chunk_segments
from app.parsers import Segment
from app.textnorm import normalize


def test_arabic_normalization_matches_with_and_without_diacritics():
    assert normalize("الْمَدْرَسَةُ") == normalize("المدرسة")
    assert normalize("أحمد") == normalize("احمد") == normalize("إحمد")
    assert normalize("مدرسة") == normalize("مدرسه")      # taa marbuta
    assert normalize("كـــتاب") == normalize("كتاب")       # tatweel


def test_french_accents_and_case():
    assert normalize("Événement Réplication") == "evenement replication"


def test_markdown_sections_keep_headings_and_lines(tmp_path):
    from app.parsers import parse
    p = tmp_path / "a.md"
    p.write_text("# Empty\n# Title\nintro\n\n## Replication\nuses WAL shipping\n```\n# not a heading\n```\n## Backups\nnightly\n", encoding="utf-8")
    _, segs = parse(p)
    heads = [s.heading for s in segs]
    assert heads == ["Title", "Title > Replication", "Title > Backups"]
    rep = segs[1]
    assert rep.line_start == 5 and "# not a heading" in rep.text


def test_chunks_respect_budget_and_line_ranges():
    text = "\n\n".join(f"paragraph {i} " + "word " * 40 for i in range(10))
    chunks = chunk_segments([Segment(text, line_start=1)], max_tokens=120, overlap=20)
    assert len(chunks) > 3
    assert chunks[0].line_start == 1
    assert all(c.line_end >= c.line_start for c in chunks)
    assert [c.ord for c in chunks] == list(range(len(chunks)))


def test_huge_single_line_is_split():
    chunks = chunk_segments([Segment("x" * 20000, line_start=1)], max_tokens=100, overlap=0)
    assert len(chunks) > 5
