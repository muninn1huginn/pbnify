"""UI strings and starter categories per locale. Unknown locales fall back to English."""

STRINGS = {
    "uk": {
        "about": "Про нас",
        "contacts": "Контакти",
        "privacy": "Політика конфіденційності",
        "latest": "Нові матеріали",
        "coming_soon": "Матеріали готуються.",
        "privacy_body": (
            "<p>Цей сайт є інформаційним ресурсом і не збирає персональні дані через форми. "
            "Сервер може тимчасово зберігати технічні журнали запитів (IP-адреса, час, сторінка) "
            "для забезпечення безпеки й стабільної роботи.</p>"
            "<p>Матеріали сайту мають інформаційний характер і не є медичною порадою.</p>"
        ),
        "about_fallback": "{brand} — редакційний ресурс про {niche}.",
    },
    "en": {
        "about": "About",
        "contacts": "Contact",
        "privacy": "Privacy policy",
        "latest": "Latest",
        "coming_soon": "Articles are on the way.",
        "privacy_body": (
            "<p>This is an informational website and does not collect personal data through forms. "
            "The server may temporarily keep technical request logs (IP address, time, page) for security "
            "and reliability.</p><p>Content is for general information and is not medical advice.</p>"
        ),
        "about_fallback": "{brand} is an editorial resource about {niche}.",
    },
}

NICHE_LABELS = {
    "uk": {
        "skincare": "догляд за шкірою",
        "haircare": "догляд за волоссям",
        "makeup": "макіяж",
        "fragrance": "парфумерію",
        "bodycare": "догляд за тілом",
        "nailcare": "догляд за нігтями",
        "beauty_editorial": "красу та догляд",
        "mixed": "красу та догляд",
    },
    "en": {
        "skincare": "skincare",
        "haircare": "haircare",
        "makeup": "makeup",
        "fragrance": "fragrance",
        "bodycare": "body care",
        "nailcare": "nail care",
        "beauty_editorial": "beauty",
        "mixed": "beauty and self-care",
    },
}

STARTER_CATEGORIES = {
    "uk": {
        "skincare": [("Інгредієнти", "ingredients"), ("Типи шкіри", "skin-types"), ("Щоденний догляд", "routine")],
        "haircare": [("Типи волосся", "hair-types"), ("Догляд", "care"), ("Укладки", "styling")],
        "makeup": [("Обличчя", "face"), ("Очі", "eyes"), ("Губи", "lips")],
        "fragrance": [("Ароматичні родини", "families"), ("Ноти", "notes"), ("Як обрати", "how-to-choose")],
        "bodycare": [("Шкіра тіла", "body-skin"), ("Сонцезахист", "sun-care"), ("Ритуали", "rituals")],
        "nailcare": [("Догляд за нігтями", "care"), ("Манікюр", "manicure"), ("Кутикула", "cuticle")],
        "_default": [("Догляд", "care"), ("Інгредієнти", "ingredients"), ("Гіди", "guides")],
    },
    "en": {
        "skincare": [("Ingredients", "ingredients"), ("Skin types", "skin-types"), ("Routines", "routine")],
        "haircare": [("Hair types", "hair-types"), ("Care", "care"), ("Styling", "styling")],
        "makeup": [("Face", "face"), ("Eyes", "eyes"), ("Lips", "lips")],
        "fragrance": [("Families", "families"), ("Notes", "notes"), ("How to choose", "how-to-choose")],
        "bodycare": [("Body skin", "body-skin"), ("Sun care", "sun-care"), ("Rituals", "rituals")],
        "nailcare": [("Nail care", "care"), ("Manicure", "manicure"), ("Cuticles", "cuticle")],
        "_default": [("Care", "care"), ("Ingredients", "ingredients"), ("Guides", "guides")],
    },
}


def lang(locale: str) -> str:
    code = (locale or "en").split("-")[0].lower()
    return code if code in STRINGS else "en"
