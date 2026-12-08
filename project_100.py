"""Run the 100 bank tariff questions through the production document assistant."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from getpass import getpass
import hashlib
import os
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from app.llm import ModelConfig
from app.qa import answer
from app.store import Store
from app.vision import PdfImages
from direct_100 import PDFS, ROOT, add_run_options, load_cases, save, write_csv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--vision-model", help="Image-capable model on the same endpoint (defaults to --model)")
    add_run_options(parser)
    args = parser.parse_args()
    cases = load_cases(args.count)
    key = os.getenv("DEEPSEEK_API_KEY") or getpass("DeepSeek API key (input is hidden): ")
    if not key.strip():
        parser.error("An API key is required.")
    config = ModelConfig(api_key=key.strip(), model=args.model, vision_enabled=True,
                         vision_model=args.vision_model or args.model, timeout=120)
    out = args.output or ROOT / "artifacts" / f"project-{args.count}" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out.mkdir(parents=True)
    print(f"Saving results to {out}", flush=True)
    with TemporaryDirectory(dir=out) as temp:
        store = Store(temp)
        docs = {}
        for code, (name, digest) in PDFS.items():
            data = (ROOT / "benchmarks/pdfs" / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                parser.error(f"Unexpected PDF edition: {name}")
            docs[code] = store.ingest(data, name)

        def ask(row):
            doc = docs[row["document"]]
            record = dict(row, file=doc["name"], model=args.model)
            start = monotonic()
            try:
                result = answer([doc], row["question"], config, image_provider=PdfImages(store, [doc]))
                # Only released claims have answer citations. Review links remain in evidence.
                result["pages"] = sorted({e["page"] for e in result["evidence"] if e.get("page")}) if result["status"] == "answer" else []
                record["delivered"] = result
                for event in result["trace"]:
                    if event["stage"] == "模型异常":
                        record["technical_error"] = event["detail"]
            except Exception as exc:
                record["technical_error"] = f"{type(exc).__name__}: {exc}"
            record["seconds"] = round(monotonic() - start, 2)
            save(out / (row["id"] + ".json"), record)
            print(row["id"], record.get("delivered", {}).get("status", "technical_error"), flush=True)
            return record

        first = ask(cases[0])
        error = first.get("technical_error", "")
        records = [first]
        if any(code in error for code in ("HTTP 401", "HTTP 403", "HTTP 402")):
            print(f"Stopped after the first question: {error}", file=sys.stderr)
        else:
            with ThreadPoolExecutor(max_workers=4) as pool:
                records.extend(pool.map(ask, cases[1:]))
    counts = Counter(row.get("delivered", {}).get("status", "technical_error") for row in records)
    errors = sum("technical_error" in row for row in records)
    save(out / "results.json", dict(model=args.model, vision_model=config.vision_model, counts=counts,
                                    technical_errors=errors, completed=len(records), planned=len(cases), records=records))
    write_csv(out / "results.csv", records)
    print(dict(counts), f"Technical errors: {errors}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
