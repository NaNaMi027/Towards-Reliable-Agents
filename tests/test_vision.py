# 视觉链路测试：使用真实 PDF 渲染和模拟模型，检查图像传输、盲读、逐项核验及失败回退。
import base64
import copy
import io
import json

import httpx
import pymupdf
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app import main
from app.llm import Client, ModelConfig, ModelError
from app.qa import answer
from app.store import Store
from app.vision import PdfImages, test_image_reading as image_probe


# 记录调用内容并按顺序返回预设值，便于检查每个核验阶段。
class Script:
    # 保存资料的预期文件指纹，渲染时用于检查原件是否变化。
    def __init__(self,*results):
        self.results=iter(results);self.calls=[]
    # 按顺序取出模拟响应；预设异常用于测试失败分支。
    def call(self,system,payload,images=None):
        self.calls.append((system,payload,images))
        value=next(self.results)
        if isinstance(value,Exception):raise value
        return value


@pytest.fixture
# 准备合成 PDF、候选结论和各阶段模拟核验结果。
def case(tmp_path):
    store=Store(tmp_path)
    pdf=pymupdf.open();page=pdf.new_page()
    page.insert_text((40,50),'Item A has a recorded price of 75 dollars under the standard conditions.')
    doc=store.ingest(pdf.tobytes(),'catalog.pdf');pdf.close()
    b=doc['blocks'][0];b['risks']=['pdf_table_alignment_unverified','complex_layout']
    draft={'status':'answer','claims':[{'text':b['text'],'citations':[{'id':b['id'],'quote':b['text']}]}]}
    read={'observations':[{'citation_id':'v1','transcription':b['text'],'row_label':'Item A',
                           'column_label':'price','conditions':'standard conditions',
                           'legible':True,'unambiguous':True,'needs_other_page':False}]}
    compare={'checks':[{'citation_id':'v1','matches':True}],'conflict':False}
    semantic={'supported':True,'complete':True,'conflict':False}
    return store,doc,draft,read,compare,semantic


# 按指定的观察、比较和语义结果执行一次视觉测试。
def run_case(case,read=None,compare=None,provider=True,semantic=None):
    store,doc,draft,reading,comparison,verification=case
    model=Script({},draft,reading if read is None else read,
                 comparison if compare is None else compare,verification if semantic is None else semantic)
    result=answer([doc],'What is the price of Item A?',ModelConfig(vision_enabled=True),client=model,
                  image_provider=PdfImages(store,[doc]) if provider else None)
    return result,model


# 验证：原图真实且读图提示不含草稿，完整五次调用可交付。
def test_pdf_vision_success_reads_real_pixels_without_draft(case):
    result,model=run_case(case)
    assert result['status']=='answer'
    visual=result['visual_verification'];assert visual['status']=='passed' and len(visual['images'])==4
    assert len(model.calls)==5
    _,payload,images=model.calls[2]
    assert 'draft' not in payload and 'expected' not in payload and 'evidence' not in payload
    assert case[2]['claims'][0]['text'] not in json.dumps(payload)
    nonblank=0
    for image in images:
        data=base64.b64decode(image['url'].split(',',1)[1]);assert data.startswith(b'\x89PNG')
        bitmap=Image.open(io.BytesIO(data));assert max(bitmap.size)<=1800
        nonblank += bitmap.convert('L').getextrema()[0]<200
    assert nonblank>=2 # The deliberately blank bottom half remains faithfully blank.
    assert 'data:image' not in json.dumps(result)
    assert result['evidence'][0]['risks'] # Original risks stay visible, never erased.


@pytest.mark.parametrize('failure',['missing','duplicate','wrong_id','unclear','ambiguous','cross_page','number','not_bool','empty','no_row','no_column'])
# 验证：缺失、重复、歧义、错数字和缺少行列标签均回退。
def test_bad_visual_observations_fail_closed(case,failure):
    read=copy.deepcopy(case[3]);obs=read['observations'][0]
    if failure=='missing':read['observations']=[]
    if failure=='duplicate':read['observations'].append(dict(obs))
    if failure=='wrong_id':obs['citation_id']='invented'
    if failure=='unclear':obs['legible']=False
    if failure=='ambiguous':obs['unambiguous']=False
    if failure=='cross_page':obs['needs_other_page']=True
    if failure=='number':obs['transcription']=obs['transcription'].replace('75','70')
    if failure=='not_bool':obs['legible']='true'
    if failure=='empty':obs['transcription']=''
    if failure=='no_row':obs['row_label']=''
    if failure=='no_column':obs['column_label']=''
    result,model=run_case(case,read=read)
    assert result['status']=='review' and result['claims']==[]
    assert result['visual_verification']['status']=='failed'
    assert len(model.calls)==3
    if failure=='number':
        diagnostics=result['visual_verification']['diagnostics']
        assert diagnostics['citation_id']=='v1' and '75' in diagnostics['missing']
        assert '70' in diagnostics['observed'] and diagnostics['counted'] is False
        assert diagnostics['unverified'] is True
        assert '75' in diagnostics['source_quote']
        assert '70' in diagnostics['independent_reading']['transcription']
        assert any(t['stage']=='视觉数字差异' and '75' in t['detail'] for t in result['trace'])


@pytest.mark.parametrize('comparison',[{'ok':True},{'checks':[],'conflict':False},
    {'checks':[{'citation_id':'v1','matches':False}],'conflict':False},
    {'checks':[{'citation_id':'v1','matches':True}],'conflict':True},
    {'checks':[{'citation_id':'other','matches':True}],'conflict':False}])
# 验证：数字相同但图文对应失败时仍拒绝放行。
def test_same_number_does_not_override_semantic_mismatch(case,comparison):
    result,_=run_case(case,compare=comparison)
    assert result['status']=='review' and not result['claims']


@pytest.mark.parametrize('risk',['stale_parser_index','broken_encoding','split_source_unit','unknown_risk'])
# 验证：视觉不能消除坏编码、旧索引等非版面风险。
def test_vision_cannot_clear_unrelated_risks(case,risk):
    case[1]['blocks'][0]['risks'].append(risk)
    result,model=run_case(case)
    assert result['status']=='review' and len(model.calls)==2


# 验证：视觉通过后仍须通过最终语义检查。
def test_visual_pass_still_requires_final_semantic_check(case):
    result,_=run_case(case,semantic={'supported':False,'complete':True,'conflict':False})
    assert result['status']=='review' and result['visual_verification']['status']=='passed'
    assert not result['claims']


# 验证：渲染器缺失和模型错误不冒充视觉通过。
def test_no_renderer_or_model_error_is_not_visual_success(case):
    result,model=run_case(case,provider=False)
    assert result['status']=='review' and len(model.calls)==2
    result,_=run_case(case,read=ModelError('HTTP 400 images unsupported'))
    assert result['status']=='review' and result['visual_verification']['status']=='failed'


# 验证：原件指纹改变和页数超限被拒绝。
def test_original_fingerprint_and_page_budget(case):
    store,doc,*_=case
    provider=PdfImages(store,[doc])
    with pytest.raises(ModelError,match='超过'):
        provider([dict(doc['blocks'][0],page=i) for i in range(1,5)])
    store.source(doc['id']).write_bytes(b'changed')
    with pytest.raises(ModelError,match='指纹'):
        provider(doc['blocks'])


# 验证：渲染图片总字节数不能超预算。
def test_render_byte_budget(case,monkeypatch):
    monkeypatch.setattr('app.vision.VISION_MAX_BYTES',1)
    with pytest.raises(ModelError,match='预算'):PdfImages(case[0],[case[1]])(case[1]['blocks'])


# 验证：文本资料不伪称经过 PDF 读图。
def test_text_document_never_claims_visual_verification(tmp_path):
    doc=Store(tmp_path).ingest(b'Warranty lasts 24 months from purchase.','manual.txt');b=doc['blocks'][0]
    draft={'status':'answer','claims':[{'text':b['text'],'citations':[{'id':b['id'],'quote':b['text']}]}]}
    model=Script({},draft,{'supported':True,'complete':True,'conflict':False})
    result=answer([doc],'warranty',ModelConfig(vision_enabled=True),client=model)
    assert result['status']=='answer' and result['visual_verification']['status']=='not_applicable'
    assert all(call[2] is None for call in model.calls)


# 验证：模型名、图片数组及官方参数按预期传输。
def test_deepseek_multimodal_wire_format(monkeypatch):
    original=httpx.Client
    # 检查发出的 HTTP 请求，并返回可控响应。
    def respond(request):
        body=json.loads(request.content)
        assert request.url.host=='api.deepseek.com'
        assert body['model']=='my-vision-model'
        assert body['thinking']=={'type':'disabled'} and body['response_format']=={'type':'json_object'}
        content=body['messages'][1]['content']
        assert content[0]['type']=='text' and content[2]['type']=='image_url'
        assert content[2]['image_url']['url'].startswith('data:image/png;base64,')
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'stop'}]})
    transport=httpx.MockTransport(respond)
    monkeypatch.setattr('app.llm.httpx.Client',lambda **kw:original(transport=transport,**kw))
    assert Client(ModelConfig(vision_model='my-vision-model')).call('JSON',{},images=[{'label':'p1','url':'data:image/png;base64,AA=='}])=={'ok':True}


# 验证：截断返回即使能解析成 JSON 也不得通过。
def test_truncated_json_is_rejected(monkeypatch):
    original=httpx.Client
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'length'}]}))
    monkeypatch.setattr('app.llm.httpx.Client',lambda **kw:original(transport=transport,**kw))
    with pytest.raises(ModelError):Client(ModelConfig()).call('JSON',{})


@pytest.mark.parametrize('choice',[None,0,'invalid'])
# 验证：损坏的 choices 项转为可理解错误。
def test_malformed_model_choice_is_handled(monkeypatch,choice):
    original=httpx.Client
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'choices':[choice]}))
    monkeypatch.setattr('app.llm.httpx.Client',lambda **kw:original(transport=transport,**kw))
    with pytest.raises(ModelError):Client(ModelConfig()).call('JSON',{})


# 验证：随机图片测试不会在提示中泄漏正确数字。
def test_random_image_probe_does_not_send_answer_in_text(monkeypatch):
    monkeypatch.setattr('app.vision.secrets.choice',lambda _: '7')
    model=Script({'code':'777777'})
    assert image_probe(model)['vision'] is True
    assert '777777' not in json.dumps(model.calls[0][1])
    assert model.calls[0][2][0]['url'].startswith('data:image/png;base64,')
    with pytest.raises(ModelError):image_probe(Script({'ok':True}))


# 验证：问答 HTTP 接口通过服务器原件执行渲染。
def test_vision_http_endpoint_uses_server_original(case,monkeypatch):
    store,doc,draft,read,comparison,semantic=case
    monkeypatch.setattr(main,'store',store)
    # Persist the deliberate table risk for this test, as API reloads from the index.
    index=store.source(doc['id']).parent/'index.json'
    index.write_text(json.dumps(doc),encoding='utf-8')
    model=Script({},draft,read,comparison,semantic)
    monkeypatch.setattr('app.qa.Client',lambda _:model)
    response=TestClient(main.app).post('/api/ask',json={'question':'Item A price?',
        'document_ids':[doc['id']],'offline':False,'config':{'vision_enabled':True}})
    assert response.status_code==200 and response.json()['status']=='answer'
    assert len(response.json()['visual_verification']['images'])==4
