"""Replay the release guard on saved page observations without a model call."""
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.qualifiers import qualifier_issue
from app.vision import targets_for


def replay(record):
    if record['status'] != 'answer' or record['visual_verification']['status'] != 'passed':
        return None
    draft = {'claims': record['claims']}
    targets, expected = targets_for(draft, record['evidence'])
    readings = {r['citation_id']: r for r in record['visual_verification']['observations']}
    return qualifier_issue(draft, record['evidence'], targets, expected, readings, record.get('resolved_question', record['question']))


if __name__ == '__main__':
    runs = ROOT / 'benchmarks/context-run'
    labels = list(csv.DictReader((runs / 'replay-input-labels.csv').open(encoding='utf-8-sig')))
    records = {f.stem: f for folder in ('assessment-core', 'assessment-additional', 'assessment-remaining')
               for f in (runs / folder).glob('*.json')}
    fields = ['id', 'before_grade', 'before_status', 'after_status', 'reason', 'detail']
    with (runs / 'precision-replay.csv').open('w', newline='', encoding='utf-8-sig') as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in labels:
            record = json.loads(records[row['id']].read_text(encoding='utf8'))[0]
            issue = replay(record)
            writer.writerow(dict(id=row['id'], before_grade=row['after_grade'], before_status=record['status'],
                                 after_status='review' if issue else record['status'],
                                 reason=issue['reason'] if issue else '', detail=json.dumps(issue) if issue else ''))
            if issue:
                print(row['id'], row['after_grade'], issue)

