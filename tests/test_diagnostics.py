"""Tests for ChargePoint diagnostics."""

import asyncio
import json
from datetime import datetime, timezone

from python_chargepoint.session import ChargingSession

from custom_components.chargepoint.const import (
    ACCT_SESSION,
    DATA_COORDINATOR,
    DOMAIN,
)
from custom_components.chargepoint.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import CHARGER_ID


async def test_diagnostics_during_a_session(hass, setup_integration):
    """A real session holds its client, which can't be copied or shared."""
    session = ChargingSession(session_id=1, device_id=CHARGER_ID, energy_kwh=2.5)
    session.start_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session.address = "1 Test St"
    task = asyncio.create_task(asyncio.sleep(0))
    session._client = task  # type: ignore[assignment]  # not copyable, like a client
    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    coordinator.data = {ACCT_SESSION: session}

    result = await async_get_config_entry_diagnostics(hass, setup_integration)
    await task

    assert result["charging_session"]["energy_kwh"] == 2.5
    assert result["charging_session"]["start_time"] == "2026-01-01T00:00:00+00:00"
    assert "_client" not in result["charging_session"]
    json.dumps(result["charging_session"])
    assert "1 Test St" not in str(result)
