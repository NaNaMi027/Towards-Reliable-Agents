"""Locate symbol notes by their physical page and marked word in a PDF row."""
import re

SYMBOLS = r'[±§†‡¶※*^~@#]'
ATTACHED = re.compile(r'([^\W_]{3,})\s*(' + SYMBOLS + ')', re.UNICODE)
NOTE = re.compile(r'(?m)^[ \t]*(' + SYMBOLS + r')[ \t]+(?=[^\W\d_])')


def marked_symbols(text, query_words):
    return {marker for word, marker in ATTACHED.findall(text.casefold()) if word in query_words}


def note_bodies(text):
    matches = list(NOTE.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        yield match[1], text[match.end():end].strip()

