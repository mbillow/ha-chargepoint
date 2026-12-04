"""Tests for the ChargePoint connected-vehicle device tracker."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.helpers import entity_registry as er

from custom_components.chargepoint.const import (
    DATA_COORDINATOR,
    DOMAIN,
    VEHICLE_INTERVAL_DEFAULT,
)

from .conftest import VEHICLE_ID, get_entity_id, make_mock_vehicle

UNIQUE_ID = f"vehicle_{VEHICLE_ID}_location"


async def _setup_with_tracker_enabled(hass, config_entry, mock_client):
    """Set up the integration with the location tracker enabled in the registry."""
    config_entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "device_tracker",
        DOMAIN,
        UNIQUE_ID,
        config_entry=config_entry,
        disabled_by=None,
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()


async def test_no_tracker_without_vehicles(hass, setup_integration):
    assert get_entity_id(hass, "device_tracker", UNIQUE_ID) is None


async def test_tracker_disabled_by_default(hass, setup_integration_with_vehicle):
    entity_id = get_entity_id(hass, "device_tracker", UNIQUE_ID)
    assert entity_id is not None
    entry = er.async_get(hass).async_get(entity_id)
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None


async def test_tracker_reports_location_when_enabled(
    hass, config_entry, mock_client_with_vehicle
):
    await _setup_with_tracker_enabled(hass, config_entry, mock_client_with_vehicle)

    state = hass.states.get(get_entity_id(hass, "device_tracker", UNIQUE_ID))
    assert state is not None
    assert state.state == "not_home"
    assert state.attributes["latitude"] == 12.5
    assert state.attributes["longitude"] == -45.25
    assert state.attributes["source_type"] == "gps"


async def test_tracker_unavailable_without_location(
    hass, config_entry, mock_client_with_vehicle, freezer
):
    await _setup_with_tracker_enabled(hass, config_entry, mock_client_with_vehicle)
    coordinator = hass.data[DOMAIN][config_entry.entry_id][DATA_COORDINATOR]

    vehicle = make_mock_vehicle()
    vehicle.vehicle_state.location = None
    mock_client_with_vehicle.get_vehicles = AsyncMock(return_value=[vehicle])
    freezer.tick(timedelta(seconds=VEHICLE_INTERVAL_DEFAULT + 1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "device_tracker", UNIQUE_ID)
    assert hass.states.get(entity_id).state == "unavailable"
