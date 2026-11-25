import pytest
from app.numeric import numeric_comparison
from app.qa import checked_claims
from app.vision import verify_visual, PdfImages
from test_vision import Script, case


@pytest.mark.parametrize('claim,ok', [('Under section B7, the fee is HK$25.',True),
    ('Under B7. The fee is HK$25.',True),('Under B8, the fee is HK$25.',False),
    ('Under B7, the fee is HK$35.',False),('Under B7, the rate is 25%.',False)])
def test_only_source_heading_digits_are_excluded(claim,ok):
    info=numeric_comparison(claim,['HK$25 per transaction'],context=['B7. Local services'])
    assert info['supported']==ok
    assert info['heading_identifiers']==['B7']


@pytest.mark.parametrize('other_page,ok',[(1,True),(2,False)])
def test_heading_must_belong_to_cited_page(other_page,ok):
    b=dict(id='row',doc_id='d',page=1,text='HK$25 per transaction',risks=[])
    heading=dict(id='title',doc_id='d',page=other_page,text='B7. Local services',risks=[])
    draft={'claims':[{'text':'Under B7, the fee is HK$25.', 'citations':[{'id':'row','quote':b['text']}]}]}
    assert (checked_claims(draft,[b,heading])[1]=='passed')==ok


def test_visual_keeps_heading_context_without_giving_draft_to_reader():
    b=dict(id='row',doc_id='d',page=1,name='manual.pdf',bbox=[1,1,40,40],text='HK$25 per transaction',kind='text',risks=[])
    h=dict(id='h',doc_id='d',page=1,text='B7. Local services',risks=[])
    draft={'claims':[{'text':'Under B7, the fee is HK$25.', 'citations':[{'id':'row','quote':b['text']}]}]}
    obs=dict(citation_id='v1',transcription=b['text'],row_label='',column_label='',conditions='',legible=True,unambiguous=True,needs_other_page=False)
    model=Script({'observations':[obs]}, {'checks':[{'citation_id':'v1','matches':True}],'conflict':False})
    result=verify_visual(model,'Local service fee?',draft,[b],lambda _:([{'url':'pixels','label':'page'}],[]),context_blocks=[b,h])
    assert result['status']=='passed'
    assert 'B7' not in str(model.calls[0][1])


def test_focus_images_have_pdf_coordinates_and_budget(case):
    store,doc,*_=case
    block=dict(doc['blocks'][0],bbox=[10,10,570,55])
    images,manifest=PdfImages(store,[doc])([block,block])
    assert len(images)==5 # full + two overview tiles + two overlapping focus tiles
    focus=[m for m in manifest if m['region'].startswith('引用区域')]
    assert len(focus)==2 and focus[0]['clip'][2]>focus[1]['clip'][0]
    assert all(m['coordinate_unit']=='PDF points' and max(m['width'],m['height'])<=1800 for m in manifest)
    assert all('page_rect' in i['label'] and 'clip' in i['label'] for i in images)


def test_wrong_note_is_still_rejected():
    b=dict(id='n',doc_id='d',page=1,name='a.pdf',bbox=[1,1,100,10],kind='text',risks=[])
    draft={'claims':[{'text':'The conversion charge is 1.95%.','citations':[{'id':'n','quote':'A conversion charge of 1.95% applies.'}]}]}
    obs=dict(citation_id='v1',transcription='1 Surcharges may apply.',row_label='',column_label='',conditions='',legible=True,unambiguous=True,needs_other_page=False)
    result=verify_visual(Script({'observations':[obs]}),'Conversion charge?',draft,[b],lambda _:([{'url':'pixels','label':'page'}],[]))
    assert result['status']=='failed' and result['diagnostics']['missing']==['1.95%']


def test_large_table_four_detail_tiles_keep_original_page(case):
    store,doc,*_=case
    block=dict(doc['blocks'][0],kind='table',bbox=[10,10,580,800])
    images,manifest=PdfImages(store,[doc])([block])
    assert len(images)==7 and manifest[0]['region']=='整页'
    assert len([m for m in manifest if m['region']=='引用区域 表格分区'])==4
    assert all(max(m['width'],m['height'])<=1800 for m in manifest)
