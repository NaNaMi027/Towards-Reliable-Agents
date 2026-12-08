import pytest

from app.llm import ModelConfig
from app.qa import answer
from app.qualifiers import missing_basis, qualifier_issue, standalone_note_price, omitted_surcharge
from app.store import Store
from app.vision import targets_for


def issue(claim, quote, reading, conditions=''):
    block = {'id': 't', 'doc_id': 'demo', 'name': 'museum.pdf', 'page': 1, 'bbox': [0, 0, 100, 40],
             'kind': 'table', 'risks': ['merged_or_empty_cells'],
             'text': 'Ticket | Adult | Museum Member | Guest\n' + quote}
    draft = {'claims': [{'text': claim, 'citations': [{'id': 't', 'quote': quote}]}]}
    targets, expected = targets_for(draft, [block])
    obs = {'v1': {'column_label': reading, 'row_label': 'Admission', 'transcription': reading,
                  'conditions': conditions}}
    return qualifier_issue(draft, [block], targets, expected, obs, "What is the admission price?")


def test_cross_column_agreement_with_wrong_reader_is_withheld():
    row = 'Admission | USD 15 | USD 10 | Waived'
    assert issue('Admission for a Museum Member is waived.', row, 'Museum Member: waived')['reason'] == 'conflicting_column_price'
    assert issue('Admission for a Museum Member is USD 10.', row, 'Museum Member: USD 10') is None


def test_blank_cannot_confirm_a_neighbouring_price():
    row = 'Admission | USD 15 | [empty] | Waived'
    assert issue('Admission for a Museum Member is waived.', row, 'Museum Member: waived')['reason'] == 'conflicting_column_price'


def test_claim_cannot_introduce_a_column_not_in_independent_reading():
    row = 'Admission | USD 15 | USD 10 | Waived'
    assert issue('Admission for a Museum Member is USD 10.', row, 'Charge: USD 10')['reason'] == 'unconfirmed_column'
    assert issue('The admission price is USD 10.', row, 'Charge: USD 10') is None


@pytest.mark.parametrize(('claim','basis'), [
    ('The charge is EUR 20.', 'event'),
    ('The charge is EUR 20 for each visit.', None),
    ('The charge is EUR 20 per month.', 'event'),
    ('The rate is 3% per annum.', None)])
def test_per_event_applies_to_fee_and_accepts_grounded_paraphrase(claim, basis):
    assert missing_basis(claim, 'Visits requiring assistance: on each occurrence') == basis


@pytest.mark.parametrize(('statement','status'), [
    ('The maintenance fee is USD 12.', 'review'),
    ('The maintenance fee is USD 12 per account.', 'answer')])
def test_non_pdf_release_checks_short_cited_basis(tmp_path, statement, status):
    doc = Store(tmp_path).ingest(b'The maintenance fee is USD 12 per account.', 'subscriptions.txt')
    block = doc['blocks'][0]

    class Model:
        replies = iter([{}, {'status': 'answer', 'claims': [{'text': statement, 'citations': [
            {'id': block['id'], 'quote': block['text']}]}]}, {'supported': True, 'complete': True, 'conflict': False}])

        def call(self, *args, **kwargs):
            return next(self.replies)

    result = answer([doc], 'What does maintenance cost?', ModelConfig(), client=Model())
    assert result['status'] == status
    if status == 'review':
        assert result['claims'] == [] and 'USD 12' not in result['message']


def test_additional_note_price_needs_its_applicable_row():
    blocks = {
        'main': {'id': 'main', 'doc_id': 'rates', 'page': 2, 'kind': 'table', 'text': 'Entry | USD 10'},
        'note': {'id': 'note', 'doc_id': 'rates', 'page': 3, 'kind': 'text', 'text': '2   A weekend booking costs USD 8 extra.'},
    }
    base = {'text': 'Entry costs USD 10.', 'citations': [{'id': 'main'}]}
    note = 'There is an additional USD 8 booking fee.'
    assert standalone_note_price(note, [{'id': 'note'}], blocks, [base])
    assert not standalone_note_price(note, [{'id': 'note'}, {'id': 'main'}], blocks, [base])
    assert not standalone_note_price(note, [{'id': 'note'}], blocks, [])

def test_waived_price_must_acknowledge_applicable_external_cost():
    waiver = "The admission fee is waived."
    condition = "Third-party charges may still apply."
    assert omitted_surcharge(waiver, condition, waiver, "What does admission cost?")
    assert not omitted_surcharge(waiver, condition, waiver + " Third-party charges may apply.", "")
    assert not omitted_surcharge(waiver, condition, waiver, "Compare the fees excluding third-party charges.")
    assert not omitted_surcharge(waiver, "There are no surcharges.", waiver, "")

def test_shared_reading_cannot_support_an_unsolicited_subset_on_sparse_row():
    row = 'Admission | [empty] | USD 10 | [empty]'
    obs = 'Charge across Adult / Museum Member / Guest: USD 10'
    assert issue('Admission is USD 10 for a Museum Member.', row, obs)['reason'] == 'ambiguous_column_scope'
    assert issue('Admission is USD 10.', row, obs) is None

def test_web_endpoint_returns_source_without_withheld_candidate(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, qa

    store = Store(tmp_path)
    monkeypatch.setattr(main, 'store', store)
    with TestClient(main.app) as browser:
        resp = browser.post('/api/documents', files={'file': ('club.txt', b'Club membership costs EUR 25 per account.')})
        doc_id = resp.json()['id']
        block = store.get(doc_id)['blocks'][0]
        class Model:
            def call(self, prompt, payload):
                if prompt == qa.PLAN:
                    return {}
                return {'status': 'answer', 'claims': [{'text': 'Membership costs EUR 25.',
                        'citations': [{'id': block['id'], 'quote': block['text']}]}]}
        monkeypatch.setattr(qa, 'Client', lambda config: Model())
        response = browser.post('/api/ask', json={'question': 'How much is membership?',
                                'offline': False, 'document_ids': [doc_id]})
    assert response.status_code == 200
    record = response.json()
    assert record['status'] == 'review' and record['claims'] == []
    assert 'EUR 25' not in record['message']
    assert record['evidence'][0]['id'] == block['id']
    assert record['diagnostics'][0]['reason'] == 'unconfirmed_billing_basis'
