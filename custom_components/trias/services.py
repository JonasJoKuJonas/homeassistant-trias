"""Services for the Trias integration."""

from __future__ import annotations

from datetime import datetime, timedelta

import probatio

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service, target
from homeassistant.util import dt as dt_util

from .const import DOMAIN, get_entity_unique_id
from .coordinator import TriasDataUpdateCoordinator
from .trias_client.exceptions import (
    ApiError,
    HttpError,
    InvalidApiKey,
    InvalidLocationName,
    InvalidNumberOfResults,
    InvalidRequest,
    InvalidUrl,
)

GET_CONNECTIONS_SCHEMA = cv.make_entity_service_schema(
    {
        probatio.Required("duration"): probatio.All(
            cv.time_period, probatio.Range(min=timedelta(seconds=1))
        ),
        probatio.Optional("start_time"): cv.datetime,
        probatio.Optional("max_results"): cv.positive_int,
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register Trias services."""

    async def async_get_connections(call: ServiceCall) -> ServiceResponse:
        """Return connections for one targeted stop or trip sensor."""
        selected = target.async_extract_referenced_entity_ids(
            hass, target.TargetSelection(call.data)
        )
        entity_ids = selected.referenced | selected.indirectly_referenced
        if len(entity_ids) != 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="one_sensor_required",
            )

        entity_id = entity_ids.pop()
        registry_entry = er.async_get(hass).async_get(entity_id)
        if (
            registry_entry is None
            or registry_entry.domain != "sensor"
            or registry_entry.platform != DOMAIN
            or registry_entry.config_entry_id is None
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_sensor",
            )

        config_entry: ConfigEntry = service.async_get_config_entry(
            hass, DOMAIN, registry_entry.config_entry_id
        )
        coordinator: TriasDataUpdateCoordinator | None = hass.data.get(
            DOMAIN, {}
        ).get(config_entry.entry_id)
        if coordinator is None or coordinator.client is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="sensor_unavailable",
            )

        sensor_id = next(
            (
                sensor_id
                for sensor_id in (*coordinator.stops, *coordinator.trips)
                if registry_entry.unique_id
                == get_entity_unique_id(config_entry.entry_id, sensor_id)
            ),
            None,
        )
        if sensor_id is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_sensor",
            )

        is_stop = sensor_id in coordinator.stops
        if is_stop:
            sensor_data = coordinator.stops[sensor_id]
            stop_options = coordinator.stop_list.get(sensor_id, {})
            default_limit = (
                stop_options.get("departure_limit", coordinator.departure_limit)
                if isinstance(stop_options, dict)
                else coordinator.departure_limit
            )
        else:
            sensor_data = coordinator.trips[sensor_id]
            default_limit = (
                sensor_data["api_limit"]
                if sensor_data.get("max_interchanges") is not None
                else sensor_data["display_limit"]
            )

        start_time: datetime = call.data.get("start_time", dt_util.now())
        # HA interprets a naive datetime using its configured local time zone.
        start_time = dt_util.as_local(start_time)
        end_time = start_time + call.data["duration"]
        requested_limit = call.data.get("max_results")
        number_results = (
            int(default_limit) if requested_limit is None else requested_limit
        )
        result_limit = requested_limit
        if result_limit is None:
            result_limit = (
                number_results
                if is_stop
                else int(sensor_data["display_limit"])
            )

        try:
            if is_stop:
                results = await coordinator.client.async_get_departures(
                    sensor_id, number_results, dt=start_time
                )
                connections = [
                    _stop_connection(departure)
                    for departure in results
                    if _within_window(
                        departure.get("EstimatedTime")
                        or departure.get("TimetabledTime"),
                        start_time,
                        end_time,
                    )
                ]
            else:
                results = await coordinator.client.async_get_trip(
                    sensor_data["from"],
                    sensor_data["to"],
                    number_results,
                    dt=start_time,
                )
                max_interchanges = sensor_data.get("max_interchanges")
                if max_interchanges is not None:
                    results = [
                        trip
                        for trip in results
                        if trip["Interchanges"] <= max_interchanges
                    ]
                connections = [
                    _trip_connection(trip, sensor_data["attrs"].get("to"))
                    for trip in results
                    if _within_window(
                        trip.get("StartEstimatedTime") or trip.get("StartTime"),
                        start_time,
                        end_time,
                    )
                ]
            connections = connections[:result_limit]
        except (
            ApiError,
            HttpError,
            InvalidApiKey,
            InvalidLocationName,
            InvalidNumberOfResults,
            InvalidRequest,
            InvalidUrl,
        ) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="api_error",
                translation_placeholders={"error": str(err)},
            ) from err

        return {
            "entity_id": entity_id,
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "connections": connections,
        }

    hass.services.async_register(
        DOMAIN,
        "get_connections",
        async_get_connections,
        schema=GET_CONNECTIONS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


def _within_window(
    connection_time: datetime | None, start_time: datetime, end_time: datetime
) -> bool:
    """Check whether a connection starts inside the requested time window."""
    return (
        connection_time is not None
        and start_time <= connection_time <= end_time
    )


def _stop_connection(departure: dict) -> dict:
    """Return a JSON-serializable departure response."""
    return {
        "departure_time": _as_iso(departure.get("EstimatedTime"))
        or _as_iso(departure.get("TimetabledTime")),
        "scheduled_departure_time": _as_iso(departure.get("TimetabledTime")),
        "estimated_departure_time": _as_iso(departure.get("EstimatedTime")),
        "mode": departure.get("mode"),
        "line": departure.get("LineName"),
        "destination": departure.get("DestinationText"),
        "stop": departure.get("StopPointName"),
        "platform": departure.get("PlannedBay"),
        "delay_seconds": _delta_seconds(departure.get("Delay")),
    }


def _trip_connection(trip: dict, destination: str | None) -> dict:
    """Return a JSON-serializable trip response."""
    legs = trip.get("Transportation", [])
    return {
        "departure_time": _as_iso(
            trip.get("StartEstimatedTime") or trip.get("StartTime")
        ),
        "scheduled_departure_time": _as_iso(trip.get("StartTimetabledTime")),
        "estimated_departure_time": _as_iso(trip.get("StartEstimatedTime")),
        "arrival_time": _as_iso(
            trip.get("EndEstimatedTime") or trip.get("EndTime")
        ),
        "scheduled_arrival_time": _as_iso(trip.get("EndTimetabledTime")),
        "estimated_arrival_time": _as_iso(trip.get("EndEstimatedTime")),
        "lines": [leg["LineName"] for leg in legs if leg.get("LineName")],
        "destination": destination,
        "interchanges": trip.get("Interchanges"),
        "duration": trip.get("Duration"),
        "delay_seconds": _delta_seconds(trip.get("Delay")),
    }


def _as_iso(value: datetime | None) -> str | None:
    """Convert a datetime to an ISO 8601 string in Home Assistant's local time."""
    return dt_util.as_local(value).isoformat() if value is not None else None


def _delta_seconds(value: timedelta | None) -> int:
    """Convert a time delta to seconds."""
    return int(value.total_seconds()) if value is not None else 0
