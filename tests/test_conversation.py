import pytest
from app import qa
from app.llm import ModelConfig
from app.store import Store


class Script:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.inputs = []

    def call(self, prompt, payload):
        self.inputs.append((prompt, payload))
        return next(self.replies)


def test_followup_used_by_every_stage(tmp_path, monkeypatch):
    doc = Store(tmp_path).ingest(b"Premium cover lasts 24 months.", "manual.txt")
    quote = doc["blocks"][0]["text"]
    resolved = "How long does premium cover last?"
    history = [{"role": "user", "content": "How long does my cover last?"},
               {"role": "assistant", "content": "Please specify the product."}]
    client = Script([{"follow_up": True, "standalone_question": resolved, "query": "coverage"},
                     {"status": "answer", "claims": [{"text": quote, "citations": [
                         {"id": doc["blocks"][0]["id"], "quote": quote}]}]},
                     {"supported": True, "complete": True, "conflict": False}])
    seen = []
    def verify(client, question, *args, **kwargs):
        seen.append(question)
        return {"status": "passed", "reason": "", "observations": []}
    monkeypatch.setattr(qa, "verify_visual", verify)
    result = qa.answer([doc], "Premium.", ModelConfig(vision_enabled=True), history=history, client=client)
    assert result["status"] == "answer"
    assert result["question"] == "Premium."
    assert seen == [resolved]
    assert client.inputs[0][1]["history"] == history
    assert [p["question"] for _, p in client.inputs[1:]] == [resolved, resolved]
    assert resolved in next(e["detail"] for e in result["trace"] if e["stage"] == "问题规划")


@pytest.mark.parametrize("history,follow", [([], True), ([{"role": "user", "content": "Warranty?"}], False)])
def test_standalone_keeps_new_subject(tmp_path, history, follow):
    doc = Store(tmp_path).ingest(b"Books can be renewed at the desk.", "manual.txt")
    client = Script([{"follow_up": follow, "standalone_question": "Old warranty?"},
                     {"status": "clarify", "reason_code": "missing_user_details",
                      "missing_fields": ["product", "product", "untrusted string"]}])
    result = qa.answer([doc], "What is my borrowing limit?", ModelConfig(), history=history, client=client)
    assert result["resolved_question"] == result["question"]
    assert client.inputs[1][1]["history"] == []
    assert result["message"] == "Please specify the following details: product or account type."


@pytest.mark.parametrize("new_text,expected", [("Fee is USD 20.", "answer"), ("Fee is USD 200.", "review")])
def test_quote_repair_keeps_claim_immutable(tmp_path, new_text, expected):
    doc = Store(tmp_path).ingest(b"Fee is USD 20.", "manual.txt")
    block = doc["blocks"][0]
    block["kind"] = "table"
    def draft(text, quote):
        return {"status": "answer", "claims": [{"text": text, "citations": [{"id": block["id"], "quote": quote}]}]}
    client = Script([{}, draft("Fee is USD 20.", "Paraphrased fee USD 20"), draft(new_text, block["text"]),
                     {"supported": True, "complete": True, "conflict": False}])
    result = qa.answer([doc], "What fee applies?", ModelConfig(), client=client)
    assert result["status"] == expected
    assert len(client.inputs) == (4 if expected == "answer" else 3)


def test_repair_locates_distant_table_label_and_value():
    source = ["Premium service"] + ["other"] * 12 + ["USD 45"]
    refs = [{"id": "tbl", "first_line": 1, "last_line": 1},
            {"id": "tbl", "first_line": 14, "last_line": 14}]
    qa.resolve_line_citations({"claims": [{"citations": refs}]}, {"tbl": source})
    assert [ref["quote"] for ref in refs] == ["Premium service", "USD 45"]


@pytest.mark.parametrize("first,last", [(0, 1), (2, 1), (1, 9), (1, 20), (True, 1)])
def test_invalid_line_ranges_cannot_create_evidence(first, last):
    ref = {"id": "tbl", "first_line": first, "last_line": last}
    qa.resolve_line_citations({"claims": [{"citations": [ref]}]}, {"tbl": ["example"] * 9})
    assert "quote" not in ref


def test_partial_clarification_preserves_pending_question_and_latest_words(tmp_path):
    doc = Store(tmp_path).ingest(b"Service A costs EUR 15.", "prices.txt")
    history = [{"role": "user", "content": "Service A.", "context": "What is the Service A fee?"},
               {"role": "assistant", "content": "Which currency?", "status": "clarify"}]
    client = Script([{"follow_up": True, "standalone_question": "What is the fee in euros?"},
                     {"status": "not_found"}])
    qa.answer([doc], "EUR.", ModelConfig(), history=history, client=client)
    payload = client.inputs[1][1]
    assert "What is the Service A fee?" in payload["question"]
    assert "EUR." in payload["question"]
    assert payload["latest_message"] == "EUR."


def test_only_repeat_values_covered_by_horizontal_pdf_cell():
    from types import SimpleNamespace
    from app.parsing import horizontal_table_rows

    class Table:
        bbox = (0, 0, 40, 15)
        col_count = 4
        rows = [
            SimpleNamespace(cells=[(0, 0, 10, 5), (10, 0, 20, 5), (20, 0, 30, 5), (30, 0, 40, 5)]),
            SimpleNamespace(cells=[(0, 5, 10, 10), (10, 5, 30, 10), None, (30, 5, 40, 10)]),
            SimpleNamespace(cells=[(0, 10, 10, 15), (10, 10, 20, 15), None, (30, 10, 40, 15)])]

        def extract(self):
            return [["Type", "A", "B", "C"], ["Renewal", "USD 10", None, "Free"], ["Delivery", "", None, "Pickup"]]

    rows = horizontal_table_rows(Table())
    assert rows[1] == ["Renewal", "USD 10", "USD 10", "Free"]
    assert rows[2] == ["Delivery", "", None, "Pickup"]


def test_existing_store_upgrades_selected_index_once(tmp_path):
    import json
    from app.policy import PARSER_VERSION
    store = Store(tmp_path)
    doc = store.ingest(b"Warranty is one year.", "manual.txt")
    path = tmp_path / doc["id"] / "index.json"
    doc["parser_version"] = "generic-v3-table-context"
    path.write_text(json.dumps(doc), encoding="utf8")
    upgraded = store.for_question(doc["id"])
    assert upgraded["parser_version"] == PARSER_VERSION
    assert upgraded["sha256"] == doc["sha256"]
    assert store.get(doc["id"]) == upgraded


def test_long_pdf_retrieves_separated_notes_on_relevant_pages(monkeypatch):
    from app import retrieval
    monkeypatch.setattr(retrieval, "CONTEXT_CHARS", 180)
    monkeypatch.setattr(retrieval, "MAX_CONTEXT_BLOCKS", 2)
    def block(i, page, text):
        return dict(id=str(i), doc_id="a", page=page, text=text, kind="text")
    blocks = [block(1, 1, "Widget replacement fee"), block(2, 1, "Other service"),
              block(3, 2, "x" * 200), block(4, 1, "1   A surcharge applies on Sundays."),
              block(5, 2, "1   The conditions apply to other products.")]
    hits, selected, _ = retrieval.select_context(blocks, "Widget")
    assert [h["id"] for h in hits] == ["1"]
    assert "4" in {b["id"] for b in selected}
    assert "5" not in {b["id"] for b in selected}
