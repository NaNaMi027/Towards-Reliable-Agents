# 研究对照模块：比较完整策略、原始文本基线及移除部分检查的消融策略，不通过网页开放不安全策略。
"""Research-only comparators. No HTTP endpoint exposes these unsafe policies."""
import copy
import pymupdf
from .llm import Client, ModelError
from .qa import ANSWER, answer
from .retrieval import retrieve
from .vision import PdfImages

STRATEGIES = ('guarded', 'raw', 'structured', 'no-source-gate', 'no-semantic-gate')


# 选择完整流程或研究对照策略；离线情况下不伪造真实模型实验结果。
def run(strategy, documents, question, config, store, offline=False):
    if strategy not in STRATEGIES:
        raise ValueError('Unknown strategy')
    if strategy == 'guarded':
        return answer(documents, question, config, offline=offline, image_provider=PdfImages(store, documents))
    if offline:
        return dict(status='not_run', mode='offline', message='对照实验需要真实模型。',
                    claims=[], evidence=[], trace=[])
    # 研究消融：复制资料后移除来源风险，原索引不变；禁止作为客服默认交付。
    if strategy == 'no-source-gate':
        copied = copy.deepcopy(documents)
        for doc in copied:
            for block in doc['blocks']:
                block['risks'] = []
        return answer(copied, question, config, image_provider=PdfImages(store,documents))
    if strategy == 'no-semantic-gate':
        return answer(documents, question, config, research_skip_semantic=True,image_provider=PdfImages(store,documents))
    blocks = [b for d in documents for b in d['blocks']]
    # 原始文本基线不执行完整来源和语义闸门，目的是测量检查机制的作用。
    if strategy == 'raw':
        blocks = []
        for doc in documents:
            path = store.source(doc['id'])
            if path.suffix == '.pdf':
                with pymupdf.open(path) as pdf:
                    for i, page in enumerate(pdf):
                        blocks.append({'id':f'{doc["id"]}-page-{i+1}', 'text':page.get_text(),
                                       'location':f'PDF page {i+1}'})
            else:
                blocks.extend({'id':b['id'],'text':b['text'],'location':b['location']} for b in doc['blocks'])
    candidates = blocks if sum(len(b['text']) for b in blocks) <= 26000 else retrieve(blocks, question)
    try:
        draft = Client(config).call(ANSWER, {'question':question, 'evidence':candidates})
        claims = draft.get('claims') if isinstance(draft.get('claims'),list) else []
        status = draft.get('status')
        if not isinstance(status, str) or status not in {'answer','review','clarify','not_found','out_of_scope'}:
            status = 'invalid'
        return dict(status=status, claims=claims,
                    message='\n'.join(c['text'] for c in claims if isinstance(c,dict) and isinstance(c.get('text'),str)),
                    evidence=candidates, trace=[], mode='live', research_only=True,
                    warning='研究基线：未经来源和语义闸门检查，禁止直接作为客服答复。')
    except ModelError as exc:
        return dict(status='error', claims=[], message=str(exc), evidence=[], trace=[], mode='live')
