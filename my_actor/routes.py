"""Router and request handlers for the ctgoodjobs.hk job search crawler."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlencode, urljoin

from apify import Actor
from crawlee import Request
from crawlee.crawlers import PlaywrightCrawlingContext
from crawlee.router import Router

SEARCH_URL = 'https://jobs.ctgoodjobs.hk/jobs'

router = Router[PlaywrightCrawlingContext]()

SALARY_RE = re.compile(r'(\$|HK\$|HKD|\d+(\.\d+)?\s*k\b|negotiable|面議|月薪)', re.IGNORECASE)
DATE_RE = re.compile(
    r'(\d+\s*(s|m|h|d|w|y|sec|min|minute|hour|day|week|month|year)s?\s*ago|today|yesterday|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})',
    re.IGNORECASE,
)

# Runs inside the browser: finds job-detail links and the text of the card around each link.
EXTRACT_JS = r"""
() => {
  const jobHref = /\/job\/\d+|[?&]current_job=\d+/i;
  const listHref = /^$/;
  const anchors = Array.from(document.querySelectorAll('a[href]'));
  const byHref = new Map();
  for (const a of anchors) {
    const href = a.href;
    if (!href || !jobHref.test(href) || listHref.test(new URL(href).pathname + new URL(href).search)) continue;
    const text = (a.innerText || a.getAttribute('title') || '').trim();
    if (!byHref.has(href)) byHref.set(href, []);
    byHref.get(href).push({a, text});
  }
  const results = [];
  for (const [href, items] of byHref) {
    const best = items.reduce((x, y) => (y.text.length > x.text.length ? y : x));
    // Walk up until the container holds other jobs' links; the previous level is the card.
    let card = best.a.closest('.job-card');
    if (!card) {
      card = best.a;
      while (card.parentElement && card.parentElement !== document.body) {
        const parent = card.parentElement;
        const others = Array.from(parent.querySelectorAll('a[href]'))
          .filter(x => jobHref.test(x.href) && x.href !== href);
        if (others.length > 0) break;
        card = parent;
      }
    }
    results.push({
      href,
      title: best.text,
      card_tag: card.tagName.toLowerCase(),
      card_class: card.className && card.className.toString ? card.className.toString() : '',
      lines: (card.innerText || '').split('\n').map(s => s.trim()).filter(Boolean),
    });
  }
  return results;
}
"""


@dataclass
class RunState:
    """Per-run settings and counters shared with the handlers."""

    keyword: str = ''
    max_items: int = 50
    max_pages: int = 3
    debug: bool = True
    salary_from: int | None = None
    salary_to: int | None = None
    saved: int = 0
    seen_urls: set[str] = field(default_factory=set)


STATE = RunState()


def build_search_url(page: int) -> str:
    """Build the search URL for the given 1-based page number."""
    params: dict[str, str | int] = {}
    if STATE.keyword:
        params['q'] = STATE.keyword
    if STATE.salary_from or STATE.salary_to:
        params['salary_type'] = 'MON'
        params['salary_from'] = STATE.salary_from or 0
        params['salary_to'] = STATE.salary_to or 999999
    if page > 1:
        params['page'] = page
    query = urlencode(params)
    return f'{SEARCH_URL}?{query}' if query else SEARCH_URL


def parse_card(item: dict) -> dict:
    """Turn raw card text lines into job fields using simple heuristics."""
    title = (item.get('title') or '').strip()
    all_lines = item.get('lines', [])
    if '\n' in title:
        # The anchor wraps the whole card; the title is the second line (after the company).
        title = all_lines[1] if len(all_lines) > 1 else all_lines[0]
    # Card lines: company, title, [tags...], location, experience, [salary], posted, [Promoted].
    idx = all_lines.index(title) if title in all_lines else -1
    company = all_lines[idx - 1] if idx > 0 else None
    salary = next((line for line in all_lines[idx + 1 :] if SALARY_RE.search(line)), None)
    body = [line for line in all_lines[idx + 1 :] if line != salary]
    posted_idx = next((i for i, line in enumerate(body) if DATE_RE.fullmatch(line.strip())), None)
    posted = body[posted_idx] if posted_idx is not None else None
    # Location sits two lines before the posted date (experience is in between).
    location = body[posted_idx - 2] if posted_idx is not None and posted_idx >= 2 else None
    return {
        'title': title or (all_lines or [''])[0],
        'company': company,
        'location': location,
        'salary': salary,
        'posted': posted,
        'url': item['href'],
    }


async def save_debug(context: PlaywrightCrawlingContext, page_no: int, tag: str) -> None:
    """Store the rendered HTML and a screenshot in the key-value store for troubleshooting."""
    if not STATE.debug:
        return
    try:
        html = await context.page.content()
        await Actor.set_value(f'DEBUG_page{page_no}_{tag}_html', html, content_type='text/html; charset=utf-8')
        png = await context.page.screenshot(full_page=True)
        await Actor.set_value(f'DEBUG_page{page_no}_{tag}_screenshot', png, content_type='image/png')
        Actor.log.info(f'[debug] saved DEBUG_page{page_no}_{tag}_html / _screenshot (html size={len(html)})')
    except Exception as exc:  # noqa: BLE001
        Actor.log.warning(f'[debug] failed to save debug artifacts: {exc!r}')


COUNT_JS = r"""
() => new Set(Array.from(document.querySelectorAll('a[href]'))
  .map(a => a.href).filter(h => /\/job\/\d+|[?&]current_job=\d+/i.test(h))).size
"""

SCROLL_JS = r"""
() => {
  window.scrollTo(0, document.body.scrollHeight);
  for (const el of document.querySelectorAll('*')) {
    if (el.scrollHeight > el.clientHeight + 50 && /(auto|scroll)/.test(getComputedStyle(el).overflowY)) {
      el.scrollTop = el.scrollHeight;
    }
  }
}
"""


async def scroll_to_load_all(context: PlaywrightCrawlingContext, page_no: int) -> None:
    """Scroll the page and any scrollable list until no more job links load (lazy loading)."""
    page = context.page
    previous = -1
    for round_no in range(1, 31):
        count = await page.evaluate(COUNT_JS)
        context.log.info(f'[page {page_no}] scroll round {round_no}: {count} job links')
        if count == previous or count >= STATE.max_items:
            break
        previous = count
        await page.evaluate(SCROLL_JS)
        await page.wait_for_timeout(1200)


@router.default_handler
async def search_handler(context: PlaywrightCrawlingContext) -> None:
    """Load a search result page, extract jobs, and enqueue the next page."""
    log = context.log
    page = context.page
    page_no = int(context.request.user_data.get('page', 1))
    log.info(f'[page {page_no}] handling {context.request.url}')

    if context.response is not None:
        log.info(f'[page {page_no}] HTTP status={context.response.status} final_url={page.url}')

    try:
        await page.wait_for_load_state('networkidle', timeout=30_000)
    except Exception as exc:  # noqa: BLE001
        log.warning(f'[page {page_no}] networkidle not reached: {exc!r}')

    title = await page.title()
    html = await page.content()
    log.info(f'[page {page_no}] title={title!r} html_length={len(html)}')

    # Do not try to bypass bot protection: report it and stop this page.
    if 'Human Verification' in title or ('awswaf' in html.lower() and 'captcha' in html.lower()):
        log.error(
            f'[page {page_no}] Blocked by AWS WAF / CAPTCHA. Try residential proxies (country HK) '
            'via the proxy_configuration input. Nothing was bypassed.'
        )
        await save_debug(context, page_no, 'blocked')
        return

    try:
        await page.wait_for_selector('a[href*="/job/"], a[href*="current_job="]', timeout=15_000)
    except Exception as exc:  # noqa: BLE001
        log.warning(f'[page {page_no}] no job-like links appeared within 15s: {exc!r}')

    await scroll_to_load_all(context, page_no)
    await save_debug(context, page_no, 'result')

    raw_items = await page.evaluate(EXTRACT_JS)
    log.info(f'[page {page_no}] candidate job links found: {len(raw_items)}')
    for sample in raw_items[:5]:
        log.info(
            f'[page {page_no}] sample: href={sample["href"]} title={sample["title"]!r} '
            f'card=<{sample["card_tag"]} class="{sample["card_class"]}"> lines={sample["lines"][:8]}'
        )

    new_count = 0
    for raw in raw_items:
        if STATE.saved >= STATE.max_items:
            break
        url = raw['href']
        if url in STATE.seen_urls:
            continue
        STATE.seen_urls.add(url)
        job = parse_card(raw)
        job['keyword'] = STATE.keyword
        job['page'] = page_no
        job['raw_text'] = raw['lines']
        await context.push_data(job)
        STATE.saved += 1
        new_count += 1
    log.info(f'[page {page_no}] saved {new_count} new jobs (total {STATE.saved}/{STATE.max_items})')

    if new_count == 0:
        log.info(f'[page {page_no}] no new jobs, stopping pagination')
        return
    if STATE.saved >= STATE.max_items or page_no >= STATE.max_pages:
        log.info(f'[page {page_no}] limit reached, stopping pagination')
        return

    next_url = urljoin(SEARCH_URL, build_search_url(page_no + 1))
    log.info(f'[page {page_no}] enqueueing next page: {next_url}')
    await context.add_requests([Request.from_url(next_url, user_data={'page': page_no + 1})])
