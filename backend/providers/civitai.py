"""
CivitAI provider - fetches Buzz credits via TRPC endpoints.

CivitAI has no public billing API. Internally it uses TRPC (tRPC) for all
data fetching. We attempt to read the user's Buzz balance from the
``buzz.getBuzzAccount`` TRPC endpoint using a session cookie.

One provider, id ``civitai``, reads two sites: civitai.com and civitai.red.
Each site is read with the same tRPC paths and the same session cookie, and
the two readings are stored separately under ``raw_data["sites"]``. Whether
civitai.red serves the same paths and accepts the civitai.com cookie is not
yet verified, so a civitai.red failure only marks that site unavailable.

To get credentials:
1. Log in to civitai.com or civitai.red
2. Open DevTools → Application → Cookies
3. Copy the full Cookie header string (or at minimum the ``__Secure-civitai-token`` cookie)
"""

import asyncio
import logging
import math
import time
import urllib.parse

import httpx

from models.schemas import BalanceSnapshot, ProviderCredentials
from providers.base import BaseProvider

logger = logging.getLogger(__name__)

# Sites read by this provider. The first one is the civitai.com reading that
# older snapshots and the top-level raw_data fields describe.
CIVITAI_SITES = ("civitai.com", "civitai.red")
PRIMARY_SITE = "civitai.com"
COOKIE_NAME = "__Secure-civitai-token"

# CivitAI tRPC requires {"json":{"authed":true}} as input
_AUTHED_INPUT = urllib.parse.quote('{"json":{"authed":true}}')

_COLORS = ("yellow", "blue", "green")


def _is_number(value: object) -> bool:
    """True for a finite int or float. Booleans are not treated as numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def _trpc_json(resp: httpx.Response) -> object:
    """Return ``result.data.json`` from a tRPC response, or None."""
    try:
        data = resp.json()
        return data["result"]["data"]["json"]
    except (ValueError, KeyError, TypeError):
        return None


class CivitAIProvider(BaseProvider):
    """CivitAI Buzz credits provider (session-based), reading civitai.com and civitai.red."""

    provider_id = "civitai"
    provider_name = "CivitAI"
    auth_type = "session_cookie"

    def is_configured(self) -> bool:
        return bool(self.credentials.session_cookie)

    @staticmethod
    def _normalize_cookie(raw: str) -> str:
        """Ensure the cookie string contains the expected cookie name.

        Users may paste just the token value or the full
        ``__Secure-civitai-token=<value>`` string.
        """
        raw = raw.strip()
        if COOKIE_NAME in raw:
            return raw
        return f"{COOKIE_NAME}={raw}"

    @staticmethod
    def _headers(site: str, cookie: str) -> dict:
        return {
            "Cookie": cookie,
            "Accept": "*/*",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
            "Referer": f"https://{site}/user/buzz-dashboard",
            "x-client": "web",
            "x-client-date": str(int(time.time() * 1000)),
        }

    async def _get(
        self, client: httpx.AsyncClient, site: str, procedure: str, headers: dict
    ) -> tuple[httpx.Response | None, str | None]:
        """GET one tRPC procedure on one site. Returns (response, None) or (None, reason)."""
        url = f"https://{site}/api/trpc/{procedure}?input={_AUTHED_INPUT}"
        try:
            return await client.get(url, headers=headers), None
        except httpx.TimeoutException:
            reason = "timeout"
        except httpx.RequestError:
            reason = "network error"
        # Log the site and a fixed reason only: no exception text, no cookie.
        logger.debug(f"[CivitAI] {site} {procedure} failed: {reason}")
        return None, reason

    @staticmethod
    def _attempt_reason(resp: httpx.Response | None, reason: str | None) -> str:
        """Fixed reason for one failed attempt: transport reason, HTTP status, or unexpected shape."""
        if resp is None:
            return reason or "network error"
        if resp.status_code != 200:
            return f"HTTP {resp.status_code}"
        return "unexpected response"

    @staticmethod
    def _breakdown_reading(resp: httpx.Response | None) -> tuple[dict, float] | None:
        """Parse a buzz.getBuzzAccount response. None unless it is 200 with the breakdown shape."""
        if resp is None or resp.status_code != 200:
            return None
        inner = _trpc_json(resp)
        # Shape: {"blue": N, "green": N, "yellow": N}. All three must be
        # finite numbers; a missing color is not filled with 0.
        if not (isinstance(inner, dict) and all(_is_number(inner.get(c)) for c in _COLORS)):
            return None
        yellow, blue, green = (inner[c] for c in _COLORS)
        record = {
            "status": "ok",
            "endpoint": "buzz.getBuzzAccount",
            "yellow": yellow,
            "blue": blue,
            "green": green,
        }
        return record, float(yellow + blue + green)

    @staticmethod
    def _fallback_reading(resp: httpx.Response | None) -> tuple[dict, float] | None:
        """Parse a buzz.getUserAccount response. None unless it is 200 with a non-empty account list."""
        if resp is None or resp.status_code != 200:
            return None
        accounts = _trpc_json(resp)
        # Shape: [{"id": N, "balance": N, "lifetimeBalance": N, "accountType": "yellow"}, ...]
        if not (
            isinstance(accounts, list)
            and accounts
            and all(isinstance(a, dict) for a in accounts)
            and all(_is_number(a.get("balance", 0)) for a in accounts)
            and all(_is_number(a.get("lifetimeBalance", 0)) for a in accounts)
        ):
            return None
        total_buzz = sum(a.get("balance", 0) for a in accounts)
        lifetime = sum(a.get("lifetimeBalance", 0) for a in accounts)
        record = {
            "status": "ok",
            "endpoint": "buzz.getUserAccount",
            "accounts": accounts,
            "lifetime_balance": lifetime,
        }
        return record, float(total_buzz)

    async def _read_site(
        self, client: httpx.AsyncClient, site: str, cookie: str
    ) -> tuple[dict, float | None]:
        """Read one site. Returns (site record, site total) with total None when unavailable."""
        headers = self._headers(site, cookie)
        reasons: list[str] = []

        # Try getBuzzAccount first (has per-type breakdown)
        resp, reason = await self._get(client, site, "buzz.getBuzzAccount", headers)
        reading = self._breakdown_reading(resp)
        if reading is not None:
            return reading
        reasons.append(self._attempt_reason(resp, reason))

        # Fallback: getUserAccount (returns list of accounts)
        resp, reason = await self._get(client, site, "buzz.getUserAccount", headers)
        reading = self._fallback_reading(resp)
        if reading is not None:
            return reading
        reasons.append(self._attempt_reason(resp, reason))

        # Prefer an HTTP status or transport reason over "unexpected response".
        fixed = next((r for r in reasons if r != "unexpected response"), "unexpected response")
        return {"status": "unavailable", "reason": fixed}, None

    async def fetch_balance(self) -> BalanceSnapshot:
        """Fetch Buzz balances from civitai.com and civitai.red, stored separately."""
        if not self.is_configured():
            return self._unconfigured_snapshot()

        cookie = self._normalize_cookie(self.credentials.session_cookie)
        client = await self.get_client()

        results = await asyncio.gather(
            *(self._read_site(client, site, cookie) for site in CIVITAI_SITES)
        )
        sites = {site: record for site, (record, _) in zip(CIVITAI_SITES, results)}
        totals = {site: total for site, (_, total) in zip(CIVITAI_SITES, results)}

        if all(record["status"] == "unavailable" for record in sites.values()):
            return self._error_snapshot(
                "CivitAI has no public billing API. Provide session cookies from "
                "civitai.com or civitai.red DevTools to attempt scraping."
            )

        raw: dict = {"sites": sites}
        remaining: float | None = None
        primary = sites[PRIMARY_SITE]
        if primary["status"] == "ok":
            # Top level stays as written before for the civitai.com reading.
            raw.update({k: v for k, v in primary.items() if k != "status"})
            remaining = totals[PRIMARY_SITE]
        # If civitai.com is unavailable and civitai.red is ok, the top-level
        # civitai.com fields and remaining_credits stay unset. The civitai.red
        # figures are not copied to the top level, and the sites are never added.

        return self._make_snapshot(
            balance_usd=None,
            remaining_credits=remaining,
            currency="buzz",
            raw_data=raw,
        )
