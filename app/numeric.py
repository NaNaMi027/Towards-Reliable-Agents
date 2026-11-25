"""Compare explicit calendar dates while preserving strict non-date numbers."""
import calendar
import re
from collections import Counter
from datetime import date

NUMBER = re.compile(r'[+\-\u2212]?\d+(?:[,.]\d+)*(?:\s*%)?')
MONTHS = {name.lower():i for i in range(1,13)
          for name in (calendar.month_name[i],calendar.month_abbr[i])}
MONTH = '(?:'+'|'.join(sorted(MONTHS,key=len,reverse=True))+r')\.?'
DATE = re.compile(
    r'(?<![a-zA-Z0-9_+\-])(?:'
    r'(?P<iso>\d{4}-\d{2}-\d{2})|'
    r'(?P<cn>\d{4}年\s*\d{1,2}月\s*\d{1,2}日)|'
    rf'(?P<dmy>\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}\s+\d{{4}})|'
    rf'(?P<mdy>{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,\s*|\s+)\d{{4}})'
    r')(?![a-zA-Z0-9_%])', re.IGNORECASE)


def numbers(text):
    # Preserve superscript/subscript runs as separate tokens: 80¹ is 80 + note 1,
    # never 801. Avoid broad NFKC, which also rewrites fractions and other symbols.
    text = re.sub(r'[⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉]+', lambda m: ' '+m.group().translate(
        str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉','01234567890123456789'))+' ', text)
    return [re.sub(r'\s+','',n).replace('\u2212','-') for n in NUMBER.findall(text)]


def numeric_tokens(text):
    dates=[]
    def replace(match):
        raw=match.group()
        if match.group('iso'):
            year,month,day=map(int,raw.split('-'))
        elif match.group('cn'):
            year,month,day=map(int,re.findall(r'\d+',raw))
        else:
            parts=re.findall(r'\d+|[a-z]+',raw.lower())
            parts=[p for p in parts if p not in {'st','nd','rd','th'}]
            if match.group('dmy'): day,month,year=int(parts[0]),MONTHS[parts[1]],int(parts[2])
            else: month,day,year=MONTHS[parts[0]],int(parts[1]),int(parts[2])
        dates.append('date:'+date(year,month,day).isoformat())
        return ' '
    remainder=DATE.sub(replace,text)
    return dates+numbers(remainder)


def source_context(blocks, cited):
    locations={(b.get('doc_id'),b.get('page')) for b in cited if b.get('doc_id') and b.get('page')}
    return [b.get('text','') for b in blocks if (b.get('doc_id'),b.get('page')) in locations]


def numeric_supported(claim, sources, counted=False, context=()):
    return numeric_comparison(claim, sources, counted, context)['supported']


def numeric_comparison(claim, sources, counted=False, context=()):
    """Diagnostic tokens are unverified observations, never a delivered answer."""
    if isinstance(sources,str): sources=[sources]
    # Only identifiers proven to be headings on a cited page are non-quantities.
    # Unknown identifiers still retain their digits and fail conservatively.
    headings=set()
    for text in [*sources, *context]:
        headings.update(re.findall(r'(?m)^\s*([A-Z]{1,4}\d+(?:\.\d+)*)\.\s+[A-Za-z]',text))
    def without_headings(text):
        for label in sorted(headings,key=len,reverse=True):
            text=re.sub(r'(?<![\w.])'+re.escape(label)+r'(?!\w|\.\d)', ' ', text)
        return text
    try:
        wanted=numeric_tokens(without_headings(claim))
        available=[t for source in sources for t in numeric_tokens(without_headings(source))]
    except ValueError:
        return {'supported': False, 'error': 'invalid_calendar_date', 'counted': counted}
    missing = (list((Counter(wanted)-Counter(available)).elements()) if counted
               else sorted(set(wanted)-set(available)))
    return dict(supported=not missing, missing=missing, expected=wanted,
                observed=available, counted=counted, heading_identifiers=sorted(headings))
