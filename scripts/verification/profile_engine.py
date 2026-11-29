"""CPU-side engine profile inside the app image (run by profile.ps1): mLateOn encode cost per full-size chunk,
query encode, OCR seconds per scanned page and per image, Office parse time. Prints one JSON object."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/srv")
from app.config import Settings  # noqa: E402
from app.parsers import parse_sandboxed  # noqa: E402
from app.rerank import MLateOnReranker  # noqa: E402

AR = Path("/bench/arabic")


def main() -> None:
    s = Settings()
    out = {"threads": s.rerank_threads}
    r = MLateOnReranker(s.rerank_model_dir, s.rerank_model_file, s.rerank_doc_tokens, s.rerank_threads)
    t = time.perf_counter()
    r.load()
    out["rerank_load_s"] = round(time.perf_counter() - t, 2)
    words = ("replication standby retention encryption النسخ الاحتياطي réplication asynchrone backup window "
             "firewall ingress certificate rotation snapshot quota escalation").split()
    chunk = " ".join(words[i % len(words)] for i in range(380))  # ~ a full 500-approx-token chunk
    r.encode([chunk], False)
    t = time.perf_counter()
    r.encode([chunk] * 5, False)
    out["rerank_doc_tokens"] = len(r.ids(chunk, False))
    out["rerank_s_per_chunk"] = round((time.perf_counter() - t) / 5, 3)
    t = time.perf_counter()
    for _ in range(10):
        r.encode(["how long are database backups kept"], True)
    out["rerank_query_ms"] = round((time.perf_counter() - t) * 100, 1)
    for key, name in (("ocr_pdf", "محضر_اجتماع_ممسوح.pdf"), ("ocr_image", "إعلان_الصيانة.png"),
                      ("docx", "سياسة_العمل_عن_بعد.docx"), ("xlsx", "ميزانية_تقنية_المعلومات_2026.xlsx"),
                      ("pptx", "خطة_ترحيل_البريد.pptx")):
        t = time.perf_counter()
        _, segs = parse_sandboxed(AR / name, s.parse_timeout_s, s.parse_max_s, s.parse_max_mem_mb, s.ocr_langs)
        dt = time.perf_counter() - t
        out[key + "_s"] = round(dt, 2)
        if key == "ocr_pdf":
            out["ocr_s_per_page"] = round(dt / max(1, len(segs)), 2)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
