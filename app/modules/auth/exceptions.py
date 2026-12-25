from app.common.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
    UnprocessableException,
)


class InvalidCredentialsException(UnauthorizedException):
    # Same error for a wrong email, a wrong password and a locked account.
    error_code = "auth.invalid_credentials"
    message = "Email or password is incorrect."


class NotAuthenticatedException(UnauthorizedException):
    error_code = "auth.not_authenticated"
    message = "Please log in."


class SessionExpiredException(NotAuthenticatedException):
    """Automatic logout: the login went unused too long, or reached the longest it may last."""

    error_code = "auth.session_expired"
    message = "You were logged out to keep your account safe. Please log in again."


class TokenInvalidException(BadRequestException):
    error_code = "auth.token_invalid"
    message = "This link is invalid or has expired."


class CodeInvalidException(BadRequestException):
    error_code = "auth.code_invalid"
    message = "This code is wrong or has expired."


class AuthRateLimitedException(TooManyRequestsException):
    error_code = "auth.rate_limited"


class AccountInactiveException(ForbiddenException):
    error_code = "auth.account_inactive"
    message = "This account is not active."


class CurrentPasswordInvalidException(BadRequestException):
    # 400, not 401: the person is logged in, they only mistyped their current password.
    error_code = "auth.current_password_invalid"
    message = "Your current password is not correct."


class EmailTakenException(ConflictException):
    error_code = "auth.email_taken"
    message = "This email is already used by another Notchs login."


class EmailUnchangedException(UnprocessableException):
    error_code = "auth.email_unchanged"
    message = "This is already your login email."


class AdminRoleRequiredException(ForbiddenException):
    """Team, roles and system: only the Admin role (System management)."""

    error_code = "auth.admin_role_required"
    message = "Only admins can do this."


class VenuePermissionDeniedException(ForbiddenException):
    """The venue login's role doesn't have this tick (venues/permissions.py)."""

    error_code = "venue.permission_denied"
    message = "Your login can't do this. Contact Notchs support if you need it."


class AdminPermissionDeniedException(ForbiddenException):
    """The admin's role doesn't have this tick (admin_users/permissions.py)."""

    error_code = "admin.permission_denied"
    message = "Your role doesn't allow this. Ask an admin."


class PasswordInvalidException(UnprocessableException):
    error_code = "auth.password_invalid"
    message = "This password does not meet the requirements."


class EmailNotAllowedException(UnprocessableException):
    error_code = "auth.email_not_allowed"
    message = "Please use a permanent email address."


class CaptchaFailedException(BadRequestException):
    error_code = "captcha.failed"
    message = "Please complete the security check again."


class DevCustomerNotFoundException(NotFoundException):
    error_code = "dev.customer_not_found"
    message = (
        "No active customer with that number has agreed to the privacy notice. "
        "Use the bot simulator first: send any message, then tap I agree."
    )
