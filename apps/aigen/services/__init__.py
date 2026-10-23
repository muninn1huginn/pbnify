"""AI Generator pipeline and editorial actions.

A run is driven by the platform's job engine (job type "aigen_run", queue "generation") in three steps:
plan (the blueprint, then the design tokens if Claude may pick them), seo (for pages with keywords: Google's
results, the competitors, a heading structure) and content (every page, then the QA). Every step first checks
the run: cancel and pause requests, and the budget before each paid call. Every external call is recorded in
the ledger under a key made of the run, the page, the attempt and the revision count, with the validated
answer, so a step re-run after a crash reuses what was already paid for instead of calling again.

Nothing here publishes. A release is built for preview, approved against the exact revisions it contains, and
handed to the platform's own launch/redeploy jobs, whose build step rebuilds it and checks it file by file.

The pieces: runs (settings → snapshot → estimate → a run), prompting (the requests to Claude), pipeline
(the run's steps), revisions (new revisions and their QA), design, editorial (what operators do to a
draft), release (preview → approval → deploy) and locales (a language added to a written site). What every
step stands on - money, the ledger, the run's guard - is apps.aigen.runtime, which the SEO app uses too.
"""

from ..runtime import *  # noqa: F403
from .design import *  # noqa: F403
from .editorial import *  # noqa: F403
from .locales import *  # noqa: F403
from .pipeline import *  # noqa: F403
from .prompting import *  # noqa: F403
from .release import *  # noqa: F403
from .revisions import *  # noqa: F403
from .runs import *  # noqa: F403
