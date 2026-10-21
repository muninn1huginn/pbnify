"""Known clients: the protected search engines, sample User-Agents for checks, and the starting registry.

Search engines are protected in two places: a rule that would answer one of them instead of the site (403, 404,
410, 429, 500, 503) is refused when it is saved (.policy.validate_rule), and every generated answering matcher
excludes them (.policy.render), so even a rule written to match "bot" leaves them alone. The registry starts
with every rule off and set to Allow: the platform blocks nothing until an admin says so.
"""

# Substrings of the User-Agent of crawlers that index sites for search. Never answered instead of the site.
SEARCH_ENGINE_TOKENS = [
    "googlebot", "google-inspectiontool", "googleother", "storebot-google", "adsbot-google", "mediapartners-google",
    "apis-google", "feedfetcher-google", "google-extended", "bingbot", "bingpreview", "adidxbot", "msnbot",
    "yandex", "duckduckbot", "duckassistbot", "applebot", "baiduspider", "slurp", "sogou", "seznambot", "yeti/",
    "petalbot", "qwant", "coccocbot", "naverbot", "daum",
]  # fmt: skip

SEARCH_ENGINE_SAMPLES = [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (Linux; Android 6.0.1; Nexus 5X Build/MMB29P) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.6478.126 Mobile Safari/537.36 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Googlebot-Image/1.0",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "Mozilla/5.0 (compatible; YandexBot/3.0; +http://yandex.com/bots)",
    "DuckDuckBot/1.1; (+http://duckduckgo.com/duckduckbot.html)",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/13.1.1 "
    "Safari/605.1.15 (Applebot/0.1; +http://www.apple.com/go/applebot)",
    "Mozilla/5.0 (compatible; Baiduspider/2.0; +http://www.baidu.com/search/spider.html)",
    "Mozilla/5.0 (compatible; Yahoo! Slurp; http://help.yahoo.com/help/us/ysearch/slurp)",
    "Mozilla/5.0 (compatible; SeznamBot/4.0; +https://o-seznam.cz/napoveda/vyhledavani/en/seznambot-crawler/)",
]

# People. An answering rule that matches one of these would turn visitors away: refused when saved.
BROWSER_SAMPLES = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_6) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 "
    "Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 "
    "Mobile Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 "
    "Safari/537.36 Edg/130.0.0.0",
]

# What the health check after an apply sends: a visitor and a search engine must both get the site.
HEALTH_BROWSER_UA = BROWSER_SAMPLES[2]
HEALTH_SEARCH_ENGINE_UA = SEARCH_ENGINE_SAMPLES[0]

# (name, category, pattern, sample User-Agent). Seeded off and Allow; search engines on, as Allow.
CATALOG = [
    ("Googlebot", "search_engines", "googlebot", SEARCH_ENGINE_SAMPLES[0]),
    ("Bingbot", "search_engines", "bingbot", SEARCH_ENGINE_SAMPLES[3]),
    ("YandexBot", "search_engines", "yandexbot", SEARCH_ENGINE_SAMPLES[4]),
    ("DuckDuckBot", "search_engines", "duckduckbot", SEARCH_ENGINE_SAMPLES[5]),
    ("Applebot", "search_engines", "applebot", SEARCH_ENGINE_SAMPLES[6]),
    ("Baiduspider", "search_engines", "baiduspider", SEARCH_ENGINE_SAMPLES[7]),
    ("AhrefsBot", "seo_analytics", "ahrefsbot", "Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)"),
    ("SemrushBot", "seo_analytics", "semrushbot",
     "Mozilla/5.0 (compatible; SemrushBot/7~bl; +http://www.semrush.com/bot.html)"),
    ("MJ12bot", "seo_analytics", "mj12bot", "Mozilla/5.0 (compatible; MJ12bot/v1.4.8; http://mj12bot.com/)"),
    ("DotBot", "seo_analytics", "dotbot",
     "Mozilla/5.0 (compatible; DotBot/1.2; +https://opensiteexplorer.org/dotbot; help@moz.com)"),
    ("BLEXBot", "seo_analytics", "blexbot", "Mozilla/5.0 (compatible; BLEXBot/1.0; +http://webmeup-crawler.com/)"),
    ("DataForSeoBot", "seo_analytics", "dataforseobot",
     "Mozilla/5.0 (compatible; DataForSeoBot/1.0; +https://dataforseo.com/dataforseo-bot)"),
    ("serpstatbot", "seo_analytics", "serpstatbot",
     "serpstatbot/2.1 (advanced backlink tracking bot; https://serpstatbot.com/; abuse@serpstatbot.com)"),
    ("Barkrowler", "seo_analytics", "barkrowler",
     "Mozilla/5.0 (compatible; Barkrowler/0.9; +https://babbar.tech/crawler)"),
    ("UptimeRobot", "monitoring", "uptimerobot", "Mozilla/5.0+(compatible; UptimeRobot/2.0; http://www.uptimerobot.com/)"),
    ("Pingdom", "monitoring", "pingdom", "Pingdom.com_bot_version_1.4_(http://www.pingdom.com/)"),
    ("StatusCake", "monitoring", "statuscake", "Mozilla/5.0 (compatible; StatusCake)"),
    ("Site24x7", "monitoring", "site24x7", "Site24x7"),
    ("python-requests", "generic", "python-requests", "python-requests/2.32.3"),
    ("curl", "generic", "curl/", "curl/8.10.1"),
    ("Wget", "generic", "wget/", "Wget/1.24.5"),
    ("Go-http-client", "generic", "go-http-client", "Go-http-client/1.1"),
    ("Scrapy", "generic", "scrapy", "Scrapy/2.11.2 (+https://scrapy.org)"),
    ("HeadlessChrome", "generic", "headlesschrome",
     "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/130.0.0.0 Safari/537.36"),
]  # fmt: skip
