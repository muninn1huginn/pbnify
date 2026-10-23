"""Link Placement Manager: sponsored links to acceptors, placed on the platform's own sites.

An admin keeps the catalogue of acceptors (target URLs). An operator plans placements: an acceptor, an anchor
and a donor site, on its home page, on one of its pages, or on a new page. Claude reads the page and writes a
short disclosed block (or the new page); the operator reviews the preview and the diff, an approver approves
the exact revision, and an admin deploys it through the platform's own build → upload → activate, then the live
HTML is verified.

A placement is never an edited file. Each revision holds a change spec (where, what text, which link) that
overlay.py applies to a fresh build of the site; every build of the site applies its live placements, so a later
redeploy keeps them and a rollback is "not in the site any more" plus a build.

The pieces: models; dom (an HTML tree with source offsets, so an edit touches only its own bytes); markup (what
a page is made of and the edits a placement makes); overlay (a change spec applied to a build); prompts and
answers (the requests to Claude and the checks of its answers); donors (which sites may carry a placement);
pipeline (the prepare and publish jobs); verify (the live HTML); services (what people do).
"""
