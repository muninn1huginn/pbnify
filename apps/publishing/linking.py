"""How a site's posts are linked from its own pages, varied from site to site: a network whose every site lists
its articles under the same heading in the same place is one footprint. Chosen once, when the plan is made, from
the domain (the same site always gets the same choice back), and shown on the plan for an admin to change.

Whatever is chosen, every post stays reachable: from the home page (its newest), from the articles section and
from the sitemap; a site without a menu link always links the section from its home page.
"""

import hashlib
import random

from .models import PublishingPlan

P = PublishingPlan
NAV = [(P.Nav.FOOTER, 4), (P.Nav.HEADER, 2), (P.Nav.NONE, 4)]
HOME = [(P.Home.LIST, 35), (P.Home.PARAGRAPHS, 35), (P.Home.SINGLE, 30)]


def _pick(rng: random.Random, weighted: list) -> str:
    return rng.choices([v for v, _ in weighted], weights=[w for _, w in weighted])[0]


def varied(domain: str) -> dict:
    """The plan's linking fields for this site."""
    rng = random.Random(int(hashlib.sha256(f"publishing:{domain}".encode()).hexdigest(), 16))
    nav = _pick(rng, NAV)
    home = _pick(rng, HOME)
    return {
        "nav": nav,
        "home_style": home,
        "home_latest": 1 if home == P.Home.SINGLE else rng.randint(2, 5),
        "home_heading": home == P.Home.LIST or rng.random() < 0.6,
        "home_hub_link": nav == P.Nav.NONE or rng.random() < 0.5,
    }
