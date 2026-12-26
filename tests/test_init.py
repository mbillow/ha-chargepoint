"""Tests for ChargePoint integration setup and coordinator."""

from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_PASSWORD
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.chargepoint.const import (
    CONF_USERNAME,
    DOMAIN,
    OPTION_PUBLIC_CHARGERS,
    USER_AGENT,
)

from .conftest import (
    CHARGER_ID,
    COULOMB_TOKEN,
    PUBLIC_STATION_ID,
    USERNAME,
    get_entity_id,
    make_charging_status_validation_error,
    make_communication_error,
    make_datadome_captcha,
    make_invalid_session,
    make_mock_client,
    make_mock_station_info,
)

# ---------------------------------------------------------------------------
# async_setup_entry
# ---------------------------------------------------------------------------


async def test_setup_entry_success(hass, setup_integration, config_entry):
    assert config_entry.state == ConfigEntryState.LOADED


async def test_setup_entry_passes_integration_user_agent(
    hass, config_entry, mock_client
):
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ) as mock_create:
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_create.await_args is not None
    assert mock_create.await_args.kwargs["user_agent"] == USER_AGENT
    assert USER_AGENT.startswith("ha-chargepoint/")


async def test_setup_entry_datadome_captcha_fails_auth(hass, config_entry):
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        side_effect=make_datadome_captcha(),
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state == ConfigEntryState.SETUP_ERROR


async def test_setup_entry_invalid_session_fails_auth(hass, config_entry):
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        side_effect=make_invalid_session(),
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state == ConfigEntryState.SETUP_ERROR


async def test_setup_entry_communication_error_not_ready(hass, config_entry):
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        side_effect=make_communication_error(),
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state == ConfigEntryState.SETUP_RETRY


# ---------------------------------------------------------------------------
# Coordinator data fetching
# ---------------------------------------------------------------------------


async def test_coordinator_fetches_all_data(hass, setup_integration, mock_client):
    from custom_components.chargepoint.const import (
        ACCT_CHARGER_CONFIG,
        ACCT_CHARGER_STATUS,
        ACCT_CHARGER_TECH_INFO,
        ACCT_HOME_CRGS,
        ACCT_INFO,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    data = coordinator.data

    assert data[ACCT_INFO] is not None
    assert CHARGER_ID in data[ACCT_HOME_CRGS]

    charger_data = data[ACCT_HOME_CRGS][CHARGER_ID]
    assert charger_data[ACCT_CHARGER_STATUS] is not None
    assert charger_data[ACCT_CHARGER_TECH_INFO] is not None
    assert charger_data[ACCT_CHARGER_CONFIG] is not None


async def test_coordinator_fetches_active_session(
    hass, setup_integration_with_session, mock_client_with_session
):
    from custom_components.chargepoint.const import ACCT_SESSION, DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration_with_session.entry_id][
        DATA_COORDINATOR
    ]
    assert coordinator.data[ACCT_SESSION] is not None
    assert coordinator.data[ACCT_SESSION].session_id == 99999


async def test_coordinator_no_session_when_not_charging(hass, setup_integration):
    from custom_components.chargepoint.const import ACCT_SESSION, DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    assert coordinator.data[ACCT_SESSION] is None


async def test_coordinator_invalid_session_raises_auth_failed(
    hass, setup_integration, mock_client
):
    from custom_components.chargepoint.const import DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_account = AsyncMock(side_effect=make_invalid_session())

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_coordinator_datadome_captcha_raises_auth_failed(
    hass, setup_integration, mock_client
):
    from custom_components.chargepoint.const import DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_account = AsyncMock(side_effect=make_datadome_captcha())

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_coordinator_communication_error_raises_update_failed(
    hass, setup_integration, mock_client
):
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.chargepoint.const import DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_account = AsyncMock(side_effect=make_communication_error())

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_coordinator_runtime_error_recovers_automatically(
    hass, setup_integration, mock_client
):
    """When the session cookie expires (RuntimeError), the coordinator re-logs in and retries."""
    from custom_components.chargepoint.const import DATA_CLIENT, DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]

    # First call raises RuntimeError (session cookie expired); subsequent calls succeed.
    mock_client.get_account = AsyncMock(
        side_effect=[
            RuntimeError("Must login to use ChargePoint API"),
        ]
    )

    new_client = make_mock_client()
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=new_client,
    ):
        data = await coordinator._async_update_data()

    assert data is not None
    assert hass.data[DOMAIN][setup_integration.entry_id][DATA_CLIENT] is new_client
    mock_client.close.assert_awaited_once()


async def test_coordinator_runtime_error_relogin_invalid_session_raises_auth_failed(
    hass, setup_integration, mock_client
):
    """When re-login after session expiry fails with InvalidSession, ConfigEntryAuthFailed is raised."""
    from custom_components.chargepoint.const import DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_account = AsyncMock(
        side_effect=RuntimeError("Must login to use ChargePoint API")
    )

    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        side_effect=make_invalid_session(),
    ):
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()


async def test_coordinator_runtime_error_relogin_communication_error_raises_update_failed(
    hass, setup_integration, mock_client
):
    """When re-login after session expiry fails with a network error, UpdateFailed is raised."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.chargepoint.const import DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_account = AsyncMock(
        side_effect=RuntimeError("Must login to use ChargePoint API")
    )

    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        side_effect=make_communication_error(),
    ):
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()


async def test_coordinator_charger_schedule_error_does_not_fail_update(
    hass, setup_integration, mock_client
):
    """A 500 from get_home_charger_schedule should not crash the coordinator update."""
    from custom_components.chargepoint.const import (
        ACCT_CHARGER_SCHEDULE,
        ACCT_CHARGER_STATUS,
        ACCT_HOME_CRGS,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_home_charger_schedule = AsyncMock(
        side_effect=make_communication_error()
    )

    data = await coordinator._async_update_data()

    assert CHARGER_ID in data[ACCT_HOME_CRGS]
    assert data[ACCT_HOME_CRGS][CHARGER_ID][ACCT_CHARGER_STATUS] is not None
    assert data[ACCT_HOME_CRGS][CHARGER_ID][ACCT_CHARGER_SCHEDULE] is None


async def test_coordinator_charger_config_error_does_not_fail_update(
    hass, setup_integration, mock_client
):
    """A 500 from get_home_charger_config should not crash the coordinator update."""
    from custom_components.chargepoint.const import (
        ACCT_CHARGER_CONFIG,
        ACCT_CHARGER_STATUS,
        ACCT_HOME_CRGS,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_home_charger_config = AsyncMock(
        side_effect=make_communication_error()
    )

    data = await coordinator._async_update_data()

    # Update should succeed and charger status should still be present
    assert CHARGER_ID in data[ACCT_HOME_CRGS]
    assert data[ACCT_HOME_CRGS][CHARGER_ID][ACCT_CHARGER_STATUS] is not None
    # Config should be None since the call failed
    assert data[ACCT_HOME_CRGS][CHARGER_ID][ACCT_CHARGER_CONFIG] is None


async def test_coordinator_charger_status_error_sets_status_none(
    hass, setup_integration, mock_client
):
    """A failed get_home_charger_status stores None so the entity goes unavailable."""
    from custom_components.chargepoint.const import (
        ACCT_CHARGER_STATUS,
        ACCT_HOME_CRGS,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_home_charger_status = AsyncMock(
        side_effect=make_communication_error()
    )

    data = await coordinator._async_update_data()

    assert CHARGER_ID in data[ACCT_HOME_CRGS]
    assert data[ACCT_HOME_CRGS][CHARGER_ID][ACCT_CHARGER_STATUS] is None


async def test_coordinator_charging_status_error_does_not_fail_update(
    hass, setup_integration, mock_client
):
    """A failed get_user_charging_status should not crash the coordinator update."""
    from custom_components.chargepoint.const import (
        ACCT_CRG_STATUS,
        ACCT_HOME_CRGS,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]
    mock_client.get_user_charging_status = AsyncMock(
        side_effect=make_communication_error()
    )

    data = await coordinator._async_update_data()

    # Charging status stays None but home charger data is still populated
    assert data[ACCT_CRG_STATUS] is None
    assert CHARGER_ID in data[ACCT_HOME_CRGS]


async def test_coordinator_session_fetch_error_preserves_previous_session(
    hass, setup_integration_with_session, mock_client_with_session
):
    """A failed get_charging_session preserves last known session data.

    Energy sensors use TOTAL_INCREASING; returning 0 when the API is flaky
    causes HA to reset the running total and double-count on the next
    successful poll.  We must retain the previous session instead.
    """
    from custom_components.chargepoint.const import ACCT_SESSION, DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration_with_session.entry_id][
        DATA_COORDINATOR
    ]
    previous_session = coordinator.data[ACCT_SESSION]
    assert previous_session is not None

    mock_client_with_session.get_charging_session = AsyncMock(
        side_effect=make_communication_error()
    )

    data = await coordinator._async_update_data()

    assert data[ACCT_SESSION] is previous_session


async def test_coordinator_session_validation_error_preserves_previous_session(
    hass, setup_integration_with_session, mock_client_with_session
):
    """A malformed (empty-payload) get_charging_session response preserves last
    known session data instead of crashing the coordinator update.

    ChargePoint's session API intermittently returns an empty body for a
    session_id it just reported as active (a stale / not-yet eventually
    consistent session, typically the morning after a charge ends). Without
    catching this, the ValidationError escapes the coordinator and marks
    every ChargePoint entity unavailable. See mbillow/ha-chargepoint#98.
    """
    from custom_components.chargepoint.const import ACCT_SESSION, DATA_COORDINATOR

    coordinator = hass.data[DOMAIN][setup_integration_with_session.entry_id][
        DATA_COORDINATOR
    ]
    previous_session = coordinator.data[ACCT_SESSION]
    assert previous_session is not None

    mock_client_with_session.get_charging_session = AsyncMock(
        side_effect=make_charging_status_validation_error()
    )

    data = await coordinator._async_update_data()

    assert data[ACCT_SESSION] is previous_session


async def test_coordinator_charging_status_validation_error_preserves_previous_session(
    hass, setup_integration_with_session, mock_client_with_session
):
    """Same empty-payload ValidationError from get_user_charging_status preserves
    both status and session from the previous successful update."""
    from custom_components.chargepoint.const import (
        ACCT_CRG_STATUS,
        ACCT_SESSION,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration_with_session.entry_id][
        DATA_COORDINATOR
    ]
    previous_session = coordinator.data[ACCT_SESSION]
    previous_status = coordinator.data[ACCT_CRG_STATUS]
    assert previous_session is not None

    mock_client_with_session.get_user_charging_status = AsyncMock(
        side_effect=make_charging_status_validation_error()
    )

    data = await coordinator._async_update_data()

    assert data[ACCT_SESSION] is previous_session
    assert data[ACCT_CRG_STATUS] is previous_status


async def test_coordinator_charging_status_error_preserves_previous_session(
    hass, setup_integration_with_session, mock_client_with_session
):
    """A failed get_user_charging_status preserves last known session data.

    Same TOTAL_INCREASING double-count risk as above — preserve both status
    and session from the previous successful update when the status call fails.
    """
    from custom_components.chargepoint.const import (
        ACCT_CRG_STATUS,
        ACCT_SESSION,
        DATA_COORDINATOR,
    )

    coordinator = hass.data[DOMAIN][setup_integration_with_session.entry_id][
        DATA_COORDINATOR
    ]
    previous_session = coordinator.data[ACCT_SESSION]
    previous_status = coordinator.data[ACCT_CRG_STATUS]
    assert previous_session is not None

    mock_client_with_session.get_user_charging_status = AsyncMock(
        side_effect=make_communication_error()
    )

    data = await coordinator._async_update_data()

    assert data[ACCT_SESSION] is previous_session
    assert data[ACCT_CRG_STATUS] is previous_status


# ---------------------------------------------------------------------------
# async_unload_entry
# ---------------------------------------------------------------------------


async def test_unload_entry_calls_client_close(hass, setup_integration, mock_client):
    await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()

    assert setup_integration.state == ConfigEntryState.NOT_LOADED
    mock_client.close.assert_awaited_once()


# ---------------------------------------------------------------------------
# Legacy entity cleanup
# ---------------------------------------------------------------------------


async def test_old_switch_entity_removed_on_setup(hass, config_entry, mock_client):
    """The legacy charging_session switch is removed from the entity registry on setup."""
    entity_registry = er.async_get(hass)
    # Pre-populate the old switch entity as it would exist in an existing installation
    entity_registry.async_get_or_create(
        "switch", DOMAIN, f"{CHARGER_ID}_charging_session"
    )
    assert (
        entity_registry.async_get_entity_id(
            "switch", DOMAIN, f"{CHARGER_ID}_charging_session"
        )
        is not None
    )

    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert (
        entity_registry.async_get_entity_id(
            "switch", DOMAIN, f"{CHARGER_ID}_charging_session"
        )
        is None
    )


async def test_old_switch_cleanup_is_idempotent(
    hass, setup_integration, config_entry, mock_client
):
    """Running setup again when the old entity is already gone does not error."""
    entity_registry = er.async_get(hass)
    assert (
        entity_registry.async_get_entity_id(
            "switch", DOMAIN, f"{CHARGER_ID}_charging_session"
        )
        is None
    )

    # Reload should succeed cleanly
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state == ConfigEntryState.LOADED


# ---------------------------------------------------------------------------
# name2 back-fill
# ---------------------------------------------------------------------------


async def test_setup_backfills_name2_from_station_info(hass, mock_client):
    """On startup, name2 is populated from StationInfo.name when the key is absent."""
    info = make_mock_station_info()
    info.name = ["Station Name", "Port A"]
    mock_client.get_station = AsyncMock(return_value=info)

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_ACCESS_TOKEN: COULOMB_TOKEN},
        options={
            OPTION_PUBLIC_CHARGERS: [
                {
                    "id": PUBLIC_STATION_ID,
                    "name": "Station Name",
                    "address": "123 Test St, Testville",
                }
            ]
        },
        entry_id="test_backfill_entry",
        version=1,
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    chargers = entry.options[OPTION_PUBLIC_CHARGERS]
    assert chargers[0]["name2"] == "Port A"


async def test_setup_does_not_update_when_name2_already_set(hass, mock_client):
    """name2 is not overwritten when it is already populated."""
    info = make_mock_station_info()
    info.name = ["Station Name", "Port B"]
    mock_client.get_station = AsyncMock(return_value=info)

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_ACCESS_TOKEN: COULOMB_TOKEN},
        options={
            OPTION_PUBLIC_CHARGERS: [
                {
                    "id": PUBLIC_STATION_ID,
                    "name": "Station Name",
                    "name2": "Port A",
                    "address": "123 Test St, Testville",
                }
            ]
        },
        entry_id="test_no_overwrite_entry",
        version=1,
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    chargers = entry.options[OPTION_PUBLIC_CHARGERS]
    assert chargers[0]["name2"] == "Port A"


# ---------------------------------------------------------------------------
# v0 → v1 migration
# ---------------------------------------------------------------------------


async def test_password_scrubbed_from_config_entry_on_setup(hass, mock_client):
    """Existing entries that stored a password should have it removed on first load."""
    legacy_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_USERNAME: USERNAME,
            CONF_ACCESS_TOKEN: COULOMB_TOKEN,
            CONF_PASSWORD: "hunter2",
        },
        entry_id="test_chargepoint_entry",
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        legacy_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(legacy_entry.entry_id)
        await hass.async_block_till_done()

    assert CONF_PASSWORD not in legacy_entry.data
    assert legacy_entry.data[CONF_ACCESS_TOKEN] == COULOMB_TOKEN
    assert legacy_entry.data[CONF_USERNAME] == USERNAME


@pytest.mark.parametrize("error", [ClientConnectionError("offline"), TimeoutError()])
async def test_setup_retries_without_internet(hass, config_entry, error):
    """An outage at startup must be retried, not need a manual reload."""
    config_entry.add_to_hass(hass)
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        side_effect=error,
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_retries_when_charger_status_is_missing(
    hass, config_entry, mock_client
):
    """Entities can't be created without a status, so setup must be retried."""
    mock_client.get_home_charger_status.side_effect = make_communication_error()
    config_entry.add_to_hass(hass)
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        assert config_entry.state is ConfigEntryState.SETUP_RETRY

        mock_client.get_home_charger_status.side_effect = None
        await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")


async def test_setup_works_without_technical_info(hass, config_entry, mock_client):
    mock_client.get_home_charger_technical_info.side_effect = make_communication_error()
    config_entry.add_to_hass(hass)
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")
    assert hass.states.get(entity_id).state == "Available"


@pytest.mark.parametrize(
    "error", [TimeoutError(), make_charging_status_validation_error()]
)
async def test_failed_optional_read_keeps_other_readings(
    hass, setup_integration, mock_client, error
):
    """Losing the schedule must not make the whole charger unavailable."""
    mock_client.get_home_charger_schedule.side_effect = error
    coordinator = hass.data[DOMAIN][setup_integration.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")
    assert hass.states.get(entity_id).state == "Available"


async def test_charger_missing_from_one_reply(hass, setup_integration, mock_client):
    """All entities go unavailable, and come back with the charger."""
    coordinator = hass.data[DOMAIN][setup_integration.entry_id]["coordinator"]
    entity_id = get_entity_id(hass, "number", f"{CHARGER_ID}_led_brightness")

    mock_client.get_home_chargers.return_value = []
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unavailable"

    mock_client.get_home_chargers.return_value = [CHARGER_ID]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert float(hass.states.get(entity_id).state) == 3


async def test_tracked_station_is_kept_when_it_cannot_be_fetched(
    hass, setup_integration_with_public_station, mock_client_with_public_station
):
    """A failed read at startup must not delete a station the user still tracks."""
    entry = setup_integration_with_public_station
    registry = er.async_get(hass)
    before = {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    mock_client_with_public_station.get_station.side_effect = make_communication_error()
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client_with_public_station,
    ):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    after = {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert after == before
