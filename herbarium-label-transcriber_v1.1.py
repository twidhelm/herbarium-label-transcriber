import os
import io
import re
import ast
import base64
from pathlib import Path

import fitz  # PyMuPDF
import pandas as pd
from PIL import Image
from dotenv import load_dotenv
from openai import OpenAI


# =========================================================
# CONFIG
# =========================================================
MODE = "pdf"  # keep as "pdf" for the paleobotany catalog workflow
MODEL = "gpt-4o"
PDF_FOLDER = "pdfs"
REFERENCE_CSV = "Paleobotany_catalog.csv"
OUTPUT_XLSX = "paleobotany_output.xlsx"
PDF_DPI = 200

# Set to True if you want extra progress printing
VERBOSE = True


# =========================================================
# LOAD ENV / OPENAI CLIENT
# =========================================================
load_dotenv()

api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise ValueError(
        "OPENAI_API_KEY not found. Put it in your .env file like:\n"
        "OPENAI_API_KEY=your_key_here"
    )

client = OpenAI(api_key=api_key)


# =========================================================
# COLUMN ORDER FROM REFERENCE CSV
# =========================================================
if not os.path.exists(REFERENCE_CSV):
    raise FileNotFoundError(
        f"Reference CSV not found: {REFERENCE_CSV}\n"
        "Put Paleobotany_catalog.csv in the same folder as this script."
    )

reference_df = pd.read_csv(REFERENCE_CSV)
PALEOBOTANY_COLUMNS = list(reference_df.columns)

REQUIRED_COLUMNS = [
    "Botany perm. #",
    "Division",
    "Genus and Species",
    "Field Number",
    "Locality",
    "Geology",
    "Description",
    "Collector",
    "Prepared by",
    "Identified by",
    "Field notes",
    "Publication",
]

missing_required = [c for c in REQUIRED_COLUMNS if c not in PALEOBOTANY_COLUMNS]
if missing_required:
    raise ValueError(
        f"Reference CSV is missing expected columns: {missing_required}"
    )


# =========================================================
# PROMPT
# =========================================================
PROMPT = """
You are transcribing ONE handwritten paleobotany catalog record from a scanned page.

Important context:
- Each scanned book page contains two separate records.
- The image you are receiving is already cropped to show only ONE record.
- Transcribe only what is visible in this one record.
- The form fields are consistent and should map to the requested keys below.

Return exactly ONE Python dictionary and nothing else.

Use exactly these keys:
- Botany perm. #
- Division
- Genus and Species
- Field Number
- Locality
- Geology
- Description
- Collector
- Prepared by
- Identified by
- Field notes
- Publication

Rules:
1. Return only a valid Python dictionary.
2. Use the exact key names above.
3. Use empty strings for blank or missing fields.
4. Do not invent text.
5. Preserve original spelling, punctuation, abbreviations, and handwriting interpretation as best you can.
6. If a field is unclear, make your best careful reading, but do not add commentary.
7. Do not include any explanations before or after the dictionary.

Example format:
{
    "Botany perm. #": "PB-90-1",
    "Division": "Anthophyta",
    "Genus and Species": "Sassafras hesperia Berry",
    "Field Number": "22-7-99 (220)",
    "Locality": "2 mi. S. of Munjor, Trego Co., Kansas",
    "Geology": "Grey shale of upper Dakota",
    "Description": "Leaf fragment",
    "Collector": "R. W. Brown",
    "Prepared by": "",
    "Identified by": "",
    "Field notes": "",
    "Publication": ""
}
""".strip()


# =========================================================
# PDF / IMAGE HELPERS
# =========================================================
def render_pdf_pages(pdf_path, dpi=200):
    """
    Yield (page_number, PIL_image) for each page in a PDF.
    page_number is 1-based.
    """
    doc = fitz.open(pdf_path)
    scale = dpi / 72
    matrix = fitz.Matrix(scale, scale)

    for page_index in range(len(doc)):
        page = doc.load_page(page_index)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        yield page_index + 1, img


def split_catalog_page(img):
    """
    Split a page into top and bottom record images.
    Adjust margins slightly to reduce bleed/overlap.
    """
    w, h = img.size

    left = int(w * 0.05)
    right = int(w * 0.98)
    top_margin = int(h * 0.02)
    bottom_margin = int(h * 0.98)
    mid = h // 2
    gap = int(h * 0.015)

    top = img.crop((left, top_margin, right, mid - gap))
    bottom = img.crop((left, mid + gap, right, bottom_margin))

    return [("top", top), ("bottom", bottom)]


def pil_to_data_url(img):
    """
    Convert a PIL image to a base64 data URL for the OpenAI API.
    """
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/jpeg;base64,{b64}"


# =========================================================
# PARSING HELPERS
# =========================================================
def extract_dict_from_response(text):
    """
    Parse the model response into a Python dict.
    Tries direct literal_eval first, then extracts the first {...} block.
    """
    text = text.strip()

    # First try direct parse
    try:
        obj = ast.literal_eval(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass

    # Fallback: try to extract first dictionary block
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        candidate = match.group(0)
        try:
            obj = ast.literal_eval(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    raise ValueError(f"Could not parse model response as dictionary:\n{text}")


def normalize_row(parsed_dict):
    """
    Make sure output contains exactly the CSV reference columns, in the same order.
    Fill missing keys with empty strings.
    """
    row = {}
    for col in PALEOBOTANY_COLUMNS:
        value = parsed_dict.get(col, "")
        if pd.isna(value):
            value = ""
        row[col] = str(value).strip()
    return row


# =========================================================
# OPENAI TRANSCRIPTION
# =========================================================
def transcribe_record_image(record_img):
    """
    Send one cropped record image to OpenAI and return parsed dict.
    """
    image_url = pil_to_data_url(record_img)

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }
        ],
        temperature=0,
    )

    content = response.choices[0].message.content
    parsed = extract_dict_from_response(content)
    return parsed


# =========================================================
# MAIN PDF WORKFLOW
# =========================================================
def process_pdf_folder(pdf_folder):
    pdf_path = Path(pdf_folder)

    if not pdf_path.exists():
        raise FileNotFoundError(
            f"PDF folder not found: {pdf_folder}\n"
            f"Create a folder named '{pdf_folder}' next to this script and put your PDFs in it."
        )

    pdf_files = sorted(pdf_path.glob("*.pdf"))

    if not pdf_files:
        raise FileNotFoundError(
            f"No PDF files found in '{pdf_folder}'. Put your catalog PDF(s) there."
        )

    rows = []
    total_records = 0

    for pdf_file in pdf_files:
        if VERBOSE:
            print(f"\nProcessing PDF: {pdf_file.name}")

        for page_num, page_img in render_pdf_pages(pdf_file, dpi=PDF_DPI):
            if VERBOSE:
                print(f"  Page {page_num}")

            split_records = split_catalog_page(page_img)

            for record_position, record_img in split_records:
                try:
                    parsed = transcribe_record_image(record_img)
                    row = normalize_row(parsed)
                    rows.append(row)
                    total_records += 1

                    if VERBOSE:
                        bot_no = row.get("Botany perm. #", "")
                        print(f"    {record_position}: OK  {bot_no}")

                except Exception as e:
                    if VERBOSE:
                        print(f"    {record_position}: ERROR -> {e}")

                    # Add a blank row so page/record count stays aligned if desired
                    blank_row = {col: "" for col in PALEOBOTANY_COLUMNS}
                    rows.append(blank_row)
                    total_records += 1

    if VERBOSE:
        print(f"\nFinished. Total records written: {total_records}")

    return pd.DataFrame(rows, columns=PALEOBOTANY_COLUMNS)


# =========================================================
# ENTRY POINT
# =========================================================
def main():
    if MODE != "pdf":
        raise ValueError("This script is currently set up for MODE = 'pdf' only.")

    df = process_pdf_folder(PDF_FOLDER)
    df.to_excel(OUTPUT_XLSX, index=False)
    print(f"\nSaved output to: {OUTPUT_XLSX}")


if __name__ == "__main__":
    main()