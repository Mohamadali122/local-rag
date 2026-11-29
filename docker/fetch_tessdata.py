"""Build step: fetch Tesseract 'best' (float LSTM) models, pinned to a commit and checked by SHA-256."""
import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "e12c65a915945e4c28e237a9b52bc4a8f39a0cec"  # tesseract-ocr/tessdata_best, 2024-03-09
FILES = {
    "ara.traineddata": "ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896",
    "eng.traineddata": "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",
    "fra.traineddata": "907743d98915c91a3906dfbf6e48b97598346698fe53aaa797e1a064ffcac913",
    "osd.traineddata": "9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff",
}
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
for name, want in FILES.items():
    data = urllib.request.urlopen(f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/{COMMIT}/{name}", timeout=300).read()
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        sys.exit(f"SHA-256 mismatch for {name}: {got}")
    (out / name).write_bytes(data)
    print("ok", name)
