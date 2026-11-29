
import zlib, datetime, shutil
import numpy as np, pypdfium2 as pdfium
from docx import Document
from docx.shared import Pt
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

OUT = "/out/"

def image_pdf(pages):
    """pages: list of uint8 grayscale arrays. Image-only PDF (no text layer), like a scanner produces."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None]
    kids = []
    for g in pages:
        h, w = g.shape
        data = zlib.compress(g.tobytes(), 9)
        objs.append((f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>", data))
        img = len(objs)
        pw, ph = 595, round(595 * h / w)
        content = f"q {pw} 0 0 {ph} 0 0 cm /Im0 Do Q".encode()
        objs.append((f"<< /Length {len(content)} >>", content))
        cid = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw} {ph}] /Contents {cid} 0 R /Resources << /XObject << /Im0 {img} 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        if isinstance(o, tuple):
            out += f"{i} 0 obj\n{o[0]}\nstream\n".encode() + o[1] + b"\nendstream\nendobj\n"
        else:
            out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    return bytes(out)

# scanned PDF: rasterise the browser-rendered PDF at 200 dpi, grey + light noise, no text layer
src = pdfium.PdfDocument("/src/scan-src.pdf")
rng = np.random.default_rng(7)
pages = []
for i in range(len(src)):
    rgb = src[i].render(scale=200 / 72).to_numpy()[..., :3].astype(np.float32)
    g = rgb.mean(axis=2).astype(np.uint8)
    speck = rng.random(g.shape) < 0.0015  # scanner dust
    g[speck] = rng.integers(0, 120, int(speck.sum()), dtype=np.uint8)
    pages.append(g)
open(OUT + "محضر_اجتماع_ممسوح.pdf", "wb").write(image_pdf(pages))
shutil.copy("/src/notice.png", OUT + "إعلان_الصيانة.png")

# DOCX: headings, body, a table, RTL text
d = Document()
d.add_heading("سياسة العمل عن بعد", level=1)
d.add_paragraph("تهدف هذه السياسة إلى تنظيم العمل عن بعد للموظفين في جميع الإدارات، مع الحفاظ على جودة الخدمة وأمن المعلومات.")
d.add_heading("الأهلية", level=2)
d.add_paragraph("يحق للموظف الذي أمضى ستة أشهر في الخدمة العمل عن بعد يومين في الأسبوع بعد موافقة المدير المباشر.")
d.add_paragraph("يُقدَّم الطلب عبر نموذج الموارد البشرية رقم HR-12 قبل أسبوع على الأقل.")
d.add_heading("ساعات العمل", level=2)
d.add_paragraph("ساعات التواجد الأساسية من الساعة العاشرة صباحاً حتى الساعة الثانية ظهراً، ويجب أن يكون الموظف متاحاً خلالها على قنوات الاتصال الرسمية.")
d.add_heading("البدلات", level=2)
t = d.add_table(rows=1, cols=2)
t.rows[0].cells[0].text, t.rows[0].cells[1].text = "البند", "المبلغ"
for a, b in [("بدل تجهيز المكتب المنزلي (مرة واحدة)", "1500 ريال"), ("بدل الإنترنت الشهري", "200 ريال")]:
    r = t.add_row().cells
    r[0].text, r[1].text = a, b
d.add_heading("أمن المعلومات", level=2)
d.add_paragraph("يُمنع العمل على بيانات العملاء من شبكات عامة دون الاتصال بالشبكة الافتراضية الخاصة.")
d.save(OUT + "سياسة_العمل_عن_بعد.docx")

# XLSX: two sheets, numbers, a real date cell
wb = Workbook()
ws = wb.active
ws.title = "الميزانية"
ws.sheet_view.rightToLeft = True
ws.append(["البند", "التكلفة السنوية (ريال)", "المسؤول", "تاريخ التجديد"])
for row in [("تراخيص البرمجيات المكتبية", 48000, "إدارة تقنية المعلومات", datetime.date(2026, 6, 30)),
            ("النسخ الاحتياطي السحابي", 12500, "مسؤول الأنظمة", datetime.date(2026, 3, 1)),
            ("صيانة الخوادم", 30000, "شركة الصيانة", datetime.date(2027, 1, 15)),
            ("شهادات التشفير", 2400, "مسؤول الأمن", datetime.date(2026, 9, 1))]:
    ws.append(list(row))
ws["B7"], ws["A7"] = "=SUM(B2:B5)", "الإجمالي"
ws2 = wb.create_sheet("الموردون")
ws2.append(["المورد", "الخدمة", "رقم التواصل"])
ws2.append(["شركة الأفق للحلول", "صيانة الخوادم", "0112345678"])
ws2.append(["سحابة الخليج", "النسخ الاحتياطي", "0119876543"])
wb.save(OUT + "ميزانية_تقنية_المعلومات_2026.xlsx")

# PPTX: title + bullet slides + speaker notes
p = Presentation()
s = p.slides.add_slide(p.slide_layouts[0])
s.shapes.title.text = "خطة ترحيل البريد الإلكتروني"
s.placeholders[1].text = "إدارة تقنية المعلومات — 2026"
for title, bullets, note in [
    ("الجدول الزمني", ["الترحيل إلى الخادم الجديد يوم 15 مارس", "فترة التوقف ساعتان ليلة الجمعة", "الاختبار النهائي قبل الترحيل بأسبوع"], "يجب الاتصال بالمورد قبل 48 ساعة من بدء الترحيل."),
    ("المخاطر", ["فقدان الرسائل أثناء النقل", "تعطل التطبيقات المرتبطة بالبريد"], "خطة التراجع: إعادة توجيه سجلات MX إلى الخادم القديم خلال 30 دقيقة."),
]:
    sl = p.slides.add_slide(p.slide_layouts[1])
    sl.shapes.title.text = title
    tf = sl.placeholders[1].text_frame
    tf.text = bullets[0]
    for b in bullets[1:]:
        tf.add_paragraph().text = b
    sl.notes_slide.notes_text_frame.text = note
p.save(OUT + "خطة_ترحيل_البريد.pptx")
print("ok")
