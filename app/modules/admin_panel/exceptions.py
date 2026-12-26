from app.common.exceptions import ConflictException, NotFoundException, UnprocessableException


class AdminVenueNotFoundException(NotFoundException):
    error_code = "admin.venue_not_found"
    message = "Venue not found."


class AdminMapsLinkUnreadableException(UnprocessableException):
    error_code = "admin.maps_link_unreadable"
    message = "We couldn't find an exact pin in this link. Enter the latitude and longitude."


class AdminVenueAreaInvalidException(UnprocessableException):
    error_code = "admin.venue_area_invalid"
    message = "This area is not in the venue's city."


class AdminNotchNotFoundException(NotFoundException):
    error_code = "admin.notch_not_found"
    message = "Notch not found."


class AdminCustomerNotFoundException(NotFoundException):
    error_code = "admin.customer_not_found"
    message = "Customer not found."


class AdminStatusChangeNotAllowedException(ConflictException):
    error_code = "admin.status_change_not_allowed"
    message = "That status change isn't allowed."


class AdminCounterNotPairedException(ConflictException):
    error_code = "admin.counter_not_paired"
    message = "Pair the venue's counter phone first; pairing puts the venue live."


class AdminDeleteNotConfirmedException(UnprocessableException):
    error_code = "admin.delete_not_confirmed"
    message = "Type the customer's handle exactly to confirm."


class AdminVenueLoginNotFoundException(NotFoundException):
    error_code = "admin.venue_login_not_found"
    message = "This venue has no owner login."


class AdminVenueLoginDisabledException(ConflictException):
    error_code = "admin.venue_login_disabled"
    message = "This login is turned off. Turn it on before sending a link."


class AdminRangeInvalidException(UnprocessableException):
    error_code = "admin.range_invalid"
    message = "Pick a start date on or before the end date, at most a year apart."
