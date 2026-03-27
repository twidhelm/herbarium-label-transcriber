from pathlib import Path
import pandas as pd
from utils_pdf import render_pdf_pages, split_catalog_page, pil_to_data_url

PALEOBOTANY_COLUMNS = [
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

PROMPT = """This is one record from a paleobotany catalog form...

[keep the strict prompt from earlier]
"""

def process_pdf_folder(pdf_folder, client, model):
    rows = []

    for pdf_file in Path(pdf_folder).glob("*.pdf"):
        for page_num, page_img in render_pdf_pages(pdf_file):

            records = split_catalog_page(page_img)

            for idx, record_img in enumerate(records, start=1):
                image_url = pil_to_data_url(record_img)

                response = client.chat.completions.create(
                    model=model,
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": PROMPT},
                            {"type": "image_url", "image_url": {"url": image_url}},
                        ],
                    }],
                    max_tokens=700,
                )

                parsed = parse_python_dict(response.choices[0].message.content)

                parsed["_pdf"] = pdf_file.name
                parsed["_page"] = page_num
                parsed["_record"] = idx

                rows.append(parsed)

    return pd.DataFrame(rows, columns=PALEOBOTANY_COLUMNS)