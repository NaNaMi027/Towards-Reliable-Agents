# 文档导入流程：按格式提取内容 → 保留来源位置 → 分块并标记风险；导入阶段不调用大模型。
"""Format adapters preserve source locations; risk labels are not probabilities."""
import csv
import hashlib
import io
import re
from pathlib import Path

import pymupdf
import pdfplumber
from docx import Document
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from .policy import CHUNK_SIZE, CHUNK_OVERLAP, CONTEXT_CHARS, PARSER_VERSION, PDF_AGREEMENT_MIN, PDF_SPARSE_CHARS

SUPPORTED = {'.pdf', '.txt', '.md', '.csv', '.docx', '.xlsx'}


# 统一空白字符，供原文匹配使用；保留原来的词和数字。
def normalize(text):
    return re.sub(r'\s+', ' ', str(text)).strip()


# 识别带 BOM 的 UTF-16 或常用中文编码；无法可靠解码时拒绝导入。
def decode(data):
    # UTF-16 without a BOM can accept arbitrary even-length GBK bytes as gibberish.
    encodings = ('utf-16',) if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            if '\x00' in text:
                raise ValueError('文本包含空字节；UTF-16 文件须带 BOM，或转换为 UTF-8。')
            return text
        except UnicodeError:
            pass
    raise ValueError('无法识别文本编码，请转换为 UTF-8。')


def horizontal_table_rows(table):
    """Repeat a short cell value only where the PDF rectangle spans another column."""
    rows = table.extract()
    geometry = [r.cells for r in table.rows]
    # PyMuPDF assigns columns by the left edges on the common table grid.
    edges = sorted({box[0] for row in geometry for box in row if box is not None})
    if len(edges) != table.col_count:
        return rows
    for row, boxes in zip(rows, geometry):
        for col, box in enumerate(boxes):
            value = row[col]
            if box is None or not value or len(value) > 140 or abs(box[0] - edges[col]) > 0.25:
                continue
            for other in range(col + 1, len(row)):
                right = edges[other + 1] if other + 1 < len(edges) else table.bbox[2]
                if boxes[other] is not None or right > box[2] + 0.25:
                    break
                if row[other] is None:
                    row[other] = value
    return rows


# 输入原件路径、名称和 ID，返回带来源及风险的片段列表与文档元数据。
def parse(path: Path, name: str, doc_id: str):
    blocks, warnings = [], []

    # 内部统一入库函数：按来源单元切块，长单元加风险，保存页码和坐标。
    def add(text, location, kind='text', risks=None, page=None, bbox=None):
        text = str(text).strip()
        if not text:
            return
        # Chunk within source units, with overlap; never concatenate unrelated pages.
        risks = list(risks or [])
        # Keep a complete PDF table together when it fits the context budget.
        # This preserves headers/rows; it does not verify their interpretation.
        limit = CONTEXT_CHARS if kind == 'table' and page is not None else CHUNK_SIZE
        if len(text) > limit:
            risks.append('split_source_unit')
        if '\ufffd' in text:
            risks.append('broken_encoding')
        for start in range(0, len(text), limit):
            part = text[max(0, start - CHUNK_OVERLAP):start + limit]
            blocks.append(dict(id=f'{doc_id}-{len(blocks)+1}', doc_id=doc_id,
                               name=name, text=part, location=location, kind=kind,
                               risks=sorted(set(risks or [])), page=page, bbox=bbox))

    # 按扩展名分派适配器；以下各分支都调用 add，生成统一片段格式。
    suffix = Path(name).suffix.lower()
    pages = 0
    if suffix == '.pdf':
        with pymupdf.open(path) as pdf, pdfplumber.open(path) as other:
            if pdf.needs_pass:
                raise ValueError('PDF 已加密，请先解锁。')
            if len(pdf) > 300:
                raise ValueError('单个 PDF 最多 300 页，请拆分后导入。')
            pages = len(pdf)
            for index, page in enumerate(pdf):
                number = index + 1
                text = page.get_text(sort=True)
                peer = other.pages[index].extract_text() or ''
                # 仅比较页面词集合，不校验单元格归属；高一致性不能证明表格正确。
                words_a, words_b = set(normalize(text).split()), set(normalize(peer).split())
                agreement = len(words_a & words_b) / max(1, len(words_a | words_b))
                risks = []
                if agreement < PDF_AGREEMENT_MIN:
                    risks.append('extractor_disagreement')
                if '\ufffd' in text:
                    risks.append('broken_encoding')
                if len(normalize(text)) < PDF_SPARSE_CHARS:
                    risks.append('scan_or_sparse_page')
                    warnings.append(f'第 {number} 页文本不足，需查看原图或外部 OCR 后重新导入。')
                try:
                    tables = page.find_tables().tables
                except Exception:
                    tables = []
                    risks.append('table_detection_failed')
                # PDF 表格先标为待核验：提取器文字一致不能证明行列对应。
                # 在线问答可以额外核对原页，导入阶段不会永久清除这些风险。
                for ti, table in enumerate(tables):
                    rows = horizontal_table_rows(table)
                    # 表格提取结果先保留风险；合并与空值不可自动解释成某个客户的值。
                    table_risks = risks + ['pdf_table_alignment_unverified']
                    if any(cell is None for row in table.rows for cell in row.cells):
                        table_risks.append('merged_or_empty_cells')
                    body = '\n'.join(' | '.join(str(c or '[空白/合并]') for c in row) for row in rows)
                    add(body, f'PDF 第 {number} 页 / 表 {ti+1}', 'table', table_risks,
                        number, list(table.bbox))
                # Undetected layouts with multiple aligned columns are also conservative.
                raw_blocks = [b for b in page.get_text('blocks') if len(b) > 6 and b[6] == 0]
                # 通过表格存在或数字密集发现可疑版面，是启发式标记，可能漏报或误报。
                if tables or any(len(re.findall(r'\d+(?:\.\d+)?', b[4])) >= 6 for b in raw_blocks):
                    risks.append('complex_layout')
                if len(page.get_images()) > 0:
                    risks.append('visual_content_present')
                if not text.strip():
                    add('[此页没有可检索文本，需查看原图]', f'PDF 第 {number} 页', 'image', risks, number,
                        list(page.rect))
                for block in raw_blocks:
                    add(block[4], f'PDF 第 {number} 页', 'text', risks, number, list(block[:4]))
    elif suffix in {'.txt', '.md'}:
        text = decode(path.read_bytes())
        for i, paragraph in enumerate(re.split(r'\n\s*\n', text)):
            risk = ['text_table_layout_unverified'] if ('|' in paragraph or '\t' in paragraph) else []
            add(paragraph, f'段落 {i+1}', risks=risk)
    # CSV 首行作为表头，逐行绑定字段名和值；缺列、空表头等情况标风险。
    elif suffix == '.csv':
        text = decode(path.read_bytes())
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t|')
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
        if rows:
            header = [h.strip() for h in rows[0]]
            for i, row in enumerate(rows[1:], 2):
                if not row or all(not v.strip() for v in row):
                    continue
                risks = ['ragged_row'] if len(row) != len(header) else []
                if any(not v.strip() for v in row):
                    risks.append('missing_cell')
                if len(set(header)) != len(header) or any(not h for h in header):
                    risks.append('ambiguous_header')
                add(' | '.join(f'{header[j] if j < len(header) else "额外列"}: {v}' for j, v in enumerate(row)),
                    f'CSV 行 {i}', 'table', risks)
    # 按 Word 正文顺序读取段落与表格，避免先段落后表格造成位置关系变化。
    elif suffix == '.docx':
        document = Document(path)
        paragraph_no, table_no = 0, 0
        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                paragraph_no += 1
                add(item.text, f'Word 段落 {paragraph_no}')
            else:
                table_no += 1
                for j, row in enumerate(item.rows):
                    add(' | '.join(c.text for c in row.cells), f'Word 表 {table_no} / 行 {j+1}',
                        'table', ['word_table_alignment_unverified'])
        if document.inline_shapes:
            warnings.append('Word 含图片；未读取图片内容。')
    # Excel 保留公式表达式而不执行公式，多层表头和合并格仍需人工核对。
    elif suffix == '.xlsx':
        book = load_workbook(path, data_only=False)
        try:
            for sheet in book:
                if sheet.max_row * sheet.max_column > 200000:
                    raise ValueError('工作表超过 200000 个单元格，请拆分。')
                rows = sheet.iter_rows(values_only=True)
                header = [str(v).strip() if v is not None else '' for v in next(rows, [])]
                for i, row in enumerate(rows, 2):
                    if all(v is None for v in row):
                        continue
                    risks = []
                    if any(v is None for v in row):
                        risks.append('missing_cell')
                    if sheet.merged_cells.ranges:
                        risks.append('merged_cells')
                    if any(isinstance(v, str) and v.startswith('=') for v in (*header, *row)):
                        risks.append('formula_not_evaluated')
                    if len(set(header)) != len(header) or any(not h for h in header):
                        risks.append('ambiguous_header')
                    add(' | '.join(f'{header[j]}: {v}' for j, v in enumerate(row) if v is not None),
                        f'工作表 {sheet.title} / 行 {i}', 'table', risks)
        finally:
            book.close()
    else:
        raise ValueError('不支持此文件格式。')
    if not blocks:
        raise ValueError('没有提取到内容。')
    return dict(id=doc_id, name=name, pages=pages, blocks=blocks, warnings=warnings,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                parser_version=PARSER_VERSION, count=len(blocks),
                risky=sum(bool(b['risks']) for b in blocks))
