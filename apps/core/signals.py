"""Signals of the core layer, for apps built on top of it (the core imports none of them).

job_finished(sender=Job, job=Job): a job ended as SUCCEEDED or FAILED (a step failed, or the reaper found its
worker lost). Sent with send_robust after the status is committed: a receiver can never fail the job.
"""

from django.dispatch import Signal

job_finished = Signal()
