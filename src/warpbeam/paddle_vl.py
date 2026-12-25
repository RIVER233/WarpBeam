"""Optional, local PDF to Paper Schema converter. No library access."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from . import ingestion, parse_results
from .contracts import SourceError

ENGINE = "PaddleOCR-VL-1.8"
LAYOUT = "PP-DocLayoutV4_safetensors"
TYPES = {"doc_title": "title", "paragraph_title": "title", "table": "table",
         "display_formula": "formula", "formula": "formula", "figure_title": "figure"}


def page_blocks(result, page):
    width, height = result["width"], result["height"]
    blocks = []
    for block in result["parsing_res_list"]:
        text = (block.content or "").strip()
        if not text:
            continue
        x1, y1, x2, y2 = map(float, block.bbox)
        blocks.append(dict(type=TYPES.get(block.label, "text"), page=page, text=text,
                           bbox=[x1 / width, y1 / height, x2 / width, y2 / height]))
    return blocks


def check_models(models):
    for name in (LAYOUT, ENGINE):
        weights = models / name / "model.safetensors"
        if not weights.is_file():
            raise FileNotFoundError(2, "Missing local weights", str(weights))


def export(source: Path, output: Path, models: Path, device: str, *, vllm=None):
    if output.exists():
        raise FileExistsError(output)
    check_models(models)
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    os.environ["HF_HUB_OFFLINE"] = "1"
    import numpy as np
    import pypdfium2 as pdfium
    from paddleocr import PaddleOCRVL

    data = source.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    blocks = []
    with pdfium.PdfDocument(data) as pdf:
        count = len(pdf)
        options = {}
        if vllm:
            url, key, model = vllm
            options.update(vl_rec_backend="vllm-server", vl_rec_server_url=url,
                           vl_rec_api_key=key, vl_rec_api_model_name=model)
        pipe = PaddleOCRVL(pipeline_version="v1.8", engine="transformers", device=device,
                           use_queues=False, layout_detection_model_dir=str(models / LAYOUT),
                           vl_rec_model_dir=str(models / ENGINE), **options)
        size = 0
        for index in range(count):
            print(f"Page {index + 1}/{count}", file=sys.stderr)
            page = pdf[index]
            try:
                scale = min(150 / 72, 4096 / max(page.get_size()))
                bitmap = page.render(scale=scale)
                try:
                    # PDFium and Paddle both use BGR byte order.
                    image = np.ascontiguousarray(bitmap.to_numpy()[:, :, :3]).copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
            result, = pipe.predict(image)
            items = page_blocks(result, index + 1)
            blocks.extend(items)
            size += sum(len(item["text"]) for item in items)
            if size > ingestion.MAX_TEXT or len(blocks) > ingestion.MAX_CHUNKS:
                raise SourceError("result_too_large")

    payload = json.dumps(dict(schema="paper_schema/1", engine=ENGINE + "+vllm" if vllm else ENGINE, source_sha256=sha,
                              blocks=blocks), ensure_ascii=False, allow_nan=False).encode()
    parse_results.load(payload, sha, count)
    with output.open("xb") as stream:
        stream.write(payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--models", type=Path, required=True, help="local layout and OCR model root")
    parser.add_argument("--device", default="gpu:0")
    args = parser.parse_args()
    try:
        export(**vars(args))
    except ImportError as exc:
        parser.error(f"Install warpbeam[paddle] and matching torch/torchvision: {exc}")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
