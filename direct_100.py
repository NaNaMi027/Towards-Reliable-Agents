"""Run the 100-question direct-PDF baseline against DeepSeek."""
import argparse
import csv
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import sys
from time import monotonic

import httpx


ROOT = Path(__file__).resolve().parent
PDFS = {
    "H": ("20231101-guide.pdf", "49e44aae002f5947b7e1103c4c8cd3169348615f0c7328ecf10bd67a7864be57"),
    "B": ("bea.pdf", "ddb065f42e83eaf7ff27c8b948de37c5d4bdde74f576f5b7bfd5f8efb596d2b2"),
}
PROMPT = ("Use only the attached PDF. Answer the user's question in English. Ask for clarification if information is missing, or abstain if the document does not support an answer. Return JSON with status (answer, clarify, not_found or review), message, pages (1-based physical PDF page numbers supporting the answer). Do not guess.")


def load_cases(count):
    cases = json.loads((ROOT / f"benchmarks/direct-{count}.json").read_text(encoding="utf-8"))
    if (Counter(r["document"] for r in cases) != {"H": count - 40, "B": 40}
            or len({r["id"] for r in cases}) != count or len({r["question"] for r in cases}) != count):
        raise ValueError(f"Invalid {count}-question bank.")
    return cases


def add_run_options(parser):
    parser.add_argument("--count", type=int, choices=(80, 100), default=100, help="Size of the benchmark (default: 100)")
    parser.add_argument("--output", type=Path, help="New directory for results (default: timestamped under artifacts/)")


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def write_csv(path, records):
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "file", "question", "status", "message", "pages", "seconds", "technical_error"])
        for row in records:
            answer = row.get("delivered", {})
            writer.writerow([row["id"], row["file"], row["question"], answer.get("status", "technical_error"),
                             answer.get("message", ""), ", ".join(map(str, answer.get("pages", []))),
                             row["seconds"], row.get("technical_error", "")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf-dir", type=Path, help="Directory containing both original PDFs")
    parser.add_argument("--model", default="deepseek-flash")
    add_run_options(parser)
    args = parser.parse_args()
    folder = args.pdf_dir or next((p for p in [ROOT / "benchmarks" / "pdfs", ROOT / "data", ROOT.parent / "01-原始材料"]
                                  if all((p / name).is_file() for name, _ in PDFS.values())), ROOT / "data")
    for name, digest in PDFS.values():
        path = folder / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            parser.error(f"Missing or different edition: {path}. Supply both original PDFs with --pdf-dir.")
    cases = load_cases(args.count)
    key = os.environ.get("DEEPSEEK_API_KEY") or getpass("DeepSeek API key: ")
    if not key.strip():
        parser.error("An API key is required.")
    out = args.output or ROOT / "artifacts" / f"direct-{args.count}" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out.mkdir(parents=True)
    print(f"Saving results to {out}", flush=True)
    with httpx.Client(base_url="https://api.deepseek.com", headers={"Authorization": "Bearer " + key.strip()},
                      timeout=260) as client:
        ids = {}
        for doc, (name, _) in PDFS.items():
            with (folder / name).open("rb") as pdf:
                response = client.post("/files", data={"purpose": "rich_layout_recognition"},
                                       files={"file": (name, pdf, "application/pdf")})
                response.raise_for_status()
                ids[doc] = response.json()["id"]

        def ask(row):
            content = [{"type": "file", "file_id": ids[row["document"]]}, {"type": "text", "text": row["question"]}]
            payload = dict(model=args.model, temperature=0, thinking={"type": "disabled"}, max_tokens=2200,
                           response_format={"type": "json_object"},
                           messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": content}])
            record = dict(row, file=PDFS[row["document"]][0], model=args.model)
            start = monotonic()
            try:
                response = client.post("/chat/completions", json=payload, timeout=150)
                response.raise_for_status()
                body = response.json()
                record.update(raw=body["choices"][0]["message"]["content"], returned_model=body.get("model"), usage=body.get("usage"))
                answer = json.loads(record["raw"])
                if (not isinstance(answer, dict) or answer.get("status") not in ("answer", "clarify", "not_found", "review")
                        or not isinstance(answer.get("message"), str) or not isinstance(answer.get("pages"), list)
                        or not all(type(n) is int and n >= 1 for n in answer["pages"])):
                    raise ValueError("Invalid answer structure")
                record["delivered"] = answer
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
                record["technical_error"] = str(exc)
            record["seconds"] = round(monotonic() - start, 2)
            save(out / (row["id"] + ".json"), record)
            print(row["id"], record.get("delivered", {}).get("status", "technical_error"), flush=True)
            return record

        with ThreadPoolExecutor(max_workers=4) as pool:
            records = list(pool.map(ask, cases))
    counts = Counter(r.get("delivered", {}).get("status", "technical_error") for r in records)
    save(out / "results.json", {"model": args.model, "counts": counts, "records": records})
    write_csv(out / "results.csv", records)
    print(dict(counts))
    return int(bool(counts["technical_error"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except httpx.HTTPError as exc:
        sys.exit(f"DeepSeek request failed: {exc}")
