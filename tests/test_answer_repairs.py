"""Generic regression fixtures; no Guide answer lookup or real-model claims."""
import re
import pytest
import pymupdf
from app.numeric import numeric_supported, numeric_comparison
from app.qa import answer
from app.llm import ModelConfig
from app.store import Store
from app.retrieval import select_context
from app.policy import CONTEXT_CHARS


@pytest.mark.parametrize('text', ['该指南于2027年4月21日生效。', '生效日期为2027-04-21。',
                                  '自21 April 2027起适用。'])
def test_dates_adjacent_to_chinese(text):
    assert numeric_supported(text, 'Effective 21 April 2027')
    assert not numeric_supported(text, 'Effective 22 April 2027')


def test_numeric_diagnostics_preserve_strict_counting():
    info = numeric_comparison('Fee 75; threshold 1000 twice: 1000', 'Fee 75 threshold 1000', counted=True)
    assert not info['supported'] and info['missing'] == ['1000']
    assert not numeric_comparison('Fee 80', 'Fee 75')['supported']


class Script:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []
    def call(self, system, payload):
        self.calls.append((system, payload))
        return next(self.responses)


@pytest.mark.parametrize('repair', ['valid', 'still_chinese', 'wrong_number'])
def test_english_retry_is_revalidated(tmp_path, repair):
    doc = Store(tmp_path).ingest(b'Warranty lasts 24 months from purchase.', 'manual.txt')
    def draft(text):
        return {'status':'answer', 'claims':[{'text':text, 'citations':[
            {'id':doc['blocks'][0]['id'], 'quote':doc['blocks'][0]['text']}]}]}
    first = draft('保修期为24个月。')
    second = draft({'valid':'Warranty lasts 24 months from purchase.',
                    'still_chinese':'保修期为24个月。', 'wrong_number':'Warranty lasts 48 months.'}[repair])
    model = Script({}, first, second, {'supported':True,'complete':True,'conflict':False})
    result = answer([doc], 'Warranty?', ModelConfig(), client=model)
    assert result['status'] == ('answer' if repair == 'valid' else 'review')
    assert not re.search(r'[\u3400-\u9fff]', result['message'])
    assert len(model.calls) == (4 if repair == 'valid' else 3)
    if repair == 'wrong_number':
        assert result['diagnostics'][0]['comparisons'][0]['missing'] == ['48']
        assert not result['claims'] and '48' not in result['message']


def test_complete_large_pdf_table_retains_headers_and_risks(tmp_path):
    pdf = pymupdf.open(); page = pdf.new_page(width=700, height=900)
    for x in (30, 320, 670): page.draw_line((x,30), (x,830))
    for y in range(30,831,40): page.draw_line((30,y), (670,y))
    for i in range(20):
        page.insert_text((35,50+40*i), f'Product {i} extended warranty conditions and limitations', fontsize=9)
        page.insert_text((325,50+40*i), f'Charge {i+20} subject to original terms and exclusions', fontsize=9)
    data = pdf.tobytes(); pdf.close()
    doc = Store(tmp_path).ingest(data, 'catalog.pdf')
    tables = [b for b in doc['blocks'] if b['kind'] == 'table']
    assert len(tables) == 1 and 1800 < len(tables[0]['text']) <= CONTEXT_CHARS
    assert 'Product 0' in tables[0]['text'] and 'Product 19' in tables[0]['text']
    assert 'split_source_unit' not in tables[0]['risks']
    assert 'pdf_table_alignment_unverified' in tables[0]['risks']


def test_retrieval_uses_table_geometry_not_only_list_neighbours():
    def block(id, text, **extra):
        return dict(id=id, doc_id='d', text=text, page=1, bbox=None, kind='text', **extra)
    table = block('table', 'Item | Region A | Region B\nPriority warranty | 24 | 36')
    table.update(kind='table', bbox=[0,0,400,200])
    row = block('row', 'Priority warranty'); row['bbox'] = [0,80,90,100]
    filler = [block(f'f{i}', 'unrelated material ' * 200) for i in range(10)]
    _, selected, _ = select_context([table, *filler, row], 'Priority warranty')
    assert table['id'] in {b['id'] for b in selected}
    assert sum(len(b['text']) for b in selected) <= CONTEXT_CHARS
