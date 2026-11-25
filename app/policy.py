# 集中定义解析版本、交付策略及资源预算；这些阈值是工程规则，不代表统计正确率。
"""Engineering thresholds, not calibrated confidence probabilities."""
# 解析版本变化后应重建索引；交付版本用于区分问答策略，无需因此重新解析。
PARSER_VERSION = 'generic-v3-table-context'
POLICY_VERSION = 'generic-v6-source-headings-and-regions'
ADVISORY_RISKS = frozenset({'visual_content_present'})
# 每块主要正文上限及向前重叠字符数；被拆开的来源单元会标为风险。
CHUNK_SIZE = 1800
CHUNK_OVERLAP = 160
# 使用字符预算而非精确 token 预算；短资料全文提供，长资料限制片段总量。
CONTEXT_CHARS = 26000
MAX_CONTEXT_BLOCKS = 36
RETRIEVAL_K = 12
# 两提取器页面词集合的交并比门槛，不代表逐单元格85%准确。
PDF_AGREEMENT_MIN = .85
PDF_SPARSE_CHARS = 40
# 控制图片外发数量和资源消耗；超限会回退，不静默漏掉引用页。
VISION_MAX_PAGES = 3
VISION_MAX_BYTES = 8 * 1024 * 1024
# 仅这些版面风险可以尝试额外视觉核验，未知风险继续阻止直接回答。
VISION_RESOLVABLE_RISKS = frozenset({
    'pdf_table_alignment_unverified', 'merged_or_empty_cells', 'complex_layout',
    'extractor_disagreement', 'visual_content_present',
})
