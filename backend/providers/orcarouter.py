"""
OrcaRouter provider - fetches the workspace wallet balance.

Endpoint:
  GET https://api.orcarouter.ai/v1/tools/balance
    Requires: Orca API key, sent as ``Authorization: Bearer``.

Field meanings below are from the OrcaRouter "Pricing & billing" docs,
https://docs.orcarouter.ai/agent-infra/tools/pricing-and-billing, read on
2026-12-19. The balance endpoint itself was not called.
    → data.wallet_usd            (USD, workspace wallet balance; can be 0 or negative)
    → data.spendable_usd         (USD a run may take right now)
    → data.agent_month_left_usd  (present only when an agent monthly cap is set)
    → data.run_left_usd          (present only with an X-Orca-Run-Ref header and run budget)

The main balance is ``wallet_usd``. The other figures are kept in ``raw_data``.
"""

import math

import httpx

from models.schemas import BalanceSnapshot
from providers.base import BaseProvider

BALANCE_ENDPOINT = "https://api.orcarouter.ai/v1/tools/balance"

# Extra figures kept in raw_data alongside wallet_usd.
_RAW_FIELDS = ("spendable_usd", "agent_month_left_usd", "run_left_usd")


def _is_number(value: object) -> bool:
    """True for a finite int or float. Booleans are not treated as numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def _parse_balance(resp: httpx.Response) -> tuple[dict | None, str | None]:
    """Validate and parse a 200 balance response.

    Returns (raw_data, None), or (None, error message) when the response is not usable.
    """
    try:
        payload = resp.json()
    except ValueError:
        return None, "OrcaRouter returned an unexpected response"

    if not isinstance(payload, dict):
        return None, "OrcaRouter returned an unexpected response"
    if payload.get("success") is False:
        return None, "OrcaRouter reported an unsuccessful balance response"

    data = payload.get("data")
    if not isinstance(data, dict):
        return None, "OrcaRouter response is missing balance data"

    wallet = data.get("wallet_usd")
    if not _is_number(wallet):
        return None, "OrcaRouter response has no numeric wallet_usd"

    raw: dict = {"wallet_usd": wallet}
    for field in _RAW_FIELDS:
        if field in data:
            raw[field] = data[field]
    return raw, None


class OrcaRouterProvider(BaseProvider):
    """OrcaRouter workspace wallet balance provider."""

    provider_id = "orcarouter"
    provider_name = "OrcaRouter"
    auth_type = "api_key"

    def _api_key(self) -> str:
        """The configured key without surrounding whitespace. No key prefix is required."""
        return (self.credentials.api_key or "").strip()

    def is_configured(self) -> bool:
        return bool(self._api_key())

    async def fetch_balance(self) -> BalanceSnapshot:
        """Fetch the wallet balance from the OrcaRouter tools balance endpoint."""
        if not self.is_configured():
            return self._unconfigured_snapshot()

        client = await self.get_client()
        headers = {
            "Authorization": f"Bearer {self._api_key()}",
            "Accept": "application/json",
        }

        # Error messages name only the failure, never the response body.
        try:
            resp = await client.get(BALANCE_ENDPOINT, headers=headers)
        except httpx.TimeoutException:
            return self._error_snapshot("Timeout while contacting OrcaRouter")
        except httpx.RequestError:
            return self._error_snapshot("Network error while contacting OrcaRouter")

        if resp.status_code in (401, 403):
            return self._error_snapshot(
                f"Invalid or unauthorized OrcaRouter API key (HTTP {resp.status_code})"
            )
        if resp.status_code != 200:
            return self._error_snapshot(f"OrcaRouter returned HTTP {resp.status_code}")

        raw, error = _parse_balance(resp)
        if raw is None:
            return self._error_snapshot(error or "OrcaRouter returned an unexpected response")

        return self._make_snapshot(
            balance_usd=float(raw["wallet_usd"]),
            currency="USD",
            raw_data=raw,
        )
