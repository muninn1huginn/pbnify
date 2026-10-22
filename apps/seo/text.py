"""Words, stems and phrases: the one tokenizer that TF-IDF, keyword checks and the QA all share.

A term is counted by its stems, so "догляд за волоссям" and "догляду за волоссям" are the same term, and the
form shown to people is the one competitors use most. The stemmer is a light suffix stripper (no dictionary):
it only has to put the inflected forms of one word together, never to produce a real lemma.
"""

import re
import unicodedata
from collections import Counter

from .stopwords import for_language

BREAK = re.compile(r"[.!?;:,()\[\]{}«»\"“”„|•·–—/\n\t]+")
WORD = re.compile(r"[^\W\d_](?:[^\W_]|['’ʼ-](?=[^\W\d_]))*", re.UNICODE)

# Longest first; a suffix is cut only if the stem keeps MIN_STEM letters.
_SUFFIXES = {
    "uk": """ями ами ові еві ого ому ими іми ій ий ої ою ею ах ях ів їв ом ем ам ям ує ють ують
        ала ало али ати ити іти ь а я о е и і у ю є ї""",
    "ru": """ями ами ого его ому ему ыми ими ах ях ов ев ей ой ий ый ая яя ое ее ую юю ом ем ам ям ет ут
        ют ит ат ял ал ил ла ло ли ь а я о е ы и у ю""",
    "pl": """ami ach ego emu ymi imi ów om ach ie ia ii ą ę y i a e o u""",
    "en": """ational ization fulness iveness ingly edly ments ment ness ings ing ies ied ed es s""",
    "de": """ungen ung heit keit lich isch ern em en er es e s""",
    "es": """aciones ación mente idades idad ando iendo ados adas ido ida os as es a o s""",
    "fr": """ations ation ements ement ités ité euses euse eux es e s""",
    "it": """azioni azione mente ità ando endo ati ate iti ite i e a o""",
    "pt": """ações ação mente idades idade ando endo ados adas idos idas os as es a o s""",
}
SUFFIXES = {lang: sorted(s.split(), key=len, reverse=True) for lang, s in _SUFFIXES.items()}
MIN_STEM = 4


def lang_of(locale: str) -> str:
    return (locale or "en").split("-")[0].lower()


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").lower()
    return text.replace("ё", "е").replace("’", "'").replace("ʼ", "'")


def words(text: str) -> list[str]:
    return [w.replace("'", "") for w in WORD.findall(normalize(text))]


def stem(word: str, lang: str) -> str:
    for suffix in SUFFIXES.get(lang, ()):
        if word.endswith(suffix) and len(word) - len(suffix) >= MIN_STEM:
            return word[: -len(suffix)]
    return word


class Tokens:
    """A text as words and their stems, with stop words marked."""

    def __init__(self, text: str, lang: str):
        self.lang = lang
        self.words, self.segment = [], []  # a phrase never crosses punctuation: segment ids must match
        for n, part in enumerate(BREAK.split(text or "")):
            found = words(part)
            self.words += found
            self.segment += [n] * len(found)
        self.stems = [stem(w, lang) for w in self.words]
        stop = for_language(lang)
        self.stop = [w in stop or len(w) < 2 for w in self.words]

    def __len__(self):
        return len(self.words)

    def ngrams(self, n: int):
        """(stem key, surface form) of every n-gram that neither starts nor ends with a stop word.
        A function word inside is kept: "догляд за волоссям" is one term."""
        for i in range(len(self.words) - n + 1):
            if self.stop[i] or self.stop[i + n - 1] or self.segment[i] != self.segment[i + n - 1]:
                continue
            yield " ".join(self.stems[i : i + n]), " ".join(self.words[i : i + n])

    def count(self, phrase_key: str) -> int:
        """Occurrences of a phrase (given as its stem key) in this text."""
        target = phrase_key.split()
        n = len(target)
        if not n:
            return 0
        return sum(
            1
            for i in range(len(self.stems) - n + 1)
            if self.stems[i : i + n] == target and self.segment[i] == self.segment[i + n - 1]
        )


def phrase_key(phrase: str, lang: str) -> str:
    return " ".join(stem(w, lang) for w in words(phrase))


def counts(tokens: Tokens, max_n: int = 3) -> tuple[Counter, dict[str, Counter]]:
    """(stem key → count, stem key → Counter of surface forms) for 1..max_n-grams."""
    found, forms = Counter(), {}
    for n in range(1, max_n + 1):
        for key, surface in tokens.ngrams(n):
            found[key] += 1
            forms.setdefault(key, Counter())[surface] += 1
    return found, forms
