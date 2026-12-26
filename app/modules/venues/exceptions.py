from app.common.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
    UnprocessableException,
)


class VenueNotFoundException(NotFoundException):
    error_code = "venues.not_found"
    message = "Venue not found."


class VenueSlugTakenException(ConflictException):
    error_code = "venues.slug_taken"
    message = "Another venue in this city already uses this slug."


class VenueScanCodeTakenException(ConflictException):
    error_code = "venues.scan_code_taken"
    message = "Another venue already uses this scan code."


class FoundingVenueNoTakenException(ConflictException):
    error_code = "venues.founding_venue_no_taken"
    message = "This founding venue number is already assigned."


class VenueLocationInvalidException(BadRequestException):
    error_code = "venues.location_invalid"
    message = "The city or area does not exist, or the area is not in this city."


class VenueMapCityNotFoundException(NotFoundException):
    error_code = "venues.map_city_not_found"
    message = "This city has no map."


class VenueMapRateLimitedException(TooManyRequestsException):
    error_code = "venues.map_rate_limited"
    message = "Too many requests. Please try again in a minute."


class CounterNotFoundException(NotFoundException):
    error_code = "counters.not_found"
    message = "This venue has no counter phone yet."


class DeviceNotPairedException(UnauthorizedException):
    error_code = "devices.not_paired"
    message = "This phone is not paired with a venue. Ask the venue owner for a pairing link."


class DevicePairAgainException(UnauthorizedException):
    """Paired, but this server can't read the counter's secret. Only pairing again fixes it."""

    error_code = "devices.pair_again"
    message = "This phone needs to be paired again. Ask the venue owner for a new pairing link."


class CounterRateLimitedException(TooManyRequestsException):
    error_code = "counters.rate_limited"
    message = "Too many pairing links. Please try again in an hour."


class VenueRoleNotFoundException(NotFoundException):
    error_code = "venue_roles.not_found"
    message = "Venue role not found."


class VenuePermissionUnknownException(UnprocessableException):
    error_code = "venue_roles.permission_unknown"
    message = "One of these permissions doesn't exist. Reload the page and try again."
