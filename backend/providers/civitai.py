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
from typing import TypeGuard

import httpx

from models.schemas import BalanceSnapshot
from providers.base import BaseProvider

logger = logging.getLogger(__name__)

# Sites read by this provider. The first one is the civitai.com reading that
# older snapshots and the top-level raw_data fields describe.
# Same site ids, in the same order, as SITE_KEYS in
# frontend/src/utils/civitaiDisplay.ts.
CIVITAI_SITES = ("civitai.com", "civitai.red")
PRIMARY_SITE = "civitai.com"
COOKIE_NAME = "__Secure-civitai-token"

# CivitAI tRPC requires {"json":{"authed":true}} as input
_AUTHED_INPUT = urllib.parse.quote('{"json":{"authed":true}}')

_COLORS = ("yellow", "blue", "green")


def _is_number(value: object) -> TypeGuard[int | float]:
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


def _normalize_cookie(raw: str) -> str:
    """Ensure the cookie string contains the expected cookie name.

    Users may paste just the token value or the full
    ``__Secure-civitai-token=<value>`` string.
    """
    raw = raw.strip()
    if COOKIE_NAME in raw:
        return raw
    return f"{COOKIE_NAME}={raw}"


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


def _attempt_reason(resp: httpx.Response | None, reason: str | None) -> str:
    """Fixed reason for one failed attempt.

    The transport reason, the HTTP status, or unexpected shape.
    """
    if resp is None:
        return reason or "network error"
    if resp.status_code != 200:
        return f"HTTP {resp.status_code}"
    return "unexpected response"


def _breakdown_reading(resp: httpx.Response | None) -> tuple[dict, float] | None:
    """Parse a buzz.getBuzzAccount response.

    None unless it is 200 and the payload is a dict with at least one of yellow,
    blue, and green a finite number. A color that is absent, or present but not a
    finite number, is stored as null and left out of the site total.
    """
    if resp is None or resp.status_code != 200:
        return None
    inner = _trpc_json(resp)
    if not isinstance(inner, dict):
        return None
    colors = {c: inner.get(c) for c in _COLORS}
    finite = [v for v in colors.values() if _is_number(v)]
    if not finite:
        return None
    record: dict = {"status": "ok", "endpoint": "buzz.getBuzzAccount"}
    record.update({c: (v if _is_number(v) else None) for c, v in colors.items()})
    return record, float(sum(finite))


def _fallback_reading(resp: httpx.Response | None) -> tuple[dict, float] | None:
    """Parse a buzz.getUserAccount response.

    None unless it is 200 with a non-empty list of dicts and at least one account
    has a finite balance. The site total sums the finite balances only. A missing
    or non-finite lifetimeBalance counts as 0 in lifetime_balance.
    """
    if resp is None or resp.status_code != 200:
        return None
    accounts = _trpc_json(resp)
    # Shape: [{"id": N, "balance": N, "lifetimeBalance": N, "accountType": "yellow"}, ...]
    if not (isinstance(accounts, list) and accounts and all(isinstance(a, dict) for a in accounts)):
        return None
    balances = [a.get("balance") for a in accounts if _is_number(a.get("balance"))]
    if not balances:
        return None
    lifetime = sum(
        a["lifetimeBalance"] if _is_number(a.get("lifetimeBalance")) else 0 for a in accounts
    )
    record = {
        "status": "ok",
        "endpoint": "buzz.getUserAccount",
        "accounts": accounts,
        "lifetime_balance": lifetime,
    }
    return record, float(sum(balances))


class CivitAIProvider(BaseProvider):
    """CivitAI Buzz credits provider (session-based), reading civitai.com and civitai.red."""

    provider_id = "civitai"
    provider_name = "CivitAI"
    auth_type = "session_cookie"

    def is_configured(self) -> bool:
        return bool(self.credentials.session_cookie)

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

    async def _read_site(
        self, client: httpx.AsyncClient, site: str, cookie: str
    ) -> tuple[dict, float | None]:
        """Read one site. Returns (site record, site total) with total None when unavailable."""
        headers = _headers(site, cookie)
        reasons: list[str] = []

        # Try getBuzzAccount first (has per-type breakdown)
        resp, reason = await self._get(client, site, "buzz.getBuzzAccount", headers)
        reading = _breakdown_reading(resp)
        if reading is not None:
            return reading
        reasons.append(_attempt_reason(resp, reason))

        # Fallback: getUserAccount (returns list of accounts)
        resp, reason = await self._get(client, site, "buzz.getUserAccount", headers)
        reading = _fallback_reading(resp)
        if reading is not None:
            return reading
        reasons.append(_attempt_reason(resp, reason))

        # Prefer an HTTP status or transport reason over "unexpected response".
        fixed = next((r for r in reasons if r != "unexpected response"), "unexpected response")
        return {"status": "unavailable", "reason": fixed}, None

    async def fetch_balance(self) -> BalanceSnapshot:
        """Fetch Buzz balances from civitai.com and civitai.red, stored separately."""
        if not self.is_configured():
            return self._unconfigured_snapshot()

        cookie = _normalize_cookie(self.credentials.session_cookie)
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
