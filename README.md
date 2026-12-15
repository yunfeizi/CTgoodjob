# CTgoodjobs Hong Kong Job Search

Searches jobs on [CTgoodjobs](https://www.ctgoodjobs.hk/) (job search at `jobs.ctgoodjobs.hk`) by keyword and monthly salary range, and saves the results to a dataset. Built with Crawlee for Python and Playwright.

## Input

| Field | Description |
| --- | --- |
| `keyword` | Job title, skill or company to search for. |
| `salary_from` / `salary_to` | Monthly salary range in HKD (0 = no limit). |
| `max_items` | Maximum number of jobs to save (default 50). |
| `max_pages` | Maximum number of result pages to open (default 3). |
| `debug` | Save rendered HTML and screenshots of each page to the key-value store (`DEBUG_*` keys) and log extra details. |
| `proxy_configuration` | Apify Proxy settings. The site is protected by AWS WAF; residential proxies with country `HK` work best. |

## Output

Each dataset item has: `title`, `company`, `location`, `salary`, `posted`, `url`, `keyword`, `page`, and `raw_text` (all text lines of the result card, useful to verify the field parsing).

Company, location, salary and posted date are parsed heuristically from the result card text, so check them against `raw_text`.

## Troubleshooting

- The log prints status, page title, candidate link counts and sample cards for every page.
- If the log says `Blocked by AWS WAF / CAPTCHA`, enable residential proxies (country HK). The Actor does not try to solve or bypass CAPTCHAs.
- With `debug` on, open the run's key-value store and view `DEBUG_page<N>_*_html` and `*_screenshot` to see what the browser saw.

## Run locally

```bash
apify run
```

Put the input in `storage/key_value_stores/default/INPUT.json`. Please respect the site's terms of service and keep request volumes low.
