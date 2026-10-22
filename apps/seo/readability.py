"""How easy a text is to read: Flesch Reading Ease (0–100, higher is easier) and a school grade, with the
coefficients each language family was fitted on. Syllables are counted as vowel groups, which is close enough
for comparing pages with each other; it is a measure for the brief, not a linguistic verdict."""

import re

VOWELS = re.compile(r"[aeiouyаеєиіїоуюяыэёáéíóúýąęöüäåøæœ]+", re.I)
SENTENCE = re.compile(r"[.!?…]+(?:\s|$)")
WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
# (base, words per sentence, syllables per word); Russian/Ukrainian after Oborneva, the rest Flesch's English
EASE = {"ru": (206.835, 1.3, 60.1), "uk": (206.835, 1.3, 60.1), "be": (206.835, 1.3, 60.1)}
GRADE = {"ru": (0.5, 8.4, 15.59), "uk": (0.5, 8.4, 15.59), "be": (0.5, 8.4, 15.59)}


def measure(text: str, lang: str) -> dict:
    """{readability 0–100, grade, sentences, words}; empty text → zeros."""
    words = WORD.findall(text or "")
    if len(words) < 30:
        return {"readability": None, "grade": None, "sentences": 0, "words": len(words)}
    sentences = max(1, len(SENTENCE.findall(text)) or text.count("\n") + 1)
    syllables = sum(max(1, len(VOWELS.findall(w))) for w in words)
    asl, asw = len(words) / sentences, syllables / len(words)
    lang = (lang or "en").split("-")[0].lower()
    base, a, b = EASE.get(lang, (206.835, 1.015, 84.6))
    ga, gb, gc = GRADE.get(lang, (0.39, 11.8, 15.59))
    return {
        "readability": round(max(0.0, min(100.0, base - a * asl - b * asw))),
        "grade": round(max(0.0, ga * asl + gb * asw - gc), 1),
        "sentences": sentences,
        "words": len(words),
    }
