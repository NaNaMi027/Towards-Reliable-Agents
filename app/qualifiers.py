"""Cross-check billing units and named table columns before delivering an answer."""
import re
import unicodedata

from .footnotes import marked_symbols, note_bodies

MONEY = re.compile(r'(?:(?:[A-Z]{1,3})?[$£€¥]\s*[\d,]+(?:\.\d+)?|\b(?:USD|HKD|CNY|EUR|GBP|RMB)\s*[\d,]+(?:\.\d+)?|\b\d+(?:\.\d+)?\s*(?:dollars?|euros?|pounds?)\b)', re.I)
EVENT = re.compile(r'\b(?:per|(?:on |for )?(?:each|every))\s+(?:occurrence|instance|occasion|event)\b', re.I)
ACCOUNT = re.compile(r'\b(?:per|(?:for |to )?(?:each|every))\s+(?:[\w-]+\s+){0,2}account\b', re.I)


def words(text):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC', text).casefold()))


def missing_basis(claim, conditions):
    if not MONEY.search(claim):
        return None
    if ACCOUNT.search(conditions) and not ACCOUNT.search(claim):
        return 'account'
    if EVENT.search(conditions) and not EVENT.search(claim):
        if re.search(r'\b(?:each|every) time\b', claim, re.I):
            return None
        # Accept "per visit" for a condition about visits, not an unrelated unit.
        for noun in re.findall(r'\b(?:per|each|every)\s+([\w-]+)\b', claim, re.I):
            if noun.casefold() in {'year', 'annum', 'month', 'day', 'account'}:
                continue
            if re.search(r'\b' + re.escape(noun) + r's?\b', conditions, re.I):
                return None
        return 'event'
    return None


def header_rows(text):
    """Read complete, contrasting text labels near the start of an indexed table."""
    lines = text.splitlines()[:8]
    separators = max((line.count(' | ') for line in lines), default=0)
    if separators < 2:
        return
    partial = ''
    for line in lines:
        partial = (partial + ' ' + line).strip()
        if partial.count(' | ') < separators:
            continue
        cells = partial.split(' | ')
        partial = ''
        if len(cells) != separators + 1:
            continue
        labels = [words(c) if c and c.strip() != cells[0].strip() and '[' not in c and not re.search(r'[\d$%]', c) else '' for c in cells[1:]]
        if len(set(labels) - {''}) >= 2:
            yield labels


def single_price(text):
    amounts = MONEY.findall(text)
    if len(amounts) == 1:
        return amounts[0].casefold().replace(',', '').replace(' ', '')
    if not amounts and re.search(r'\b(?:waived|free)\b', text, re.I):
        return 'waived'
    return None


def price_conflict(quote, labels, col, claim):
    """A rival column's price cannot support a single-column answer."""
    rows = [line.split(' | ')[1:] for line in quote.splitlines() if ' | ' in line]
    if len(rows) != 1 or len(rows[0]) != len(labels):
        return False
    cells = rows[0]
    claimed = single_price(claim)
    alternatives = {single_price(cell) for cell in cells}
    if claimed is None or claimed not in alternatives or len(alternatives - {None}) < 2:
        return False
    cell = cells[col]
    return (single_price(cell) != claimed and
            (single_price(cell) is not None or not cell.strip() or cell.strip().startswith('[')))


def ambiguous_subset(quote, labels, named, question):
    """A partly blank row with a single price cannot prove a newly narrowed scope."""
    if not named or all(' ' + labels[i] + ' ' in ' ' + words(question) + ' ' for i in named):
        return False
    if set(labels[i] for i in named) == set(labels) - {''}:
        return False
    for line in quote.splitlines():
        cells = line.split(' | ')[1:]
        if len(cells) != len(labels):
            continue
        populated = [c.strip() for c in cells if c.strip() and not c.strip().startswith('[')]
        if 0 < len(populated) < len(cells) and len(set(populated)) == 1 and single_price(populated[0]):
            return True
    return False


NOTE_MARKER = re.compile(r"^\s*(?:\[\d{1,2}\]|\(\d{1,2}\)|\d{1,2}[.)]?)\s+[^\W\d_]")


def standalone_note_price(claim, refs, by_id, other_claims):
    refs = [by_id[r['id']] for r in refs]
    if not refs or not MONEY.search(claim):
        return False
    if not all(b.get('page') and b.get('kind') == 'text' and NOTE_MARKER.match(b['text']) for b in refs):
        return False
    # An additional price needs an explicit citation to the row that invokes
    # the note. A footnote's text alone cannot tie it to a particular option.
    documents = {b['doc_id'] for b in refs}
    prices = set(MONEY.findall(claim))
    for other in other_claims:
        other_prices = set(MONEY.findall(other['text']))
        if other_prices and prices.isdisjoint(other_prices):
            for ref in other['citations']:
                block = by_id[ref['id']]
                if (block['doc_id'] in documents and
                        not NOTE_MARKER.match(block['text'])):
                    return True
    return False


EXTERNAL_CHARGE = re.compile(r'\b(?:surcharges?|additional (?:fees?|charges?)|third[- ]party (?:fees?|charges?))\b', re.I)
POSSIBLE_CHARGE = re.compile(r'\b(?:may|might|can) (?:still )?(?:apply|be (?:levied|charged|imposed|payable))\b', re.I)


def omitted_surcharge(claim, conditions, answer, question):
    if not re.search(r'\b(?:waived|free|no charge)\b', claim, re.I):
        return False
    applicable = any(EXTERNAL_CHARGE.search(sentence) and POSSIBLE_CHARGE.search(sentence)
                     for sentence in re.split(r'[.;\n]', conditions))
    if not applicable or EXTERNAL_CHARGE.search(answer):
        return False
    # A comparison may explicitly exclude the additional costs. Match the
    # exclusion to the charge words, rather than any occurrence of "exclude".
    excluded = re.search(r'\b(?:exclud(?:e|es|ing)|apart from|without considering)\b[^.;!?]{0,90}', question, re.I)
    return not (excluded and EXTERNAL_CHARGE.search(excluded.group()))


GROUP_PERIOD = re.compile(r'\bper (customer|account|member|card|person)\s*[,/]?\s*per (day|week|month|year)\b', re.I)
PERIOD_ALIAS = {'day': 'daily', 'week': 'weekly', 'month': 'monthly', 'year': 'annually'}


def missing_threshold_period(conditions, answer):
    for match in GROUP_PERIOD.finditer(conditions):
        period = match[2].lower()
        if not re.search(r'\b(?:(?:per|each|every|a|one|single|same) ' + period + r'|' +
                         PERIOD_ALIAS[period] + r')\b', answer, re.I):
            return True
    return False


def unacknowledged_waiver(claim, cited_blocks, candidates, question):
    def amounts(text):
        return {v.casefold().replace(',', '').replace(' ', '') for v in MONEY.findall(text)}
    prices = amounts(claim['text'])
    if not prices:
        return False
    terms = set(words(question).split())
    for ref, block in zip(claim['citations'], cited_blocks):
        markers = marked_symbols(ref['quote'], terms)
        if not markers or not block.get('page'):
            continue
        for note in candidates:
            if (note['doc_id'], note.get('page')) != (block['doc_id'], block['page']) or note.get('kind') != 'text':
                continue
            for marker, body in note_bodies(note['text']):
                if marker in markers and re.search(r'\b(?:is|will be) waived\b', body, re.I) and prices & amounts(body):
                    if not re.search(r'\bwaiv(?:e|ed|er)\b', claim['text'], re.I):
                        return True
    return False


def qualifier_issue(draft, selected, targets, expected, readings, question):
    by_id = {b['id']: b for b in selected}
    source_ids = {t['citation_id']: t['source_block_id'] for t in targets}
    answer = ' '.join(c['text'] for c in draft['claims'])
    for index, claim in enumerate(draft['claims']):
        refs = [r for r in expected if r['claim_index'] == index]
        if refs and standalone_note_price(claim['text'], claim['citations'], by_id,
                                          draft['claims'][:index] + draft['claims'][index + 1:]):
            return {'claim_index': index, 'citation_id': refs[0]['citation_id'], 'reason': 'unlinked_note_price'}
        claim_words = ' ' + words(claim['text']) + ' '
        for ref in refs:
            cid = ref['citation_id']
            issue = {'claim_index': index, 'citation_id': cid}
            if omitted_surcharge(claim['text'], readings[cid]['conditions'], answer, question):
                return {**issue, 'reason': 'unconfirmed_surcharge_condition'}
            if missing_threshold_period(readings[cid]['conditions'], answer):
                return {**issue, 'reason': 'unconfirmed_threshold_period'}
            basis = missing_basis(claim['text'], readings[cid]['conditions'])
            if basis:
                return {**issue, 'reason': 'unconfirmed_billing_basis', 'basis': basis}
            source = by_id[source_ids[cid]]
            if source.get('kind') != 'table':
                continue
            # Other claims, the question, and the full parsed table do not establish
            # which customer column the independent reader saw for this claim.
            mapped = [' ' + words(' '.join(readings[r['citation_id']][k] for k in
                                ('transcription', 'column_label', 'row_label'))) + ' '
                      for r in refs if source_ids[r['citation_id']] == source['id']]
            for labels in header_rows(source['text']):
                named = [i for i, label in enumerate(labels) if label and ' ' + label + ' ' in claim_words]
                if ambiguous_subset(ref['quote'], labels, named, question):
                    return {**issue, 'reason': 'ambiguous_column_scope'}
                for col in named:
                    if not any(' ' + labels[col] + ' ' in text for text in mapped):
                        return {**issue, 'reason': 'unconfirmed_column', 'label': labels[col]}
                if len(named) == 1 and price_conflict(ref['quote'], labels, named[0], claim['text']):
                    return {**issue, 'reason': 'conflicting_column_price', 'label': labels[named[0]]}
    return None
