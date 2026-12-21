from app.common.exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    ServiceUnavailableException,
    TooManyRequestsException,
)
from app.modules.rewards.models import MAX_PENDING


class RewardNotFoundException(NotFoundException):
    error_code = "rewards.not_found"
    message = "Reward not found."


class RewardsNotEnabledException(ForbiddenException):
    error_code = "rewards.not_enabled"
    message = "Rewards aren't switched on for your venue yet. Ask for early access."


class TooManyPendingException(ConflictException):
    error_code = "rewards.too_many_pending"
    message = (
        f"You already have {MAX_PENDING} rewards waiting for approval. "
        "Wait for the Notchs team to review them first."
    )


class RewardNotLiveException(ConflictException):
    error_code = "rewards.not_live"
    message = "Only an approved reward can be switched on or off."


class RewardNotRejectedException(ConflictException):
    error_code = "rewards.not_rejected"
    message = "Only a reward the Notchs team turned down can be sent again."


class RewardNotPendingException(ConflictException):
    error_code = "rewards.not_pending"
    message = "This reward has already been reviewed."


class RewardsVenueNotFoundException(NotFoundException):
    error_code = "rewards.venue_not_found"
    message = "Venue not found."


# --- claiming and verifying codes --------------------------------------------------------------


class RewardPausedException(ConflictException):
    error_code = "rewards.paused"
    message = "This reward is paused by the place right now."


class PlaceUnavailableException(ConflictException):
    error_code = "rewards.place_unavailable"
    message = "Rewards can't be claimed at this place right now. Your points here are safe."


class NotchTodayNeededException(ConflictException):
    error_code = "rewards.notch_today_needed"
    message = "Get your Notch here today first, then claim at the counter."


class NotEnoughPointsException(ConflictException):
    error_code = "rewards.not_enough_points"
    message = "You don't have enough points here for this reward yet."


class DailyLimitReachedException(ConflictException):
    error_code = "rewards.daily_limit_reached"
    message = "This reward has run out for today. Try again tomorrow."


class CodeWaitingException(ConflictException):
    error_code = "rewards.code_waiting"
    message = "You already have a code waiting here. Use it, or wait for it to run out."


class RedemptionNotFoundException(NotFoundException):
    error_code = "rewards.redemption_not_found"
    message = "Reward code not found."


class CodeExpiredException(ConflictException):
    error_code = "rewards.code_expired"
    message = "This code has expired. The customer's points went back to them."


class CodeClosedException(ConflictException):
    error_code = "rewards.code_closed"
    message = "This code was already given or rejected."


class TooManyWrongCodesException(TooManyRequestsException):
    error_code = "rewards.too_many_wrong_codes"
    message = "Too many wrong codes. Wait 15 minutes, then try again."


class NoFreeCodeException(ServiceUnavailableException):
    error_code = "rewards.no_free_code"
    message = "Couldn't make a code right now. Please try again."
