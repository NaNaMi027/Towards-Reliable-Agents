from app.footnotes import marked_symbols, note_bodies
from app.qualifiers import header_rows, missing_threshold_period, unacknowledged_waiver
from app.vision import targets_for
from direct_100 import load_cases


def test_original_questions_survive_expansion():
    assert load_cases(100)[:80] == load_cases(80)


def test_symbol_note_belongs_to_one_subitem_and_page():
    row = {'doc_id':'guide', 'page':2, 'kind':'table'}
    note = {'doc_id':'guide', 'page':2, 'kind':'text',
            'text':'§   A different exception applies.\n±   The fee of USD 25 will be waived.'}
    quote = 'Renewal/cancellation\n±/amendment | USD 25'
    claim = {'text':'Cancellation costs USD 25.', 'citations':[{'id':'row','quote':quote}]}
    assert marked_symbols(quote, {'cancellation'}) == {'±'}
    assert len(list(note_bodies(note['text']))) == 2
    assert unacknowledged_waiver(claim, [row], [note], 'What is the cancellation charge?')
    assert not unacknowledged_waiver(claim, [row], [note], 'What is the renewal charge?')
    assert not unacknowledged_waiver(claim, [row], [{**note,'page':3}], 'Cancellation?')


def test_header_hint_identifies_only_requested_column():
    text = 'Item | Item | Charge | Charge\nClass | Class | Public Member | Visiting Member\nTicket | Ticket | USD 10 | USD 20'
    assert ['item','charge','charge'] not in list(header_rows(text))
    block = dict(id='b', doc_id='d', name='museum.pdf', page=2, bbox=[1,1,50,40],
                 kind='table', risks=[], text=text)
    draft = {'claims':[{'text':'A Visiting Member pays USD 20.', 'citations':[{'id':'b','quote':'USD 20'}]}]}
    targets, _ = targets_for(draft,[block],'Compare Public Member and Visiting Member ticket prices.')
    assert targets[0]['requested_labels'] == ['visiting member']
    assert '20' not in str(targets[0]['requested_labels'])


def test_aggregation_window_can_appear_in_a_separate_sentence():
    assert missing_threshold_period('per account per month','Accounts above 20 visits pay a fee.')
    assert not missing_threshold_period('per account per month','Accounts above 20 visits pay a fee. Visits are counted monthly.')

