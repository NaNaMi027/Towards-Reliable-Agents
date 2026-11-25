# 评测流程：校验人工标注 → 按文件指纹匹配资料 → 运行策略 → 计算分支、引句与人工判分指标。
"""Separate software branch checks, quotation matching and human semantic grading."""
from collections import Counter
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from typing import Literal
from .experiments import run
from .policy import POLICY_VERSION


# 规定一道人工作答标注题的必填字段。
class Case(BaseModel):
    model_config = ConfigDict(extra='allow')
    id: str = Field(min_length=1)
    document_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    question: str = Field(min_length=1, max_length=4000)
    expected_status: Literal['answer', 'review', 'clarify', 'not_found', 'out_of_scope']
    expected_quotes: list[str] = Field(default_factory=list)
    reviewed: Literal[True]


# 只接收已人工审核且字段完整的题目，跳过未审核条目并拒绝重复 ID。
def load_cases(items):
    if not isinstance(items, list):
        raise ValueError('用例文件必须是 JSON 数组。')
    cases, skipped, ids = [], 0, set()
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f'用例 {i+1} 必须是 JSON 对象。')
        if item.get('reviewed') is not True:
            skipped += 1
            continue
        try:
            case = Case.model_validate(item)
        except ValidationError:
            raise ValueError(f'用例 {i+1} 已标为 reviewed，但字段不完整或格式错误。') from None
        if not case.question.strip() or case.id in ids:
            raise ValueError(f'用例 {i+1} 问题为空或 ID 重复。')
        if case.expected_status == 'answer' and not case.expected_quotes:
            raise ValueError(f'用例 {i+1} 预期直接回答，必须填写已核对引句。')
        ids.add(case.id)
        cases.append(case)
    return cases, skipped


# 分别计算已执行题目、直接回答和人工判分；未完成人工判分时不报告语义误答率。
def metrics(records):
    attempted = [r for r in records if r['result']['status'] != 'not_run']
    direct = [r for r in attempted if r['result']['status'] == 'answer']
    # 只有人工填写了严格布尔判分的直接回答才算已审；模型自评不能替代人工标签。
    graded = [r for r in direct if type(r.get('human_correct')) is bool]
    wrong = sum(r['human_correct'] is False for r in graded)
    complete = bool(direct) and len(graded) == len(direct)
    # 各指标使用各自分母；未运行题不计成功率，无完整人工判分时返回 None。
    return dict(cases=len(records), attempted=len(attempted),
                not_run=len(records)-len(attempted), direct_answers=len(direct),
                status_counts=dict(Counter(r['result']['status'] for r in records)),
                direct_answer_rate=len(direct)/len(attempted) if attempted else None,
                status_accuracy=sum(r['status_match'] for r in attempted)/len(attempted) if attempted else None,
                exact_quote_accuracy=sum(r['exact_quote_match'] for r in direct)/len(direct) if direct else None,
                human_graded_answers=len(graded),
                semantic_error_rate=wrong/len(direct) if complete else None,
                overall_error_delivery_rate=wrong/len(attempted) if complete else None)


# 按 SHA-256 找到题目对应资料，运行指定策略并保存逐题结果与汇总。
def evaluate(items, documents, config, store, strategy, live, runner=run):
    cases, skipped = load_cases(items)
    records = []
    for case in cases:
        # Duplicated imports have the same hash; one copy is sufficient and unbiased.
        selected = next((d for d in documents if d['sha256'] == case.document_sha256), None)
        if selected is None:
            raise ValueError(f'用例 {case.id} 的文档版本不存在，请核对 SHA-256。')
        result = runner(strategy, [selected], case.question, config, store, offline=not live)
        actual = []
        for claim in result.get('claims', []):
            if isinstance(claim, dict) and isinstance(claim.get('citations'), list):
                actual.extend(r['quote'] for r in claim['citations']
                              if isinstance(r, dict) and isinstance(r.get('quote'), str))
        records.append(dict(id=case.id, question=case.question, document_sha256=case.document_sha256,
                            expected_status=case.expected_status,
                            status_match=result['status']==case.expected_status,
                            exact_quote_match=bool(case.expected_quotes) and sorted(case.expected_quotes)==sorted(actual),
                            human_correct=None, result=result))
    return dict(mode='live' if live else 'offline', strategy=strategy, policy=POLICY_VERSION,
                vision_enabled=config.vision_enabled,
                vision_model=(config.vision_model or config.model) if config.vision_enabled else None,
                model=config.model if live else None, skipped_unreviewed=skipped,
                **metrics(records), records=records,
                note='引句匹配不是语义正确率；仅当全部直接回答完成人工判分后，才报告语义误答率。')
