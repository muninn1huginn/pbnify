"""What the network costs: one ledger of servers and domains, and the analytics built on it.

    ledger    one normalized row per server and per domain: what the Costs tabs list and export
    overview  the dashboard: run rate, unit cost, allocation to projects, the next 12 months, spend history

Money is Decimal inside and a string with two decimals ("12.50") in rows, in USD.

Allocation model (how a server's bill reaches projects): a server's monthly cost is split equally between the
sites on it (archived ones excepted); a project gets the shares of its sites. A server without sites is
"unallocated". A domain's yearly cost (the registrar's renewal price, else its purchase price) goes to the
domain's project, a twelfth a month.
"""
