"""Tests for ChargePoint sensor entities."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.chargepoint.const import (
    ACCT_CHARGER_STATUS,
    ACCT_HOME_CRGS,
    CONF_USERNAME,
    DATA_COORDINATOR,
    DOMAIN,
    OPTION_VEHICLE_INTERVAL,
    VEHICLE_INTERVAL_DEFAULT,
)

from .conftest import (
    CHARGER_ID,
    COULOMB_TOKEN,
    USER_ID,
    USERNAME,
    VEHICLE_ID,
    get_entity_id,
    make_communication_error,
    make_mock_charger_status,
    make_mock_session,
    make_mock_user_charging_status,
    make_mock_vehicle,
)

# ---------------------------------------------------------------------------
# Account sensors
# ---------------------------------------------------------------------------


async def test_account_balance_state(hass, setup_integration):
    entity_id = get_entity_id(hass, "sensor", f"{USER_ID}_account_balance")
    assert entity_id is not None

    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "10.50"
    assert state.attributes["unit_of_measurement"] == "USD"


# ---------------------------------------------------------------------------
# Charger sensors — idle (no session)
# ---------------------------------------------------------------------------


async def test_charging_status_sensor(hass, setup_integration):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")
    state = hass.states.get(entity_id)
    assert state.state == "Available"


async def test_charging_cable_unplugged(hass, setup_integration):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_plugged_in")
    state = hass.states.get(entity_id)
    assert state.state == "Unplugged"


async def test_charging_cable_plugged_in(hass, config_entry, mock_client):
    mock_client.get_home_charger_status = AsyncMock(
        return_value=make_mock_charger_status(plugged_in=True)
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_plugged_in")
    assert hass.states.get(entity_id).state == "Plugged In"


async def test_network_connected(hass, setup_integration):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_connected")
    assert hass.states.get(entity_id).state == "Connected"


async def test_network_disconnected(hass, config_entry, mock_client):
    mock_client.get_home_charger_status = AsyncMock(
        return_value=make_mock_charger_status(connected=False)
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_connected")
    assert hass.states.get(entity_id).state == "Disconnected"


async def test_charger_state_not_charging(hass, setup_integration):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_charging_state")
    assert hass.states.get(entity_id).state == "Not Charging"


async def test_session_sensors_zero_when_idle(hass, setup_integration):
    """All session sensors report 0 when no session is active."""
    for key in (
        "session_charging_time",
        "session_power_kw",
        "session_energy_kwh",
        "session_miles_added",
        "session_miles_added_per_hour",
    ):
        entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_{key}")
        assert hass.states.get(entity_id).state == "0", f"{key} should be 0 when idle"


async def test_session_cost_zero_when_idle(hass, setup_integration):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_cost")
    assert hass.states.get(entity_id).state == "0.00"


# ---------------------------------------------------------------------------
# Charger sensors — active IN_USE session
# ---------------------------------------------------------------------------


async def test_charger_state_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_charging_state")
    assert hass.states.get(entity_id).state == "In Use"


async def test_charging_time_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_charging_time")
    # 3_600_000 ms / 1000 = 3600 seconds
    assert hass.states.get(entity_id).state == "3600"


async def test_power_output_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_power_kw")
    assert hass.states.get(entity_id).state == "7.2"


async def test_energy_output_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_energy_kwh")
    assert hass.states.get(entity_id).state == "7.2"


async def test_miles_added_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_miles_added")
    assert hass.states.get(entity_id).state == "25.0"


async def test_miles_per_hour_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(
        hass, "sensor", f"{CHARGER_ID}_session_miles_added_per_hour"
    )
    assert hass.states.get(entity_id).state == "25.0"


async def test_charge_cost_active_session(hass, setup_integration_with_session):
    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_session_cost")
    assert hass.states.get(entity_id).state == "1.50"


# ---------------------------------------------------------------------------
# Charger entity availability
# ---------------------------------------------------------------------------


async def test_charger_entity_unavailable_when_status_is_none(
    hass, setup_integration, mock_client
):
    """When charger status fetch fails, charger entities become unavailable."""
    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]

    # Push coordinator data with None status without triggering a re-fetch
    updated_data = {
        **coordinator.data,
        ACCT_HOME_CRGS: {
            CHARGER_ID: {
                **coordinator.data[ACCT_HOME_CRGS][CHARGER_ID],
                ACCT_CHARGER_STATUS: None,
            }
        },
    }
    coordinator.async_set_updated_data(updated_data)
    await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")
    state = hass.states.get(entity_id)
    assert state.state == "unavailable"


async def test_charger_entity_available_after_status_recovers(
    hass, setup_integration, mock_client
):
    """Charger entities recover availability when the API starts responding again."""
    from .conftest import make_mock_charger_status

    coordinator = hass.data[DOMAIN][setup_integration.entry_id][DATA_COORDINATOR]

    # First fail the status fetch
    mock_client.get_home_charger_status = AsyncMock(
        side_effect=make_communication_error()
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")
    assert hass.states.get(entity_id).state == "unavailable"

    # Then recover
    mock_client.get_home_charger_status = AsyncMock(
        return_value=make_mock_charger_status()
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state != "unavailable"


# ---------------------------------------------------------------------------
# Connected-vehicle sensors
# ---------------------------------------------------------------------------

VEHICLE_SENSOR_KEYS = ("battery", "range", "odometer", "charge_limit")
# charge_limit is disabled by default, so it has no state unless enabled.
ENABLED_VEHICLE_SENSOR_KEYS = ("battery", "range", "odometer")


def _vehicle_entity_id(hass, key):
    return get_entity_id(hass, "sensor", f"vehicle_{VEHICLE_ID}_{key}")


async def test_no_vehicle_sensors_without_vehicles(hass, setup_integration):
    for key in VEHICLE_SENSOR_KEYS:
        assert _vehicle_entity_id(hass, key) is None


async def test_no_vehicle_sensors_for_unlinked_vehicle(hass, config_entry, mock_client):
    """A vehicle that is only registered, not linked in the app, has no live state."""
    mock_client.get_vehicles = AsyncMock(return_value=[make_mock_vehicle(linked=False)])
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    for key in VEHICLE_SENSOR_KEYS:
        assert _vehicle_entity_id(hass, key) is None


async def test_vehicle_sensor_states(hass, setup_integration_with_vehicle):
    battery = hass.states.get(_vehicle_entity_id(hass, "battery"))
    assert battery.state == "57.0"
    assert battery.attributes["unit_of_measurement"] == "%"
    assert battery.attributes["device_class"] == "battery"

    # The test instance uses the metric unit system, so km is not converted.
    range_ = hass.states.get(_vehicle_entity_id(hass, "range"))
    assert range_.state == "185.0"
    assert range_.attributes["unit_of_measurement"] == "km"

    odometer = hass.states.get(_vehicle_entity_id(hass, "odometer"))
    assert odometer.state == "129634.0"
    assert odometer.attributes["unit_of_measurement"] == "km"
    assert odometer.attributes["state_class"] == "total_increasing"


async def test_charge_limit_sensor_disabled_by_default(
    hass, setup_integration_with_vehicle
):
    entity_id = _vehicle_entity_id(hass, "charge_limit")
    assert entity_id is not None
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None


async def test_charge_limit_sensor_when_enabled(
    hass, config_entry, mock_client_with_vehicle
):
    config_entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"vehicle_{VEHICLE_ID}_charge_limit",
        config_entry=config_entry,
        disabled_by=None,
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client_with_vehicle,
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert hass.states.get(_vehicle_entity_id(hass, "charge_limit")).state == "100.0"


async def test_vehicle_device_uses_nickname(hass, setup_integration_with_vehicle):
    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"vehicle_{VEHICLE_ID}")}
    )
    assert device is not None
    assert device.name == "Testmobile"
    assert device.manufacturer == "Pytest"
    assert device.model == "2021 Test"


async def test_vehicle_device_falls_back_to_make_and_model(
    hass, config_entry, mock_client
):
    mock_client.get_vehicles = AsyncMock(return_value=[make_mock_vehicle(nickname="")])
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    device = dr.async_get(hass).async_get_device(
        identifiers={(DOMAIN, f"vehicle_{VEHICLE_ID}")}
    )
    assert device is not None
    assert device.name == "Pytest Test"


async def test_vehicle_sensor_unknown_when_value_missing(
    hass, config_entry, mock_client
):
    """A value the connected-car link does not report shows as unknown."""
    vehicle = make_mock_vehicle()
    vehicle.vehicle_state.range_km = None
    mock_client.get_vehicles = AsyncMock(return_value=[vehicle])
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    assert hass.states.get(_vehicle_entity_id(hass, "range")).state == "unknown"
    assert hass.states.get(_vehicle_entity_id(hass, "battery")).state == "57.0"


async def test_vehicle_refresh_is_throttled(
    hass, setup_integration_with_vehicle, mock_client_with_vehicle, freezer
):
    """Without a charging change, vehicles are fetched once per interval."""
    coordinator = hass.data[DOMAIN][setup_integration_with_vehicle.entry_id][
        DATA_COORDINATOR
    ]
    assert mock_client_with_vehicle.get_vehicles.await_count == 1

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert mock_client_with_vehicle.get_vehicles.await_count == 1
    assert hass.states.get(_vehicle_entity_id(hass, "battery")).state == "57.0"

    updated = make_mock_vehicle()
    updated.vehicle_state.state_of_charge = 80.0
    mock_client_with_vehicle.get_vehicles = AsyncMock(return_value=[updated])
    freezer.tick(timedelta(seconds=VEHICLE_INTERVAL_DEFAULT + 1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert mock_client_with_vehicle.get_vehicles.await_count == 1
    assert hass.states.get(_vehicle_entity_id(hass, "battery")).state == "80.0"


async def test_vehicle_state_retained_when_fetch_fails(
    hass, setup_integration_with_vehicle, mock_client_with_vehicle, freezer
):
    """A failed vehicle request keeps the last values and leaves chargers alone."""
    coordinator = hass.data[DOMAIN][setup_integration_with_vehicle.entry_id][
        DATA_COORDINATOR
    ]
    mock_client_with_vehicle.get_vehicles = AsyncMock(
        side_effect=make_communication_error()
    )
    freezer.tick(timedelta(seconds=VEHICLE_INTERVAL_DEFAULT + 1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.last_update_success is True
    assert hass.states.get(_vehicle_entity_id(hass, "battery")).state == "57.0"
    charger_entity_id = get_entity_id(hass, "sensor", f"{CHARGER_ID}_charging_status")
    assert hass.states.get(charger_entity_id).state == "Available"

    # The failed request is retried on the next update, not a full interval later.
    mock_client_with_vehicle.get_vehicles = AsyncMock(
        return_value=[make_mock_vehicle()]
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert mock_client_with_vehicle.get_vehicles.await_count == 1


async def test_vehicle_sensors_unavailable_when_link_is_removed(
    hass, setup_integration_with_vehicle, mock_client_with_vehicle, freezer
):
    coordinator = hass.data[DOMAIN][setup_integration_with_vehicle.entry_id][
        DATA_COORDINATOR
    ]
    mock_client_with_vehicle.get_vehicles = AsyncMock(
        return_value=[make_mock_vehicle(linked=False)]
    )
    freezer.tick(timedelta(seconds=VEHICLE_INTERVAL_DEFAULT + 1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    for key in ENABLED_VEHICLE_SENSOR_KEYS:
        assert hass.states.get(_vehicle_entity_id(hass, key)).state == "unavailable"


async def _setup_with_vehicle_interval(hass, mock_client, interval):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, "access_token": COULOMB_TOKEN},
        options={OPTION_VEHICLE_INTERVAL: interval},
        entry_id="test_chargepoint_vehicle_interval",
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
    return entry


async def test_vehicle_interval_option_is_used(hass, mock_client_with_vehicle, freezer):
    entry = await _setup_with_vehicle_interval(hass, mock_client_with_vehicle, 900)
    coordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
    assert mock_client_with_vehicle.get_vehicles.await_count == 1

    freezer.tick(timedelta(seconds=600))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert mock_client_with_vehicle.get_vehicles.await_count == 1

    freezer.tick(timedelta(seconds=301))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert mock_client_with_vehicle.get_vehicles.await_count == 2


async def test_invalid_vehicle_interval_falls_back_to_default(
    hass, mock_client_with_vehicle, freezer
):
    entry = await _setup_with_vehicle_interval(hass, mock_client_with_vehicle, 5)
    coordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]

    freezer.tick(timedelta(seconds=VEHICLE_INTERVAL_DEFAULT - 60))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert mock_client_with_vehicle.get_vehicles.await_count == 1


async def test_vehicle_interval_off_skips_vehicles(
    hass, mock_client_with_vehicle, freezer
):
    entry = await _setup_with_vehicle_interval(hass, mock_client_with_vehicle, 0)
    coordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]

    freezer.tick(timedelta(hours=3))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_client_with_vehicle.get_vehicles.assert_not_awaited()
    for key in VEHICLE_SENSOR_KEYS:
        assert _vehicle_entity_id(hass, key) is None


async def test_vehicle_refreshed_when_charging_session_changes(
    hass, setup_integration_with_vehicle, mock_client_with_vehicle
):
    """A session starting, changing state or ending refreshes vehicles at once."""
    client = mock_client_with_vehicle
    coordinator = hass.data[DOMAIN][setup_integration_with_vehicle.entry_id][
        DATA_COORDINATOR
    ]
    assert client.get_vehicles.await_count == 1

    # Session starts.
    session = make_mock_session(state="IN_USE")
    client.get_user_charging_status = AsyncMock(
        return_value=make_mock_user_charging_status()
    )
    client.get_charging_session = AsyncMock(return_value=session)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert client.get_vehicles.await_count == 2

    # Same session, same state: no extra request.
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert client.get_vehicles.await_count == 2

    # Charging finishes while the session is still open.
    client.get_charging_session = AsyncMock(
        return_value=make_mock_session(state="FULLY_CHARGED")
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert client.get_vehicles.await_count == 3

    # Session ends.
    client.get_user_charging_status = AsyncMock(return_value=None)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert client.get_vehicles.await_count == 4
