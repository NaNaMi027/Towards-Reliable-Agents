# 回归与通用性测试：覆盖历史缺陷、跨领域多格式资料、列顺序变化、评测口径和 CLI。
import io
import json
from itertools import permutations
import httpx
import pytest
import pymupdf
from docx import Document
from openpyxl import Workbook
from app.parsing import decode
from app.store import Store
from app.qa import answer, checked_claims
from app.llm import Client, ModelConfig, ModelError
from app.retrieval import retrieve, select_context
from app.policy import CONTEXT_CHARS, PARSER_VERSION
from app.evaluation import evaluate, metrics, load_cases


# 返回指定测试响应，支持有意制造异常与失败分支。
class ScriptedModel:
    # 保存模拟响应及调用记录，供测试按步骤检查。
    def __init__(self, *values):
        self.values = iter(values)
    # 按顺序取出模拟响应；预设异常用于测试失败分支。
    def call(self, *args):
        return next(self.values)


@pytest.mark.parametrize('encoding', ['utf-8','utf-8-sig','utf-16','gb18030'])
# 验证：常见中文编码可正确识别。
def test_chinese_encodings(encoding):
    original = '中文产品的保修期为24个月。'
    assert decode(original.encode(encoding)) == original


# 验证：缺少 BOM 的 UTF-16 不被误判为可靠文本。
def test_utf16_without_bom_rejected():
    with pytest.raises(ValueError):
        decode('english'.encode('utf-16-le'))


# 验证：单列 CSV 不被误拆，空值保留风险。
def test_single_column_csv_and_missing_values(tmp_path):
    store = Store(tmp_path)
    doc = store.ingest(b'Product\nCamera\nLens\n', 'one.csv')
    assert [b['text'] for b in doc['blocks']] == ['Product: Camera','Product: Lens']
    blank = store.ingest(b'Item,Price\nCamera,\n','blank.csv')
    assert 'missing_cell' in blank['blocks'][0]['risks']


# 验证：Word 正文与表格顺序保留，Excel 的零值不丢失。
def test_docx_order_and_excel_zero(tmp_path):
    store = Store(tmp_path)
    word = Document();word.add_paragraph('Before table')
    table = word.add_table(rows=1, cols=1);table.cell(0,0).text='Inside table'
    word.add_paragraph('After table');buf=io.BytesIO();word.save(buf)
    doc=store.ingest(buf.getvalue(),'order.docx')
    assert [b['text'] for b in doc['blocks']] == ['Before table','Inside table','After table']
    book=Workbook();book.active.append([0,'value']);book.active.append(['zero',0]);buf=io.BytesIO();book.save(buf)
    doc=store.ingest(buf.getvalue(),'zero.xlsx')
    assert doc['blocks'][0]['text']=='0: zero | value: 0'
    assert not doc['blocks'][0]['risks']


@pytest.mark.parametrize('status', [[],{},None,7,False])
# 验证：模型返回无效状态不会导致异常交付。
def test_untrusted_model_status(tmp_path,status):
    doc=Store(tmp_path).ingest(b'Warranty is valid for 24 months from purchase.','policy.txt')
    result=answer([doc],'warranty',ModelConfig(),client=ScriptedModel({}, {'status':status}))
    assert result['status']=='review' and result['claims']==[]


@pytest.mark.parametrize('content', [None,[],{},0,'',True])
# 验证：空值及非字符串 content 被转换为模型错误。
def test_null_or_nontext_api_content(monkeypatch,content):
    original=httpx.Client
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'choices':[{'message':{'content':content}}]}))
    monkeypatch.setattr('app.llm.httpx.Client',lambda **kwargs:original(transport=transport,**kwargs))
    with pytest.raises(ModelError):
        Client(ModelConfig(model='test')).call('JSON',{})


@pytest.mark.parametrize('url',['https://[bad','http://localhost:bad','https://example.org:999999'])
# 验证：损坏 URL 被拒绝而不是抛出未处理异常。
def test_malformed_url(url):
    with pytest.raises(ModelError): Client(ModelConfig(base_url=url))


@pytest.mark.parametrize('source,target', [('-10','10'),('10','-10'),('1.5','15'),('1,000','1000'),('10%','10'),('10','10%')])
# 验证：正负号、百分号等数字变异不能通过检查。
def test_numeric_mutations_rejected(source,target):
    block={'id':'b','text':f'The recorded amount is {source}.','risks':[]}
    draft={'claims':[{'text':f'The recorded amount is {target}.','citations':[{'id':'b','quote':block['text']}]}]}
    assert checked_claims(draft,[block])[1]=='numeric_mismatch'


# 验证：被切分的长来源不能假定条件完整。
def test_long_units_are_not_assumed_complete(tmp_path):
    doc=Store(tmp_path).ingest(('Policy ' * 700 + 'EXCEPTION: no refund.').encode(),'long.txt')
    assert all('split_source_unit' in b['risks'] for b in doc['blocks'])
    assert len(doc['blocks']) > 1


# 验证：上下文不超预算，邻居扩展不污染原命中。
def test_context_budget_and_neighbours():
    blocks=[dict(id=str(i),doc_id='a' if i<40 else 'b',text=(f'keyword{i} '*200)[:1700]) for i in range(80)]
    hits,selected,method=select_context(blocks,' '.join(f'keyword{i}' for i in range(0,40,3)))
    assert method=='BM25 检索'
    assert len(hits)<=12 and len(selected)<=36
    assert sum(len(b['text']) for b in selected)<=CONTEXT_CHARS
    assert len({b['id'] for b in selected})==len(selected)
    assert all(b['doc_id']=='a' for b in selected)


# 验证：重建索引保留 ID、原件与指纹。
def test_reindex_preserves_identity(tmp_path):
    store=Store(tmp_path);doc=store.ingest(b'Local warehouse policy applies.','manual.txt')
    before=store.source(doc['id']).read_bytes()
    new=store.reindex(doc['id'])
    assert new['id']==doc['id'] and new['sha256']==doc['sha256']
    assert new['parser_version']==PARSER_VERSION
    assert store.source(doc['id']).read_bytes()==before


DOMAINS=[('camera','warranty','24'),('library','loan_days','18'),('warehouse','stock','37'),
         ('course','credits','3'),('hotel','checkout_hour','11'),('sensor','threshold','-5')]


# 按指定格式生成同含义的跨领域样本字节。
def make_sample(format, subject, field, value):
    sentence=f'The {subject} record states that {field} is {value} under the standard conditions.'
    if format in {'txt','md'}: return sentence.encode()
    if format=='csv': return f'Item,{field}\n{subject},{value}\n'.encode()
    buf=io.BytesIO()
    if format=='docx':
        word=Document();word.add_paragraph(sentence);word.save(buf);return buf.getvalue()
    if format=='xlsx':
        book=Workbook();book.active.append(['Item',field]);book.active.append([subject,value]);book.save(buf);return buf.getvalue()
    pdf=pymupdf.open();page=pdf.new_page();page.insert_textbox((40,40,550,150),sentence)
    data=pdf.tobytes();pdf.close();return data


@pytest.mark.parametrize('format',['txt','md','csv','docx','xlsx','pdf'])
@pytest.mark.parametrize('subject,field,value',DOMAINS)
# 验证：跨领域乘多格式样本能走通解析检索和闸门。
def test_cross_domain_format_pipeline(tmp_path,format,subject,field,value):
    doc=Store(tmp_path).ingest(make_sample(format,subject,field,value),f'neutral-file.{format}')
    block=next(b for b in doc['blocks'] if subject in b['text'])
    assert value in block['text'] and not block['risks']
    assert retrieve(doc['blocks'],f'{subject} {field}')[0]['id']==block['id']
    draft={'status':'answer','claims':[{'text':block['text'],'citations':[{'id':block['id'],'quote':block['text']}]}]}
    model=ScriptedModel({'query':f'{subject} {field}'},draft,{'supported':True,'complete':True,'conflict':False})
    result=answer([doc],f'What is the {field} of {subject}?',ModelConfig(),client=model)
    assert result['status']=='answer'
    assert result['documents'][0]['sha256']==doc['sha256']


@pytest.mark.parametrize('order',list(permutations(range(3))))
# 验证：列顺序变化不依赖固定业务列号。
def test_columns_can_move_without_guide_specific_positions(tmp_path,order):
    header=['Object','Duration','Region'];row=['ItemQ','17','East']
    data=','.join(header[i] for i in order)+'\n'+','.join(row[i] for i in order)
    doc=Store(tmp_path).ingest(data.encode(),'arbitrary.csv')
    assert set(doc['blocks'][0]['text'].split(' | '))=={'Object: ItemQ','Duration: 17','Region: East'}


# 构造评测记录，用于检查指标统计口径。
def record(status,quote_match=False,grade=None):
    return dict(result={'status':status},status_match=True,exact_quote_match=quote_match,human_correct=grade)


# 验证：未运行题和非答案不混入对应指标分母。
def test_metrics_do_not_count_unrun_or_nonanswer_quotes():
    report=metrics([record('not_run'),record('answer',True),record('review',True)])
    assert report['not_run']==1 and report['attempted']==2
    assert report['direct_answer_rate']==.5 and report['exact_quote_accuracy']==1
    assert report['semantic_error_rate'] is None
    assert metrics([record('not_run')])['direct_answer_rate'] is None
    assert metrics([record('review')])['semantic_error_rate'] is None
    assert metrics([record('answer',True,False)])['semantic_error_rate']==1


# 验证：标注字段被校验，相同文件副本不偏置选择。
def test_gold_validation_and_duplicate_imports(tmp_path):
    store=Store(tmp_path);doc=store.ingest(b'Warranty is valid for 24 months.','one.txt')
    duplicate=store.ingest(b'Warranty is valid for 24 months.','two.txt')
    case=dict(id='1',question='Warranty?',document_sha256=doc['sha256'],expected_status='answer',
              expected_quotes=['Warranty is valid for 24 months.'],reviewed=True)
    # 模拟策略执行，隔离外部模型。
    def runner(strategy,docs,*args,**kwargs):
        assert len(docs)==1
        return {'status':'review','claims':[]}
    report=evaluate([case,{'reviewed':False}], [doc,duplicate],ModelConfig(),store,'guarded',False,runner)
    assert report['cases']==1 and report['skipped_unreviewed']==1
    with pytest.raises(ValueError):load_cases([dict(case,expected_status='unknown')])
    with pytest.raises(ValueError):load_cases([dict(case,expected_quotes=[])])
    with pytest.raises(ValueError):load_cases([case,case])


# 验证：损坏文件导入失败后清理临时目录。
def test_failed_import_and_corrupt_file_cleanup(tmp_path):
    store=Store(tmp_path)
    with pytest.raises(Exception):store.ingest(b'not a zip file','bad.docx')
    assert list(tmp_path.iterdir())==[]


# 验证：旧解析版本的资料先回退，不直接回答。
def test_old_index_requires_reindex_before_answer(tmp_path):
    doc=Store(tmp_path).ingest(b'Warranty lasts 24 months from purchase.','old.txt')
    doc['parser_version']='generic-v1'
    b=doc['blocks'][0]
    draft={'status':'answer','claims':[{'text':b['text'],'citations':[{'id':b['id'],'quote':b['text']}]}]}
    result=answer([doc],'warranty',ModelConfig(),client=ScriptedModel({},draft))
    assert result['status']=='review'
    assert 'stale_parser_index' in result['evidence'][0]['risks']
    assert doc['blocks'][0]['risks']==[]


# 验证：教程中的导入、矩阵、评测和人工评分命令可执行。
def test_cli_tutorial_workflow(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    env={**os.environ,'DOCUMENT_QA_DATA':str(tmp_path/'data'),'PYTHONIOENCODING':'utf-8'}
    # 在临时数据目录运行 CLI 子进程，检查命令行结果。
    def cli(*args):
        result=subprocess.run([sys.executable,str(root/'tools.py'),*map(str,args)],cwd=root,
                              env=env,capture_output=True,text=True,encoding='utf-8')
        assert result.returncode==0, result.stderr
        return result.stdout
    cli('ingest','examples/warranty.txt')
    cli('reindex')
    matrix=tmp_path/'matrix.json';cli('matrix','--output',matrix)
    assert len(json.loads(matrix.read_text(encoding='utf-8')))==9
    report=tmp_path/'report.json'
    cli('evaluate','examples/review-example.json','--output',report)
    result=json.loads(report.read_text(encoding='utf-8'))
    assert result['cases']==2 and result['attempted']==2 and result['semantic_error_rate'] is None
    baseline=tmp_path/'baseline.json'
    cli('evaluate','examples/review-example.json','--strategy','raw','--output',baseline)
    result=json.loads(baseline.read_text(encoding='utf-8'))
    assert result['not_run']==2 and result['status_accuracy'] is None
    cli('score',report,'--output',tmp_path/'scored.json')


# 验证：端口占用后能返回下一个已绑定端口。
def test_port_occupied_uses_another_bound_socket():
    import socket
    from serve import reserve_socket
    with socket.socket() as existing:
        existing.bind(('127.0.0.1',0));existing.listen()
        port=existing.getsockname()[1]
        with reserve_socket(port) as selected:
            assert selected.getsockname()[0]=='127.0.0.1'
            assert selected.getsockname()[1]>port
