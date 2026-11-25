import pytest
from app.numeric import numeric_supported
from app.qa import checked_claims, answer
from app.llm import ModelConfig


@pytest.mark.parametrize('value',['2027-04-21','21 April 2027','April 21, 2027',
    '21st Apr. 2027','2027年4月21日'])
def test_calendar_equivalence(value):
    assert numeric_supported(value,'Effective 21 April 2027')
    assert numeric_supported('21 April 2027',value,counted=True)


@pytest.mark.parametrize('value',['2027-04-22','21 May 2027','21 April 2028',
    '2027-02-30','04/21/2027','21/04/2027'])
def test_changed_invalid_or_ambiguous_dates_fail(value):
    assert not numeric_supported(value,'Effective 21 April 2027')


@pytest.mark.parametrize('claim,source',[
    ('2027-04-21 fee HK$80','21 April 2027 fee HK$60'),
    ('2027-04-21 rate 2%','21 April 2027 rate 1%'),
    ('2027-04-21 limit 10','21 April 2027 limit -10')])
def test_date_conversion_does_not_relax_other_numbers(claim,source):
    assert not numeric_supported(claim,source)


def test_dates_cannot_be_built_by_joining_separate_quotes():
    assert not numeric_supported('2027-04-21',['21','April 2027'])
    assert not numeric_supported('21 April 2027; 21 April 2027','2027-04-21',counted=True)


def test_guide_iso_date_can_reach_semantic_check():
    block=dict(id='b1',doc_id='d1',name='manual.pdf',page=1,bbox=[1,1,40,40],
               text='Effective 1 November 2023',risks=[],location='PDF page 1')
    draft={'status':'answer','claims':[{'text':'The effective date is 2023-11-01.',
        'citations':[{'id':'b1','quote':block['text']}]}]}
    assert checked_claims(draft,[block])[1]=='passed'
    class Script:
        def __init__(self):self.responses=iter([{},draft,{'supported':True,'complete':True,'conflict':False}])
        def call(self,*args,**kwargs):return next(self.responses)
    from app.policy import PARSER_VERSION
    doc=dict(id='d1',name='manual.pdf',sha256='a'*64,parser_version=PARSER_VERSION,blocks=[block])
    result=answer([doc],'What is the effective date?',ModelConfig(),client=Script())
    assert result['status']=='answer'
    assert any(t['stage']=='语义复核' for t in result['trace'])
    draft['claims'][0]['citations'][0]['quote']='Effective from 1 November 2023'
    assert checked_claims(draft,[block])[1]=='fabricated_citation'
