from app.common.exceptions import ConflictException, ForbiddenException, NotFoundException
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
