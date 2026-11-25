# 命令行入口：导入、查看、重建索引、生成待标注矩阵、运行评测与汇总人工评分。
"""CLI: ingest, inspect, generate a review matrix, and evaluate human-labelled cases."""
import argparse
import json
import os
from pathlib import Path
from app.store import Store
from app.llm import ModelConfig
from app.experiments import STRATEGIES
from app.evaluation import evaluate, metrics

ROOT = Path(__file__).resolve().parent


# 解析命令行参数，并按用户选择分派执行任务。
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['ingest', 'inspect', 'matrix', 'evaluate', 'reindex', 'score'])
    parser.add_argument('path', nargs='?')
    parser.add_argument('--output', default='artifacts/report.json')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--vision', action='store_true', help='Read and compare original PDF images before delivery')
    parser.add_argument('--strategy', choices=STRATEGIES, default='guarded')
    args = parser.parse_args()
    store = Store(os.environ.get('DOCUMENT_QA_DATA', str(ROOT / 'data')))
    if args.command in {'ingest', 'evaluate', 'score'} and not args.path:
        parser.error('此命令需要提供输入文件路径。')
    if args.command == 'ingest':
        p = Path(args.path)
        doc = store.ingest(p.read_bytes(), p.name)
        print(json.dumps({k:v for k,v in doc.items() if k != 'blocks'}, ensure_ascii=False, indent=2))
        return
    docs = store.documents()
    if args.command == 'reindex':
        for doc in docs:
            result = store.reindex(doc['id'])
            print(f'{result["name"]}: {result["count"]} blocks, {result["risky"]} risky, {result["parser_version"]}')
        return
    if args.command == 'inspect':
        print(json.dumps(docs, ensure_ascii=False, indent=2))
        return
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    # 矩阵只生成待标注条目，不自动把解析文字当标准答案。
    if args.command == 'matrix':
        rows = []
        for doc in docs:
            for b in doc['blocks']:
                for category in ('direct', 'condition', 'unanswerable'):
                    rows.append(dict(id=f'{b["id"]}-{category}', document_sha256=doc['sha256'],
                                     source_location=b['location'], source_excerpt=b['text'],
                                     category=category, question='', expected_status='',
                                     expected_quotes=[], reviewed=False))
        output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'{len(rows)} 个待人工标注用例 -> {output}')
        return
    cases = json.loads(Path(args.path).read_text(encoding='utf-8'))
    # 读取人工填入的 human_correct 后重算指标，不调用模型代替人工判分。
    if args.command == 'score':
        if not isinstance(cases, dict) or not isinstance(cases.get('records'), list):
            parser.error('score 需要 evaluate 输出的报告 JSON。')
        cases.update(metrics(cases['records']))
        output.write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'人工复核指标 -> {output}')
        return
    # 凭据从环境变量读取，不写入评测报告。
    config = ModelConfig(base_url=os.getenv('LLM_BASE_URL','https://api.deepseek.com'),
                         model=os.getenv('LLM_MODEL','deepseek-flash'),
                         api_key=os.getenv('LLM_API_KEY',os.getenv('DEEPSEEK_API_KEY','')),
                         vision_enabled=args.vision,vision_model=os.getenv('LLM_VISION_MODEL',''))
    try:
        report = evaluate(cases, docs, config, store, args.strategy, args.live)
    except ValueError as exc:
        parser.error(str(exc))
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{report["cases"]} 个已标注用例，{report["skipped_unreviewed"]} 个未标注跳过 -> {output}')


if __name__ == '__main__':
    main()
