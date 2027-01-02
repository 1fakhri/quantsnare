"""Can we reach anybody, and can we reach OpenRouter?

While a round asks miners and providers, a drop of our connection looks like everybody else failing,
and so does an outage of OpenRouter, which every paid call goes through. Honest miners would score 0 for
either. So both are checked on their own, with free GET requests to OpenRouter's registry and to hosts
of other operators, POLL_S apart:
- any HTTP answer from any host, an error status included, means we are online;
- an answer from OpenRouter below 500 means OpenRouter is up. This counts only while paid calls are made. A
  5xx is a miss: its CDN answers 5xx for a dead backend, which is what most outages look like. A 4xx is
  not: that is a refusal by a service that is up, and a 429 could follow from our own volume.
MISSES misses in a row mean an outage.

Nothing else may count as a sign: miners choose how they answer, and their prompts can make provider calls
fail. These requests carry no key and nothing of a miner's, so miners can't choose their answers. Nor can
their replies flood us for long enough: they are cut at 10 s, and two misses by timeout need
2 x CHECK_TIMEOUT_S + POLL_S = 15 s without one answer. Known gap: what we send. With over a hundred
copies of one maximal suite, our own /responses uploads could fill a slow uplink that long.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from .beacon import CHAIN_HASH
from .openrouter import BASE_URL
from .plan import MODEL
from .untrusted import NO_COMPRESSION, brief, no_cookies

log = logging.getLogger("quantsnare.uplink")

# OpenRouter first, then two drand relays run by others: one of those being down means nothing.
HOSTS = (
    f"{BASE_URL}/models/{MODEL}/endpoints",
    f"https://api.drand.sh/{CHAIN_HASH}/info",
    f"https://api.drand.secureweb3.com:6875/{CHAIN_HASH}/info",
)
CHECK_TIMEOUT_S = 5.0  # for one look, all hosts at once
POLL_S = 5.0  # from the end of one look to the start of the next
MISSES = 2


@dataclass(frozen=True)
class Look:
    online: bool  # some host answered
    provider: bool  # OpenRouter answered, below 500; only meaningful when it was asked for


class Watch:
    """`lost`: we were offline. `provider_lost`: OpenRouter was down during the paid calls. Both stay set.
    `stop` is set with either: make no more paid calls."""

    def __init__(self, look: Callable[..., Coroutine[Any, Any, Look]]):
        self.lost = asyncio.Event()
        self.stop = asyncio.Event()
        self.provider_lost = False
        self._ask = look
        self._paying = False
        self._misses = self._provider_misses = 0
        self._looked_at = 0.0
        self._task = asyncio.create_task(self._poll())

    async def _poll(self) -> None:
        while not self.lost.is_set():
            await self._look()
            await asyncio.sleep(POLL_S)

    async def _look(self) -> None:
        clock = asyncio.get_running_loop().time
        if self._misses or self._provider_misses:  # two misses are never closer than POLL_S
            await asyncio.sleep(max(0.0, self._looked_at + POLL_S - clock()))
        paying = self._paying and not self.provider_lost
        look = await self._ask(provider=paying)
        self._looked_at = clock()
        self._misses = 0 if look.online else self._misses + 1
        if self._misses >= MISSES:
            log.error("our own connection is down: %d checks in a row without an answer from any host",
                      self._misses)
            self.lost.set()
            self.stop.set()
        if paying and self._paying:  # not when the calls ended while we looked
            self._provider_misses = 0 if look.provider else self._provider_misses + 1
            if self._provider_misses >= MISSES and not self.lost.is_set():
                log.error("OpenRouter is down: it failed %d free checks in a row", self._provider_misses)
                self.provider_lost = True
                self.stop.set()

    async def close(self) -> None:
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    def start_paid_calls(self) -> None:
        self._paying, self._provider_misses = True, 0

    async def end_paid_calls(self, *, confirm: bool) -> None:
        """From here on OpenRouter doesn't matter. `confirm` (some calls got no answer): first look once
        more, and again after a miss, because in an outage all remaining calls can fail within a second.
        At most 15 s. Failed calls only ask for this look; they never decide."""
        if confirm:
            await self.close()
            while not self.stop.is_set():
                await self._look()
                if not self._provider_misses:
                    break
        self._paying, self._provider_misses = False, 0
        if confirm:
            self._task = asyncio.create_task(self._poll())

    async def settle(self) -> bool:
        """At the end of the watched work: was our connection lost? Looks once more, and again after a
        miss, so that a drop in the last seconds is not overlooked. At most 15 s."""
        await self.close()
        while not self.lost.is_set():
            await self._look()
            if not self._misses:
                break
        return self.lost.is_set()


class Uplink:
    def __init__(self, hosts: tuple[str, ...] = HOSTS, *,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.hosts = hosts  # the first one is OpenRouter
        self._transport = transport

    async def check(self) -> bool:
        """Whether any host answered in time."""
        return (await self.look()).online

    async def look(self, *, provider: bool = False) -> Look:
        """One request to every host, until one answers; with `provider`, until OpenRouter's result is in
        as well. New connections each time: an old one proves nothing."""
        statuses: dict[str, int] = {}
        try:
            async with asyncio.timeout(CHECK_TIMEOUT_S), httpx.AsyncClient(
                    transport=self._transport, cookies=no_cookies(), follow_redirects=False,
                    headers=NO_COMPRESSION, timeout=CHECK_TIMEOUT_S) as http:
                asks = [asyncio.create_task(self._ask(http, url, statuses)) for url in self.hosts]
                try:
                    for ask in asyncio.as_completed(asks):
                        await ask
                        if statuses and (not provider or asks[0].done()):
                            break
                finally:
                    for ask in asks:
                        ask.cancel()
                    await asyncio.gather(*asks, return_exceptions=True)
        except Exception as exc:
            log.info("uplink check cut short (%s), answers: %d", brief(exc), len(statuses))
        return Look(bool(statuses), statuses.get(self.hosts[0], 599) < 500)

    @staticmethod
    async def _ask(http: httpx.AsyncClient, url: str, statuses: dict[str, int]) -> None:
        try:
            async with http.stream("GET", url) as resp:  # the body is never read
                statuses[url] = resp.status_code
        except Exception as exc:
            log.debug("uplink check: no answer from %s (%s)", httpx.URL(url).host, brief(exc))

    @asynccontextmanager
    async def watch(self) -> AsyncIterator[Watch]:
        """Looks every POLL_S until the block ends, however it ends."""
        watch = Watch(self.look)
        try:
            yield watch
        finally:
            await watch.close()
