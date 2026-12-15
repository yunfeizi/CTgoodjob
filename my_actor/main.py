"""Entry point of the CTgoodjobs (https://www.ctgoodjobs.hk/) job search Actor."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from apify import Actor, Event
from crawlee import Request
from crawlee.crawlers import PlaywrightCrawler

from . import routes
from .routes import router


async def main() -> None:
    """Search jobs on ctgoodjobs.hk according to the Actor input."""
    async with Actor:

        async def on_aborting() -> None:
            # Give Crawlee/SDK a moment to persist state, then exit quickly.
            await asyncio.sleep(1)
            await Actor.exit()

        Actor.on(Event.ABORTING, on_aborting)

        actor_input = await Actor.get_input() or {}
        Actor.log.info(f'Actor input: {actor_input}')

        state = routes.STATE
        state.keyword = str(actor_input.get('keyword') or '').strip()
        state.salary_from = actor_input.get('salary_from') or None
        state.salary_to = actor_input.get('salary_to') or None
        state.max_items = int(actor_input.get('max_items', 50))
        state.max_pages = int(actor_input.get('max_pages', 3))
        state.debug = bool(actor_input.get('debug', True))

        proxy_input = actor_input.get('proxy_configuration')
        proxy_configuration = None
        if proxy_input:
            proxy_configuration = await Actor.create_proxy_configuration(actor_proxy_input=proxy_input)
        Actor.log.info(f'Proxy: {"enabled" if proxy_configuration else "disabled"}')

        crawler = PlaywrightCrawler(
            request_handler=router,
            proxy_configuration=proxy_configuration,
            max_requests_per_crawl=state.max_pages,
            max_request_retries=2,
            headless=True,
            browser_type='chromium',
            request_handler_timeout=timedelta(seconds=180),
        )

        start_url = routes.build_search_url(1)
        Actor.log.info(f'Start URL: {start_url}')
        await crawler.run([Request.from_url(start_url, user_data={'page': 1})])

        Actor.log.info(f'Finished. Saved {state.saved} jobs.')
        await Actor.set_value('RUN_SUMMARY', {'keyword': state.keyword, 'saved': state.saved})
