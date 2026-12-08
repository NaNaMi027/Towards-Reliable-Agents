# 候选证据选择：短资料提供全文，长资料使用 BM25 关键词检索并补充邻近片段；检索分数不代表可信度。
import re
from rank_bm25 import BM25Okapi
from .footnotes import marked_symbols, note_bodies
from .policy import CONTEXT_CHARS, MAX_CONTEXT_BLOCKS, RETRIEVAL_K


NOTE_START = re.compile(r"^\s*(?:\[\d{1,2}\]|\(\d{1,2}\)|\d{1,2}[.)]?|[*†‡])\s+[^\W\d_]", re.UNICODE)


# 提取英文数字词和中文相邻双字，作为查询与文档共用的分词规则。
def tokens(text):
    text = text.lower()
    latin = re.findall(r'[a-z0-9]+', text)
    chinese = re.findall(r'[\u4e00-\u9fff]+', text)
    return latin + [s[i:i+2] for s in chinese for i in range(max(1, len(s)-1))]


# 按 BM25 和词项重合度排序，返回最多 limit 个命中片段。
def retrieve(blocks, query, limit=12):
    if not blocks:
        return []
    corpus = [tokens(b['text']) or ['_empty_'] for b in blocks]
    index = BM25Okapi(corpus, epsilon=.25)
    terms = tokens(query)
    scores = index.get_scores(terms)
    # Lexical overlap keeps tiny corpora usable where BM25 IDF can be zero/negative.
    ranked = []
    for b, ts, score in zip(blocks, corpus, scores):
        overlap = len(set(terms) & set(ts)) / max(1, len(set(terms)))
        if overlap:
            ranked.append({**b, 'score': round(max(0, float(score)) + overlap, 4)})
    return sorted(ranked, key=lambda b: b['score'], reverse=True)[:limit]


# 根据全文字符预算决定提供全文，或选择命中及同文档邻居，返回命中、上下文和选择方式。
def select_context(blocks, query):
    hits = retrieve(blocks, query, RETRIEVAL_K)
    full = sum(len(b['text']) for b in blocks) <= CONTEXT_CHARS
    if full:
        return hits, list(blocks), '完整上下文'
    # Keep hits immutable: evidence fallback should not silently acquire neighbours.
    # When a hit lies inside a detected PDF table, include its complete table
    # before nearby standalone text boxes; list adjacency is not page geometry.
    ordered, seen = [], set()
    tables = [b for b in blocks if b.get('kind') == 'table' and b.get('bbox') and b.get('page')]
    for hit in hits:
        box = hit.get('bbox')
        related = []
        if box:
            x, y = (box[0]+box[2])/2, (box[1]+box[3])/2
            related = [b for b in tables if b['doc_id'] == hit['doc_id'] and b['page'] == hit.get('page')
                       and b['bbox'][0] <= x <= b['bbox'][2] and b['bbox'][1] <= y <= b['bbox'][3]]
        for block in [*related, hit]:
            if block['id'] not in seen:
                ordered.append(block)
                seen.add(block['id'])
    # Footnote wording need not contain any query keywords. A numbered note
    # on a leading PDF page can qualify a row several blocks earlier.
    pages = list(dict.fromkeys((h['doc_id'], h['page']) for h in hits if h.get('page')))[:3]
    for doc_id, page in pages:
        query_words = set(tokens(query))
        markers = set()
        for hit in ordered:
            if hit['doc_id'] == doc_id and hit.get('page') == page:
                markers.update(marked_symbols(hit['text'], query_words))
        if markers:
            for block in blocks:
                if (block['doc_id'] == doc_id and block.get('page') == page and block.get('kind') == 'text'
                        and block['id'] not in seen and any(symbol in markers for symbol, _ in note_bodies(block['text']))):
                    ordered.append(block)
                    seen.add(block['id'])
        added = 0
        for block in blocks:
            if (block.get('page') == page and block['doc_id'] == doc_id and block['id'] not in seen
                    and block.get('kind') == 'text' and NOTE_START.match(block['text'])):
                ordered.append(block)
                seen.add(block['id'])
                added += 1
                if added >= 4:
                    break
    positions = {b['id']: i for i, b in enumerate(blocks)}
    for hit in hits:
        i = positions[hit['id']]
        for neighbour in blocks[max(0, i-1):i+2]:
            if neighbour['doc_id'] == hit['doc_id'] and neighbour['id'] not in seen:
                ordered.append(neighbour)
                seen.add(neighbour['id'])
    selected, used = [], 0
    for block in ordered:
        if len(selected) >= MAX_CONTEXT_BLOCKS:
            break
        if used + len(block['text']) <= CONTEXT_CHARS:
            selected.append(block)
            used += len(block['text'])
    return hits, selected, 'BM25 检索'
