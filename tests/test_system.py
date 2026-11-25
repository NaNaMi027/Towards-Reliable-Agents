# 基础功能测试：用临时资料和可控模拟模型验证问答、解析及 API；通过不等于真实模型准确率。
import io
from pathlib import Path
import pytest
import pymupdf
from docx import Document
from openpyxl import Workbook
from fastapi.testclient import TestClient
from app.store import Store
from app.llm import ModelConfig, ModelError, Client
from app.qa import answer, checked_claims
from app import main


# 按预设顺序返回模拟模型结果，隔离外部 API。
class Fake:
    # 保存模拟响应及调用记录，供测试按步骤检查。
    def __init__(self, responses):
        self.responses = iter(responses)
    # 按顺序取出模拟响应；预设异常用于测试失败分支。
    def call(self, *args):
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value


@pytest.fixture
# 构造临时测试文档，不影响用户资料。
def doc(tmp_path):
    return Store(tmp_path).ingest(b'Warranty lasts 24 months from purchase. Water damage is excluded.', 'policy.txt')


# 用测试片段构造带引用的候选回答。
def draft(doc, text='Warranty lasts 24 months from purchase.'):
    return {'status':'answer','claims':[{'text':text,'citations':[{'id':doc['blocks'][0]['id'],
              'quote':'Warranty lasts 24 months from purchase.'}]}]}


# 验证：完整引用和语义检查通过后才允许直接回答。
def test_verified_answer(doc):
    fake=Fake([{'query':'warranty'},draft(doc),{'supported':True,'complete':True,'conflict':False}])
    result=answer([doc],'How long is the warranty?',ModelConfig(),client=fake)
    assert result['status']=='answer'
    assert len(result['trace']) >= 5


@pytest.mark.parametrize('fault', ['number','fake_id','fake_quote','risk','empty','malformed'])
# 验证：伪造引用、缺少证据及来源风险会阻止草稿交付。
def test_hard_gate(doc, fault):
    data=draft(doc)
    if fault=='number': data['claims'][0]['text']='Warranty lasts 36 months.'
    if fault=='fake_id': data['claims'][0]['citations'][0]['id']='unknown'
    if fault=='fake_quote': data['claims'][0]['citations'][0]['quote']='Warranty lasts forever.'
    if fault=='risk': doc['blocks'][0]['risks']=['merged_cells']
    if fault=='empty': data['claims']=[]
    if fault=='malformed': data['claims'][0]['citations']=None
    result=answer([doc],'warranty?',ModelConfig(),client=Fake([{'query':'warranty'},data]))
    assert result['status']=='review'
    assert result['claims']==[]
    assert '36' not in result['message']


@pytest.mark.parametrize('flag', ['supported','complete','conflict'])
# 验证：语义支持、完整性或冲突检查不满足时回退。
def test_semantic_gate(doc,flag):
    flags={'supported':True,'complete':True,'conflict':False}
    flags[flag]=not flags[flag]
    result=answer([doc],'warranty?',ModelConfig(),client=Fake([{},draft(doc),flags]))
    assert result['status']=='review'
    assert not result['claims']


@pytest.mark.parametrize('status',['not_found','clarify','out_of_scope','garbage'])
# 验证：澄清、依据不足及范围外分支正确返回。
def test_statuses(doc,status):
    result=answer([doc],'warranty?',ModelConfig(),client=Fake([{}, {'status':status}]))
    assert result['status']!='answer'
    assert result['claims']==[]
    if status=='out_of_scope': assert result['status']=='not_found'


# 验证：模型异常与离线模式不会产生未经核验的答案。
def test_failure_offline(doc):
    result=answer([doc],'warranty',ModelConfig(),client=Fake([ModelError('offline')]))
    assert result['status']=='review'
    assert answer([doc],'warranty',ModelConfig(),offline=True)['mode']=='offline'
    assert answer([], 'test',ModelConfig())['status']=='not_found'


@pytest.mark.parametrize('long_document', [False, True])
def test_offline_cross_language_no_match_is_explicit(tmp_path, long_document):
    text = 'Warranty lasts 24 months from purchase.'
    if long_document:
        text = '\n\n'.join([text] * 800)
    source = Store(tmp_path).ingest(text.encode(), 'policy.txt')
    result = answer([source], '保修期是多久？', ModelConfig(), offline=True, client=Fake([]))
    assert result['status'] == 'review' and result['mode'] == 'offline'
    assert result['evidence'] == [] and result['claims'] == []
    assert 'No offline keyword matches' in result['message'] and 'does not mean the document has no answer' in result['message']
    assert 'excerpts below' not in result['message']
    assert any('关键词命中 0 个片段' in e['detail'] for e in result['trace'])
    matched = answer([source], 'warranty', ModelConfig(), offline=True, client=Fake([]))
    assert matched['evidence'] and len(matched['evidence']) <= 6
    assert 'excerpts below are for source review' in matched['message']
    assert matched['claims'] == []


# 验证：多种办公格式能保留内容及来源。
def test_multiformat(tmp_path):
    store=Store(tmp_path)
    csv=store.ingest('产品,保修月数\n相机,24\n镜头,12'.encode(),'catalog.csv')
    assert '保修月数: 24' in csv['blocks'][0]['text']
    assert not csv['blocks'][0]['risks']
    word=Document();word.add_paragraph('Leave entitlement is 18 days.');buf=io.BytesIO();word.save(buf)
    assert '18 days' in store.ingest(buf.getvalue(),'hr.docx')['blocks'][0]['text']
    book=Workbook();sheet=book.active;sheet.append(['Item','Stock']);sheet.append(['Bolt',25]);sheet.append(['Nut','=1+2']);buf=io.BytesIO();book.save(buf)
    xlsx=store.ingest(buf.getvalue(),'inventory.xlsx')
    assert not xlsx['blocks'][0]['risks']
    assert 'formula_not_evaluated' in xlsx['blocks'][1]['risks']
    assert store.ingest(b'# Shipping\n\nDelivery takes five days.','shipping.md')['count']==2


# 验证：数字 PDF 可提取，扫描页标记为需看原图。
def test_pdf_and_scan(tmp_path):
    pdf=pymupdf.open();page=pdf.new_page();page.insert_text((50,50),'Warranty lasts 24 months. Water damage is excluded.');pdf.new_page()
    store=Store(tmp_path);doc=store.ingest(pdf.tobytes(),'manual.pdf');pdf.close()
    assert doc['pages']==2
    assert any('scan_or_sparse_page' in b['risks'] for b in doc['blocks'])
    assert all(b['bbox'] for b in doc['blocks'])


# 验证：上传问答接口可用，密钥不进入资料记录。
def test_api_and_secret(tmp_path,monkeypatch):
    monkeypatch.setattr(main,'store',Store(tmp_path));client=TestClient(main.app)
    response=client.post('/api/documents',files={'file':('../policy.txt',b'Warranty lasts 24 months.')})
    assert response.status_code==200
    doc_id=response.json()['id']
    assert response.json()['name']=='policy.txt'
    body={'question':'warranty','document_ids':[doc_id],'offline':True,'config':{'api_key':'test-secret'}}
    result=client.post('/api/ask',json=body)
    assert result.status_code==200
    assert 'test-secret' not in result.text
    assert all(b'test-secret' not in p.read_bytes() for p in tmp_path.rglob('*') if p.is_file())
    assert client.post('/api/ask',json=body,headers={'origin':'https://evil.example'}).status_code==403
    assert client.get(f'/api/documents/{doc_id}/pages/1').status_code==404
    assert client.delete(f'/api/documents/{doc_id}').status_code==200
    assert not client.get('/api/documents').json()


@pytest.mark.parametrize('url',['ftp://example.org','http://example.org','https://user:pass@example.org'])
# 验证：非法或不安全的服务地址被拒绝。
def test_bad_endpoint(url):
    with pytest.raises(ModelError): Client(ModelConfig(base_url=url))


# 验证：研究策略和正常问答流程相互隔离。
def test_research_isolation(doc,tmp_path):
    from app.experiments import run
    result=run('raw',[doc],'warranty',ModelConfig(),Store(tmp_path),offline=True)
    assert result['status']=='not_run'
    assert 'research_skip_semantic' not in main.Ask.model_fields


# 验证：原页、裁图和下载接口能读取真实来源。
def test_pdf_evidence_api(tmp_path,monkeypatch):
    store=Store(tmp_path);pdf=pymupdf.open();p=pdf.new_page();p.insert_text((50,50),'This is a complete source paragraph for image testing.')
    doc=store.ingest(pdf.tobytes(),'test.pdf');pdf.close()
    monkeypatch.setattr(main,'store',store);client=TestClient(main.app)
    block=doc['blocks'][0]
    for url in (f'/api/documents/{doc["id"]}/pages/1',f'/api/documents/{doc["id"]}/blocks/{block["id"]}/image'):
        result=client.get(url)
        assert result.status_code==200
        assert result.content.startswith(b'\x89PNG')
    assert client.get(f'/api/documents/{doc["id"]}/blocks/missing/image').status_code==404


@pytest.mark.parametrize('code,body', [(401,{}),(200,{'choices':[]}),(200,{'choices':[{'message':{'content':'not json'}}]})])
# 验证：HTTP 异常及损坏模型返回可控回退。
def test_model_transport_failures(monkeypatch,code,body):
    import httpx
    import app.llm as module
    original=httpx.Client
    transport=httpx.MockTransport(lambda request: httpx.Response(code,json=body))
    monkeypatch.setattr(module.httpx,'Client',lambda **kwargs: original(transport=transport,**kwargs))
    with pytest.raises(ModelError): Client(ModelConfig(model='test')).call('json',{})


# 验证：正常兼容接口的 JSON 能被读取。
def test_model_transport_success(monkeypatch):
    import httpx
    import app.llm as module
    original=httpx.Client
    # 检查发出的 HTTP 请求，并返回可控响应。
    def respond(request):
        assert str(request.url)=='https://api.example.com/v1/chat/completions'
        assert request.headers['authorization']=='Bearer dummy'
        return httpx.Response(200,json={'choices':[{'message':{'content':'```json\n{"ok": true}\n```'}}]})
    transport=httpx.MockTransport(respond)
    monkeypatch.setattr(module.httpx,'Client',lambda **kwargs: original(transport=transport,**kwargs))
    result=Client(ModelConfig(base_url='https://api.example.com/v1',model='test',api_key='dummy')).call('json',{})
    assert result=={'ok':True}
