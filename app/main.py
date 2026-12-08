# HTTP 服务入口：接收上传和问答请求，调用存储与核验模块，并提供静态前端及原页预览。
import os
from pathlib import Path
import pymupdf
from fastapi import FastAPI, HTTPException, UploadFile, File, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .llm import ModelConfig, Client, ModelError
from .parsing import SUPPORTED
from .qa import answer
from .store import Store
from .vision import PdfImages, test_image_reading

ROOT = Path(__file__).resolve().parent.parent
store = Store(os.environ.get('DOCUMENT_QA_DATA', str(ROOT / 'data')))
app = FastAPI(title='可靠文档助手', version='1.3.0')


@app.middleware('http')
# 校验浏览器 Origin，拒绝跨源网页调用，并设置响应头。
async def local_requests(request: Request, call_next):
    # Prevent cross-origin webpages from using this local API with browser cookies.
    origin = request.headers.get('origin')
    if origin and origin != str(request.base_url).rstrip('/'):
        return Response('Cross-origin requests are disabled', status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


# 根据文档 ID 读取索引；不存在时转换成网页可理解的 HTTP 404。
def document(doc_id):
    try:
        return store.get(doc_id)
    except KeyError:
        raise HTTPException(404, '文档不存在。') from None


@app.get('/api/documents')
# 只返回资料概况，避免文档列表接口携带全部片段。
def list_documents():
    return [{k: v for k, v in d.items() if k != 'blocks'} for d in store.documents()]


@app.post('/api/documents')
# 校验格式和大小后保存并解析；解析错误转换成可展示的 HTTP 错误。
def upload(file: UploadFile = File(...)):
    if Path(file.filename or '').suffix.lower() not in SUPPORTED:
        raise HTTPException(400, '支持 PDF、TXT、MD、CSV、DOCX、XLSX。')
    data = file.file.read(30 * 1024 * 1024 + 1)
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(413, '单个文件不能超过 30 MB。')
    try:
        result = store.ingest(data, file.filename)
        return {k: v for k, v in result.items() if k != 'blocks'}
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise HTTPException(400, str(exc)) from None
        raise HTTPException(400, '文件无法解析，请检查格式、完整性及加密状态。') from None


@app.get('/api/documents/{doc_id}')
# 返回单份资料的完整解析结果，用于文档检查弹窗。
def inspect_document(doc_id: str):
    return document(doc_id)


@app.delete('/api/documents/{doc_id}')
# 确认资料存在后删除本地原件及索引，返回完成标志。
def delete_document(doc_id: str):
    document(doc_id)
    store.delete(doc_id)
    return {'ok': True}


@app.get('/api/documents/{doc_id}/source')
# 将保留的原件作为下载响应，文件路径由存储层确定。
def source(doc_id: str):
    doc = document(doc_id)
    return FileResponse(store.source(doc_id), filename=doc['name'])


@app.get('/api/documents/{doc_id}/pages/{page}')
# 将指定 PDF 物理页渲染为 PNG，保留全页表头与脚注。
def preview(doc_id: str, page: int):
    doc = document(doc_id)
    if not 1 <= page <= doc['pages']:
        raise HTTPException(404, '页面不存在。')
    with store.lock, pymupdf.open(store.source(doc_id)) as pdf:
        # Full page intentionally includes all table headers, notes and exceptions.
        pix = pdf[page-1].get_pixmap(dpi=120, alpha=False)
        return Response(pix.tobytes('png'), media_type='image/png')


@app.get('/api/documents/{doc_id}/blocks/{block_id}/image')
# 按片段边界扩展少量留白并裁图；仅用于查看，不能代替整页条件核对。
def crop(doc_id: str, block_id: str):
    doc = document(doc_id)
    block = next((b for b in doc['blocks'] if b['id'] == block_id), None)
    if block is None or not block['page'] or not block['bbox']:
        raise HTTPException(404, '片段没有可用原图。')
    with store.lock, pymupdf.open(store.source(doc_id)) as pdf:
        page = pdf[block['page']-1]
        rect = pymupdf.Rect(block['bbox']) + (-8, -8, 8, 8)
        rect &= page.rect
        pix = page.get_pixmap(dpi=160, clip=rect, alpha=False)
        return Response(pix.tobytes('png'), media_type='image/png')


# 规定问答请求的字段、默认值和长度限制。
class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] = Field(default_factory=list, max_length=30)
    config: ModelConfig = Field(default_factory=ModelConfig)
    offline: bool = True
    history: list[dict[str, str]] = Field(default_factory=list, max_length=6)
    scope: str = Field(default='', max_length=2000)


@app.post('/api/ask')
# 读取用户选择的文档，并把问答参数和真实原件渲染器交给总流程。
def ask(body: Ask):
    if not body.question.strip():
        raise HTTPException(400, '问题不能为空。')
    if any(len(str(x)) > 6000 for x in body.history):
        raise HTTPException(400, '历史消息过长。')
    try:
        docs = [store.for_question(i) for i in body.document_ids]
    except KeyError:
        raise HTTPException(404, 'Document not found.') from None
    except (ValueError, RuntimeError, OSError):
        raise HTTPException(422, 'Could not rebuild the document index from the original file.') from None
    return answer(docs, body.question, body.config, body.offline, body.history, scope=body.scope,
                  image_provider=PdfImages(store,docs))


@app.post('/api/model/test')
# 验证：undefined。
def test_model(config: ModelConfig):
    try:
        result = Client(config).call('Return only JSON {"ok":true}.', {'test': True})
        if result.get('ok') is not True:
            raise ModelError('服务连接成功，但未返回预期 JSON。')
        return {'ok': True}
    except ModelError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post('/api/model/test-vision')
# 验证：undefined。
def test_vision(config: ModelConfig):
    try:
        return test_image_reading(Client(config))
    except ModelError as exc:
        raise HTTPException(400, str(exc)) from None


app.mount('/', StaticFiles(directory=ROOT / 'web', html=True), name='web')
