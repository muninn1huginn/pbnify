"""UI strings and starter categories per locale. Unknown locales fall back to English."""

import random

# A list holds interchangeable wordings; each site takes one (by its look), so the pages differ across sites.
STRINGS = {
    "uk": {
        "about": ["Про нас", "Про сайт", "Про проєкт"],
        "contacts": ["Контакти", "Зв'язатися з нами", "Контакти редакції"],
        "privacy": ["Політика конфіденційності", "Конфіденційність", "Захист даних"],
        "latest": ["Нові матеріали", "Свіжі публікації", "Останні статті"],
        "coming_soon": ["Матеріали готуються.", "Скоро тут з'являться статті.", "Розділ наповнюється."],
        "privacy_body": [
            (
                "<p>Цей сайт є інформаційним ресурсом і не збирає персональні дані через форми. "
                "Сервер може тимчасово зберігати технічні журнали запитів (IP-адреса, час, сторінка) "
                "для забезпечення безпеки й стабільної роботи.</p>"
                "<p>Матеріали сайту мають інформаційний характер і не є медичною порадою.</p>"
            ),
            (
                "<p>Ми не просимо відвідувачів залишати свої дані: на сайті немає форм реєстрації чи підписки. "
                "Для захисту від атак і діагностики збоїв сервер короткий час зберігає службові записи "
                "про запити — адресу IP, час і відкриту сторінку.</p>"
                "<p>Статті подано для ознайомлення; вони не замінюють консультацію фахівця.</p>"
            ),
            (
                "<p>Ми поважаємо вашу приватність. Сайт не використовує форм для збору персональної інформації, "
                "а технічні логи сервера (IP, час звернення, адреса сторінки) зберігаються обмежений час "
                "і лише для безпеки.</p>"
                "<p>Інформація на сайті загальна й не є медичною рекомендацією.</p>"
            ),
        ],
        "about_fallback": [
            "{brand} — редакційний ресурс про {niche}.",
            "{brand} розповідає про {niche} простими словами.",
            "На {brand} ми збираємо корисні матеріали про {niche}.",
        ],
        "not_found": ["Сторінку не знайдено", "Такої сторінки немає", "404 — сторінку не знайдено"],
        "home": ["На головну", "Головна", "Повернутися на головну"],
    },
    "en": {
        "about": ["About", "About us", "About the site"],
        "contacts": ["Contact", "Contact us", "Get in touch"],
        "privacy": ["Privacy policy", "Privacy", "Privacy notice"],
        "latest": ["Latest", "Recent articles", "New on the site"],
        "coming_soon": ["Articles are on the way.", "New articles are coming soon.", "This section is being filled."],
        "privacy_body": [
            (
                "<p>This is an informational website and does not collect personal data through forms. "
                "The server may temporarily keep technical request logs (IP address, time, page) for security "
                "and reliability.</p><p>Content is for general information and is not medical advice.</p>"
            ),
            (
                "<p>We do not ask visitors for personal details: there are no sign-up or subscription forms here. "
                "To guard against attacks and diagnose errors, the server briefly keeps service records of "
                "requests, such as the IP address, time and page opened.</p>"
                "<p>Articles are provided for reference and do not replace advice from a professional.</p>"
            ),
            (
                "<p>We respect your privacy. The site uses no forms to collect personal information, and the "
                "server's technical logs (IP, time of request, page address) are kept for a limited time and for "
                "security only.</p><p>Information on this site is general and is not a medical recommendation.</p>"
            ),
        ],
        "about_fallback": [
            "{brand} is an editorial resource about {niche}.",
            "{brand} covers {niche} in plain words.",
            "At {brand} we collect useful reading on {niche}.",
        ],
        "not_found": ["Page not found", "Nothing here", "404 — page not found"],
        "home": ["Home", "Back to the home page", "Go to the main page"],
    },
}


def strings(code: str, seed: str = "") -> dict[str, str]:
    """The UI strings, each in one of its wordings (chosen by the site's look seed; the first without one)."""
    return {
        k: (random.Random(f"{seed}:{k}").choice(v) if seed else v[0]) if isinstance(v, list) else v
        for k, v in STRINGS[code].items()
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
