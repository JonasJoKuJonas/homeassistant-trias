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

GET_JOURNEY_INFO_SCHEMA = probatio.Schema(
    {
        probatio.Required("trip_sensor"): cv.entity_id,
        probatio.Optional("journey_ref"): cv.string,
        probatio.Optional("operating_day_ref"): cv.string,
        probatio.Optional("start_stop_point_refs"): probatio.All(
            cv.ensure_list, [cv.string], probatio.Length(min=1)
        ),
        probatio.Optional("destination_stop_point_refs"): probatio.All(
            cv.ensure_list, [cv.string], probatio.Length(min=1)
        ),
        probatio.Optional("include_stops"): cv.boolean,
        probatio.Optional("use_estimated_time_for_current_stops"): cv.boolean,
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

    async def async_get_journey_info(call: ServiceCall) -> ServiceResponse:
        """Return live journey information for the selected trip sensor."""
        registry_entry = er.async_get(hass).async_get(call.data["trip_sensor"])
        if (
            registry_entry is None
            or registry_entry.domain != "sensor"
            or registry_entry.platform != DOMAIN
            or registry_entry.config_entry_id is None
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_trip_sensor",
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
                translation_key="integration_unavailable",
            )

        trip_id = next(
            (
                sensor_id
                for sensor_id in coordinator.trips
                if registry_entry.unique_id
                == get_entity_unique_id(config_entry.entry_id, sensor_id)
            ),
            None,
        )
        if trip_id is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_trip_sensor",
            )

        trip = coordinator.trips[trip_id]
        journey_ref_override = call.data.get("journey_ref")
        operating_day_ref_override = call.data.get("operating_day_ref")
        if bool(journey_ref_override) != bool(operating_day_ref_override):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="journey_reference_pair_required",
            )

        journey_ref = journey_ref_override or trip["attrs"].get("JourneyRef")
        operating_day_ref = (
            operating_day_ref_override
            or trip["attrs"].get("OperatingDayRef")
            or dt_util.now().date().isoformat()
        )
        if not journey_ref:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="journey_reference_unavailable",
            )

        try:
            trip_info = await coordinator.client.async_get_trip_info(
                journey_ref, operating_day_ref
            )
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
                translation_key="journey_api_error",
                translation_placeholders={"error": str(err)},
            ) from err

        return _journey_info_response(
            trip_info,
            journey_ref,
            operating_day_ref,
            hass,
            trip,
            call.data.get("include_stops", False),
            call.data.get("start_stop_point_refs"),
            call.data.get("destination_stop_point_refs"),
            use_estimated_time_for_current_stops=call.data.get(
                "use_estimated_time_for_current_stops", False
            ),
        )

    hass.services.async_register(
        DOMAIN,
        "get_journey_info",
        async_get_journey_info,
        schema=GET_JOURNEY_INFO_SCHEMA,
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
        "journey_ref": trip.get("JourneyRef"),
        "operating_day_ref": trip.get("OperatingDayRef"),
    }


def _as_iso(value: datetime | None) -> str | None:
    """Convert a datetime to an ISO 8601 string in Home Assistant's local time."""
    return dt_util.as_local(value).isoformat() if value is not None else None


def _delta_seconds(value: timedelta | None) -> int:
    """Convert a time delta to seconds."""
    return int(value.total_seconds()) if value is not None else 0


def _journey_info_response(
    response: dict,
    journey_ref: str,
    operating_day_ref: str,
    hass: HomeAssistant,
    trip: dict,
    include_stops: bool = False,
    start_stop_point_refs: list[str] | None = None,
    destination_stop_point_refs: list[str] | None = None,
    use_estimated_time_for_current_stops: bool = False,
) -> ServiceResponse:
    """Return the journey segment matching the configured trip sensor stops."""
    if not isinstance(response, dict):
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="journey_info_unavailable",
            translation_placeholders={"response_keys": "none"},
        )

    api_error = _find_nested_mapping(response, "ErrorMessage")
    if api_error is not None:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="journey_api_response_error",
            translation_placeholders={"error": _format_trias_error(api_error)},
        )

    trip_info_result = _find_nested_mapping(response, "TripInfoResult")
    if trip_info_result is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="journey_info_unavailable",
            translation_placeholders={
                "response_keys": ", ".join(response) or "none"
            },
        )

    service_info = trip_info_result.get("Service")
    if not isinstance(service_info, dict):
        service_info = {}

    previous_calls = _as_trias_calls(trip_info_result.get("PreviousCall"))
    onward_calls = _as_trias_calls(trip_info_result.get("OnwardCall"))
    calls = previous_calls + onward_calls

    start_stop_refs = _normalize_stop_point_refs(start_stop_point_refs) or [
        trip["from"]
    ]
    destination_stop_refs = _normalize_stop_point_refs(
        destination_stop_point_refs
    ) or [trip["to"]]
    start_index = _find_stop_call_index(calls, start_stop_refs)
    if start_index is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="trip_start_stop_not_found",
            translation_placeholders={"stop_point_ref": ", ".join(start_stop_refs)},
        )

    end_index = _find_stop_call_index(
        calls, destination_stop_refs, start_index=start_index
    )
    if end_index is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="trip_end_stop_not_found",
            translation_placeholders={
                "stop_point_ref": ", ".join(destination_stop_refs)
            },
        )

    start_call = calls[start_index]
    end_call = calls[end_index]
    start_stop_ref = trip["from"]
    end_stop_ref = trip["to"]
    start_times = _trip_call_summary(start_call, hass)
    end_times = _trip_call_summary(end_call, hass)
    scheduled_start = (
        _parse_trias_datetime(
            _event_time(start_call, "ServiceDeparture", "TimetabledTime")
            or _event_time(start_call, "ServiceArrival", "TimetabledTime"),
            hass,
        )
    )
    estimated_start = _parse_trias_datetime(
        _event_time(start_call, "ServiceDeparture", "EstimatedTime")
        or _event_time(start_call, "ServiceArrival", "EstimatedTime"),
        hass,
    )
    scheduled_arrival = _parse_trias_datetime(
        _event_time(end_call, "ServiceArrival", "TimetabledTime")
        or _event_time(end_call, "ServiceDeparture", "TimetabledTime"),
        hass,
    )
    estimated_arrival = _parse_trias_datetime(
        _event_time(end_call, "ServiceArrival", "EstimatedTime")
        or _event_time(end_call, "ServiceDeparture", "EstimatedTime"),
        hass,
    )
    arrival_delay = (
        estimated_arrival - scheduled_arrival
        if estimated_arrival is not None and scheduled_arrival is not None
        else None
    )

    progress_percent = _journey_progress_percent(
        scheduled_start, estimated_arrival or scheduled_arrival, dt_util.now()
    )

    result = {
        "journey_ref": journey_ref,
        "operating_day_ref": operating_day_ref,
        "planned_start_time": _as_iso(scheduled_start),
        "estimated_start_time": _as_iso(estimated_start),
        "planned_arrival_time": _as_iso(scheduled_arrival),
        "estimated_arrival_time": _as_iso(estimated_arrival),
        "delay": str(arrival_delay) if arrival_delay is not None else None,
        "delay_seconds": (
            int(arrival_delay.total_seconds()) if arrival_delay is not None else None
        ),
        "delay_minutes": (
            int(arrival_delay.total_seconds() / 60)
            if arrival_delay is not None
            else None
        ),
        "line": {
            "published_line_name": _trias_text(
                service_info.get("PublishedLineName")
            ),
            "route_description": _trias_text(
                service_info.get("RouteDescription")
            ),
            "destination": _trias_text(service_info.get("DestinationText")),
            "origin": _trias_text(service_info.get("OriginText")),
        },
        "trip": {
            "description": trip.get("name"),
            "start": {
                "stop_point_ref": start_stop_ref,
                "name": trip.get("attrs", {}).get("from"),
                **start_times,
            },
            "destination": {
                "stop_point_ref": end_stop_ref,
                "name": trip.get("attrs", {}).get("to"),
                **end_times,
            },
        },
        "current_stops": _current_stops_summary(
            previous_calls,
            onward_calls,
            hass,
            use_estimated_time_for_current_stops,
        ),
        "progress_percent": progress_percent,
    }
    if include_stops:
        result["stops"] = {
            "previous_calls": previous_calls,
            "onward_calls": onward_calls,
        }
    return result


def _format_trias_error(error: dict) -> str:
    """Format a TRIAS error code and optional message for the service error."""
    code = error.get("Code")
    text = error.get("Text")
    if isinstance(text, dict):
        text = text.get("Text")

    details = [
        value
        for value in (code, text)
        if isinstance(value, str) and value
    ]
    return ": ".join(details) if details else str(error)


def _as_trias_calls(value: object) -> list[dict]:
    """Normalize TRIAS call data to a list of call mappings."""
    if isinstance(value, list):
        return [call for call in value if isinstance(call, dict)]
    if isinstance(value, dict):
        nested_calls = value.get("Call")
        if isinstance(nested_calls, (dict, list)):
            return _as_trias_calls(nested_calls)
        return [value]
    return []


def _stop_point_refs_match(configured_ref: str, call_ref: object) -> bool:
    """Match a configured parent stop reference to a platform-level call ref."""
    if not isinstance(call_ref, str):
        return False
    return (
        call_ref == configured_ref
        or call_ref.startswith(f"{configured_ref}:")
        or configured_ref.startswith(f"{call_ref}:")
    )


def _find_stop_call_index(
    calls: list[dict], stop_point_refs: list[str], start_index: int = 0
) -> int | None:
    """Return the first call matching the first matching reference in the list."""
    for stop_point_ref in stop_point_refs:
        for index in range(start_index, len(calls)):
            if _stop_point_refs_match(
                stop_point_ref, calls[index].get("StopPointRef")
            ):
                return index
    return None


def _normalize_stop_point_refs(value: list[str] | None) -> list[str]:
    """Split template output into ordered stop references."""
    if not value:
        return []
    return [
        stop_point_ref.strip()
        for item in value
        for stop_point_ref in item.replace(",", "\n").splitlines()
        if stop_point_ref.strip()
    ]


def _event_time(call: dict, event_key: str, time_key: str) -> str | None:
    """Get a timestamp from a call event when present."""
    event = call.get(event_key)
    value = event.get(time_key) if isinstance(event, dict) else None
    return value if isinstance(value, str) else None


def _trip_call_summary(call: dict, hass: HomeAssistant) -> dict:
    """Return a normalized call with planned and estimated arrival/departure."""
    return {
        "stop_point_ref": call.get("StopPointRef"),
        "name": _trias_text(call.get("StopPointName")),
        "platform": _trias_text(call.get("PlannedBay")),
        "planned_arrival_time": _as_iso(
            _parse_trias_datetime(
                _event_time(call, "ServiceArrival", "TimetabledTime"), hass
            )
        ),
        "estimated_arrival_time": _as_iso(
            _parse_trias_datetime(
                _event_time(call, "ServiceArrival", "EstimatedTime"), hass
            )
        ),
        "planned_departure_time": _as_iso(
            _parse_trias_datetime(
                _event_time(call, "ServiceDeparture", "TimetabledTime"), hass
            )
        ),
        "estimated_departure_time": _as_iso(
            _parse_trias_datetime(
                _event_time(call, "ServiceDeparture", "EstimatedTime"), hass
            )
        ),
    }


def _current_stops_summary(
    previous_calls: list[dict],
    onward_calls: list[dict],
    hass: HomeAssistant,
    use_estimated_time: bool,
) -> dict:
    """Return previous and next calls using API categories or estimated times."""
    if not use_estimated_time:
        previous_call = previous_calls[-1] if previous_calls else None
        next_call = onward_calls[0] if onward_calls else None
    else:
        now = dt_util.now()
        timed_calls = [
            (
                _parse_trias_datetime(
                    _event_time(call, "ServiceDeparture", "EstimatedTime")
                    or _event_time(call, "ServiceArrival", "EstimatedTime"),
                    hass,
                ),
                call,
            )
            for call in previous_calls + onward_calls
        ]
        timed_calls = [
            (estimated_time, call)
            for estimated_time, call in timed_calls
            if estimated_time is not None
        ]
        previous_call = max(
            (item for item in timed_calls if item[0] <= now),
            key=lambda item: item[0],
            default=(None, None),
        )[1]
        next_call = min(
            (item for item in timed_calls if item[0] > now),
            key=lambda item: item[0],
            default=(None, None),
        )[1]

    return {
        "previous": (
            _trip_call_summary(previous_call, hass) if previous_call else None
        ),
        "next": _trip_call_summary(next_call, hass) if next_call else None,
    }


def _trias_text(value: object) -> str | None:
    """Extract the text value from a TRIAS text structure."""
    if not isinstance(value, dict):
        return value if isinstance(value, str) else None
    text = value.get("Text")
    return text if isinstance(text, str) else None


def _parse_trias_datetime(value: str | None, hass: HomeAssistant) -> datetime | None:
    """Parse a TRIAS timestamp, interpreting timezone-naive values as local."""
    if not isinstance(value, str):
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is not None and parsed.tzinfo is None:
        if timezone := dt_util.get_time_zone(hass.config.time_zone):
            parsed = parsed.replace(tzinfo=timezone)
    return parsed


def _find_nested_mapping(data: dict, key: str) -> dict | None:
    """Find a nested TRIAS event mapping."""
    value = data.get(key)
    if isinstance(value, dict):
        return value
    for nested_value in data.values():
        if isinstance(nested_value, dict):
            if found := _find_nested_mapping(nested_value, key):
                return found
        elif isinstance(nested_value, list):
            for item in nested_value:
                if isinstance(item, dict):
                    if found := _find_nested_mapping(item, key):
                        return found
    return None


def _journey_progress_percent(
    scheduled_start: datetime | None,
    estimated_arrival: datetime | None,
    now: datetime,
) -> float | None:
    """Return elapsed journey time as a percentage of the requested interval."""
    if scheduled_start is None or estimated_arrival is None:
        return None
    duration_seconds = (estimated_arrival - scheduled_start).total_seconds()
    if duration_seconds <= 0:
        return None
    elapsed_seconds = (now - scheduled_start).total_seconds()
    return round(max(0.0, min(100.0, elapsed_seconds / duration_seconds * 100)), 1)
