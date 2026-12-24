from app.common.exceptions import UnprocessableException


class AuditRangeInvalidException(UnprocessableException):
    error_code = "audit.range_invalid"
    message = "Choose a start before the end, at most a year apart."
