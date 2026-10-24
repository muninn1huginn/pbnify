"""Paging the long site lists (Monitoring, Traffic): 50 rows a page, counted without their sums."""

from rest_framework.pagination import PageNumberPagination


class SitePages(PageNumberPagination):
    page_size = 50


class Listed:
    """The site list for the paginator: rows with their sums, counted without them (the filters need no sums, and
    a count over the aggregated query would compute every site's sums a second time)."""

    ordered = True

    def __init__(self, rows, plain):
        self.rows, self.plain = rows, plain

    def count(self) -> int:
        return self.plain.count()

    def __getitem__(self, key):
        return self.rows[key]
