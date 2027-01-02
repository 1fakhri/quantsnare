"""Is our own internet connection up?

While a round asks miners and providers, a drop of our connection looks like everybody else failing,
and honest miners would score 0 for it. So the connection is checked on its own: every POLL_S, one
free HEAD request to hosts of different operators. Any HTTP answer from any of them, an error status
included, means we are online; MISSES checks in a row without one mean we are not.

Nothing else may count as a sign: miners choose how they answer, and their prompts can make providers
fail. They can't fake a miss by flooding us either: their replies are cut at 10 s, and two misses by
timeout need 2 x CHECK_TIMEOUT_S + POLL_S = 15 s without one answer.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx

from .beacon import CHAIN_HASH
from .openrouter import BASE_URL
from .plan import MODEL
from .untrusted import NO_COMPRESSION, brief, no_cookies

log = logging.getLogger("quantsnare.uplink")

# The providers' own gateway, and two drand relays run by others: one of them being down is not us.
HOSTS = (
    f"{BASE_URL}/models/{MODEL}/endpoints",
    f"https://api.drand.sh/{CHAIN_HASH}/info",
    f"https://api.drand.secureweb3.com:6875/{CHAIN_HASH}/info",
)
CHECK_TIMEOUT_S = 5.0  # for one check, all hosts at once
POLL_S = 5.0  # from the end of one check to the start of the next
MISSES = 2


class Watch:
    """`lost` is set for good once MISSES checks in a row had no answer."""

    def __init__(self, check: Callable[[], Awaitable[bool]]):
        self.lost = asyncio.Event()
        self._check = check
        self._misses = 0
        self._task = asyncio.create_task(self._poll())

    async def _poll(self) -> None:
        while not self.lost.is_set():
            await self._look()
            await asyncio.sleep(POLL_S)

    async def _look(self) -> None:
        if await self._check():
            self._misses = 0
            return
        self._misses += 1
        if self._misses >= MISSES:
            log.error("our own connection is down: %d checks in a row without an answer from any host",
                      self._misses)
            self.lost.set()

    async def stop(self) -> None:
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    async def settle(self) -> bool:
        """At the end of the watched work: was the connection lost? Looks once more, and again after a
        miss, so that a drop in the last seconds is not overlooked. At most 15 s."""
        await self.stop()
        while not self.lost.is_set():
            await self._look()
            if not self._misses:
                break
            if not self.lost.is_set():
                await asyncio.sleep(POLL_S)
        return self.lost.is_set()


class Uplink:
    def __init__(self, hosts: tuple[str, ...] = HOSTS, *,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.hosts = hosts
        self._transport = transport

    async def check(self) -> bool:
        """Whether any host answered in time. New connections each time: an old one proves nothing."""
        try:
            async with asyncio.timeout(CHECK_TIMEOUT_S), httpx.AsyncClient(
                    transport=self._transport, cookies=no_cookies(), follow_redirects=False,
                    headers=NO_COMPRESSION, timeout=CHECK_TIMEOUT_S) as http:
                asks = [asyncio.create_task(self._answers(http, url)) for url in self.hosts]
                try:
                    for ask in asyncio.as_completed(asks):
                        if await ask:
                            return True
                finally:
                    for ask in asks:
                        ask.cancel()
                    await asyncio.gather(*asks, return_exceptions=True)
        except Exception as exc:
            log.info("uplink check: no answer (%s)", brief(exc))
        return False

    @staticmethod
    async def _answers(http: httpx.AsyncClient, url: str) -> bool:
        try:
            async with http.stream("HEAD", url):
                return True
        except Exception as exc:
            log.debug("uplink check: no answer from %s (%s)", httpx.URL(url).host, brief(exc))
            return False

    @asynccontextmanager
    async def watch(self) -> AsyncIterator[Watch]:
        """Checks every POLL_S until the block ends, however it ends."""
        watch = Watch(self.check)
        try:
            yield watch
        finally:
            await watch.stop()
