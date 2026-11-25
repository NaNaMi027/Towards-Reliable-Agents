"""Check per-claim numerical support with scripted model responses."""
import pytest
from app.numeric import numbers, numeric_supported
from app.qa import checked_claims
from app.vision import verify_visual
from test_vision import Script


@pytest.mark.parametrize('text,tokens',[('Fee 80¹',['80','1']),('Note ¹²',['12']),('x₂',['2'])])
def test_script_digits_do_not_attach_to_amounts(text,tokens):
    assert numbers(text)==tokens
    assert not numeric_supported('801', 'Fee 80¹')


def observation(cid,text):
    return dict(citation_id=cid,transcription=text,row_label='Primary item',column_label='Requested product',
                conditions='',legible=True,unambiguous=True,needs_other_page=False)


def test_claims_cannot_borrow_numbers_from_other_claims():
    blocks=[dict(id=str(i),doc_id='d',name='a.pdf',page=1,bbox=[0,0,10,10],risks=[],kind='text') for i in range(2)]
    draft={'claims':[{'text':f'Fee {n}', 'citations':[{'id':str(i),'quote':f'Fee {n}'}]} for i,n in enumerate([80,70])]}
    model=Script({'observations':[observation('v1','Fee 70'),observation('v2','Fee 80')]})
    result=verify_visual(model,'Fees?',draft,blocks,lambda _:([{'url':'pixels','label':'test'}],[]))
    assert result['status']=='failed' and result['diagnostics']['missing']==['80']


@pytest.mark.parametrize('risk,passed',[('visual_content_present',True),('complex_layout',False),
    ('pdf_table_alignment_unverified',False),('extractor_disagreement',False),('stale_parser_index',False)])
def test_advisory_images_do_not_remove_real_source_risks(risk,passed):
    block={'id':'b','text':'Warranty lasts 24 months.', 'risks':[risk]}
    draft={'claims':[{'text':block['text'],'citations':[{'id':'b','quote':block['text']}]}]}
    selected,reason=checked_claims(draft,[block])
    assert (reason=='passed')==passed
