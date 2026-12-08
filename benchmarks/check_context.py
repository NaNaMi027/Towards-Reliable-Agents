"""Exercise the production pipeline; keep one isolated conversation per scenario."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from getpass import getpass
import json
import re
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument("--baseline", type=Path, help="Directory containing an original app/ snapshot")
parser.add_argument("--remaining", action="store_true", help="Run the remaining 74 single-turn questions from the 100-question bank")
parser.add_argument("--holdout", action="store_true", help="Run 16 additional independent single-turn questions")
parser.add_argument("--dialogs", action="store_true", help="Only the four conversation scenarios")
parser.add_argument("--cases", nargs="+", metavar="ID", help="Run specified single-turn IDs from the question bank")
parser.add_argument("--suite", type=Path, help="Run a JSON list of independent questions with id, document and question")
args = parser.parse_args()
sys.path.insert(0, str((args.baseline or ROOT).resolve()))
from app.llm import ModelConfig
from app.qa import answer
from app.store import Store
from app.vision import PdfImages

suite = json.loads((ROOT / "benchmarks/direct-100.json").read_text(encoding="utf8"))
scenarios = {
    "fax": ("B", ["What do you charge for a facsimile? I have not specified the destination or length.",
                   "Within Hong Kong. Give me the first five pages' rate, the minimum and the subsequent rate."]),
    "keys": ("B", ["What does reporting lost safe deposit box keys cost? I haven't said how many.",
                    "Two. Is opening the box included?", "Actually just one key. What is the reporting fee?"]),
    "overdraft": ("H", ["What is my unauthorised overdraft interest rate and handling fee? My account type is unspecified.",
                    "Super Ease.", "Now a different question: when did this tariff guide take effect?"]),
    "missing": ("B", ["What fee applies to my returned current-account cheque? I have not said which currency or return reason.",
                      "Hong Kong dollars.", "It was returned for insufficient funds."]),
}
for c in suite:
    if c["id"] in {"CT-013","CT-029","G-019","B-12","B-18","B-21","B-30","B-U2","G-008","H-86"}:
        scenarios[c["id"]] = c["document"], [c["question"]]

if args.dialogs:
    scenarios = {k:v for k,v in scenarios.items() if len(v[1])>1}
if args.holdout or args.remaining:
    ids = {"G-001","G-027","G-034","G-012","H-81","H-84","B-09","B-10","B-15","B-20","B-23","B-29","H-U3","B-C2","H-C2","B-U3"}
    if args.remaining:
        ids = {c["id"] for c in suite} - ids - set(scenarios)
    scenarios = {c["id"]: (c["document"], [c["question"]]) for c in suite if c["id"] in ids}
    assert len(scenarios) == (74 if args.remaining else 16)

if args.cases:
    if args.dialogs or args.holdout or args.remaining:
        parser.error("--cases selects a separate subset")
    requested = set(args.cases)
    scenarios = {c["id"]: (c["document"], [c["question"]]) for c in suite if c["id"] in requested}
    if requested - scenarios.keys():
        parser.error("Unknown question ID")

if args.suite:
    if args.cases or args.remaining or args.holdout or args.dialogs:
        parser.error("--suite selects a separate set of questions")
    cases = json.loads(args.suite.read_text(encoding="utf8"))
    scenarios = {}
    for item in cases:
        key, bank, question = item["id"], item["document"], item["question"]
        if (not re.fullmatch(r"[A-Za-z0-9_-]+", key) or key in scenarios or bank not in {"H", "B"}
                or not isinstance(question, str) or not question.strip()):
            parser.error("Invalid or duplicate test case")
        scenarios[key] = bank, [question]
    if not scenarios:
        parser.error("The suite is empty")

config = ModelConfig(api_key=getpass("DeepSeek key: "), vision_enabled=True, timeout=120)
args.output.mkdir(parents=True, exist_ok=False)
with TemporaryDirectory() as tmp:
    store=Store(tmp)
    docs={}
    selected_banks = {bank for bank, questions in scenarios.values()}
    for bank,name in [("B","bea.pdf"),("H","20231101-guide.pdf")]:
        if bank not in selected_banks:
            continue
        docs[bank]=store.ingest((ROOT/"benchmarks/pdfs"/name).read_bytes(),name)
    def run(name):
        bank,questions=scenarios[name]
        doc=docs[bank]
        history=[]
        turns=[]
        for question in questions:
            result=answer([doc],question,config,history=history[-6:],image_provider=PdfImages(store,[doc]))
            turns.append(result)
            turn={"role":"user","content":question}
            if result.get("resolved_question",question)!=question:
                turn["context"]=result["resolved_question"][:1500]
            history.append(turn)
            if result["status"]=="answer" or (not args.baseline and result["status"]=="clarify"):
                reply={"role":"assistant","content":result["message"][:4000]}
                if not args.baseline:
                    reply["status"]=result["status"]
                history.append(reply)
        (args.output/(name+".json")).write_text(json.dumps(turns,ensure_ascii=False,indent=2),encoding="utf8")
        print(name,[t["status"] for t in turns],flush=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(run,scenarios))
