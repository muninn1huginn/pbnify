from apps.core.jobs import create_job
from apps.core.tasks import enqueue_job


def launch_sites(sites, user=None) -> list:
    """Bulk launch: one independent idempotent job per site."""
    jobs = []
    for site in sites:
        job = create_job("launch_site", site, user=user)
        enqueue_job(job)
        job.refresh_from_db()
        jobs.append(job)
    return jobs
