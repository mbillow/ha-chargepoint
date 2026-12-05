"""Device tracker platform for ChargePoint connected vehicles."""

from typing import Optional

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from python_chargepoint.types import VehicleLocation

from . import ChargePointVehicleEntity
from .const import ACCT_VEHICLES, DATA_COORDINATOR, DOMAIN, VEHICLE_ID_PREFIX


class ChargePointVehicleTracker(TrackerEntity, ChargePointVehicleEntity):
    """Last known location of a vehicle linked in the ChargePoint app."""

    _attr_name = "Location"
    _attr_icon = "mdi:car"
    _attr_source_type = SourceType.GPS
    # Location is personal data, so the user opts in by enabling the entity.
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: DataUpdateCoordinator, vehicle_id: int) -> None:
        super().__init__(coordinator, vehicle_id)
        self._attr_unique_id = f"{VEHICLE_ID_PREFIX}{vehicle_id}_location"

    @property
    def _location(self) -> Optional[VehicleLocation]:
        vehicle = self.vehicle
        if vehicle is None or vehicle.vehicle_state is None:
            return None
        return vehicle.vehicle_state.location

    @property
    def available(self) -> bool:
        location = self._location
        return (
            super().available
            and location is not None
            and location.latitude is not None
            and location.longitude is not None
        )

    @property
    def latitude(self) -> Optional[float]:
        location = self._location
        return location.latitude if location else None

    @property
    def longitude(self) -> Optional[float]:
        location = self._location
        return location.longitude if location else None


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the device tracker platform."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id][DATA_COORDINATOR]

    async_add_entities(
        ChargePointVehicleTracker(coordinator, vehicle_id)
        for vehicle_id in coordinator.data.get(ACCT_VEHICLES, {}).keys()
    )
