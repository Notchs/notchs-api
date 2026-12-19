from app.common.exceptions import TooManyRequestsException


class CitiesRateLimitedException(TooManyRequestsException):
    error_code = "cities.rate_limited"
    message = "Too many requests. Please try again in a minute."
