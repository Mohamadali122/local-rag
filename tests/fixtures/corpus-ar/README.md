Arabic test set (synthetic, non-private) for P3 formats. Facts are unique so retrieval can be checked.
- محضر_اجتماع_ممسوح.pdf: image-only "scanned" PDF, 2 pages, no text layer (rendered by Edge, rasterised 200 dpi + dust) -> OCR.
- إعلان_الصيانة.png: screenshot-style notice -> image OCR.
- سياسة_العمل_عن_بعد.docx, ميزانية_تقنية_المعلومات_2026.xlsx, خطة_ترحيل_البريد.pptx: made with python-docx / openpyxl / python-pptx.
- حساب_الرواتب.py, إعدادات_النظام.yaml: code/config with Arabic comments -> structure-aware text.
Generator: scripts/dev/arabic-fixtures (regenerate only if the facts below change; tests pin them):
OCR: "تمديد عقد صيانة الخوادم ... لمدة سنتين", "خمسة وسبعون ألف ريال", "الثالث من ديسمبر", "التحويلة 4455".
DOCX: "يومين في الأسبوع", "HR-12", "1500 ريال". XLSX: "48000", "2026-06-30", "سحابة الخليج". PPTX: "15 مارس", "48 ساعة".
