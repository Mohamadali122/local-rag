Regenerates the binary files in tests/fixtures/corpus-ar (needs internet once for pip). Git Bash:

    EDGE="/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
    mkdir -p out
    "$EDGE" --headless=new --disable-gpu --no-pdf-header-footer --print-to-pdf="$(cygpath -w out/scan-src.pdf)" "file:///$(cygpath -m scan.html)"
    "$EDGE" --headless=new --disable-gpu --hide-scrollbars --window-size=1100,620 --screenshot="$(cygpath -w out/notice.png)" "file:///$(cygpath -m notice.html)"
    MSYS_NO_PATHCONV=1 docker run --rm -v "$PWD/out:/src:ro" -v "$(cd ../../.. && pwd)/tests/fixtures/corpus-ar:/out" -v "$PWD/gen.py:/gen.py:ro" \
      python:3.12-slim sh -c "pip install -q python-docx openpyxl python-pptx pypdfium2 numpy && python /gen.py"

Edge renders the Arabic (correct shaping); the scanned PDF is that rendering rasterised at 200 dpi with dust specks and no text layer.
Tests pin the facts listed in tests/fixtures/corpus-ar/README.md; change both together.
