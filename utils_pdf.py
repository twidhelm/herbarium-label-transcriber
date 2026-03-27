import fitz
import io
import base64
from PIL import Image

def render_pdf_pages(pdf_path, dpi=200):
    doc = fitz.open(pdf_path)
    scale = dpi / 72
    matrix = fitz.Matrix(scale, scale)

    for page_num in range(len(doc)):
        page = doc.load_page(page_num)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        yield page_num + 1, img


def split_catalog_page(img):
    w, h = img.size

    left = int(w * 0.06)
    right = int(w * 0.97)
    top_margin = int(h * 0.03)
    bottom_margin = int(h * 0.97)
    mid = h // 2
    gap = int(h * 0.02)

    top = img.crop((left, top_margin, right, mid - gap))
    bottom = img.crop((left, mid + gap, right, bottom_margin))

    return [top, bottom]


def pil_to_data_url(img):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/jpeg;base64,{b64}"