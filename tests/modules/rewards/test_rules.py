"""Rewards rules that need no database: the suggestion form and "close to a reward"."""

import pytest
from pydantic import ValidationError

from app.modules.rewards.schemas import RewardIn, visits_needed
from app.modules.rewards.service import close_to_reward


def suggestion(**fields) -> RewardIn:
    return RewardIn.model_validate({"name": "Cold Coffee", "points_needed": 50} | fields)


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("Cold Coffee", "Free Cold Coffee"),
        ("free cold coffee", "Free cold coffee"),
        ("FREE  Bun   Maska", "Free Bun Maska"),
        ("  Masala\nChai ", "Free Masala Chai"),
    ],
)
def test_name_always_starts_with_free(typed: str, saved: str) -> None:
    assert suggestion(name=typed).name == saved


@pytest.mark.parametrize("typed", ["", "   ", "Free", "Free ", "Free x", "x"])
def test_name_must_say_the_item(typed: str) -> None:
    with pytest.raises(ValidationError):
        suggestion(name=typed)


def test_name_fits_sixty_characters_with_free() -> None:
    assert len(suggestion(name="a" * 55).name) == 60
    with pytest.raises(ValidationError):
        suggestion(name="a" * 56)


@pytest.mark.parametrize("points", [0, 10, 20, 40, 200])
def test_points_are_one_of_the_options(points: int) -> None:
    with pytest.raises(ValidationError):
        suggestion(points_needed=points)


def test_optional_fields_and_limits() -> None:
    row = suggestion(cost_rupees=0, daily_limit=1, note="  ")
    assert (row.cost_rupees, row.daily_limit, row.note) == (0, 1, None)
    for bad in ({"cost_rupees": -1}, {"cost_rupees": 100_000}, {"daily_limit": 0}):
        with pytest.raises(ValidationError):
            suggestion(**bad)
    with pytest.raises(ValidationError):
        suggestion(note="x" * 301)


def test_visits_needed_rounds_up() -> None:
    assert [visits_needed(p) for p in (30, 50, 80, 100, 150)] == [3, 5, 8, 10, 15]


def test_close_to_reward_counts_the_next_reward_only() -> None:
    # Rewards on at 50 and 80. 40 is 10 away (close), 30 is 20 away, 70 is 10 from 80,
    # 80 has nothing above it, 45 is 5 away.
    assert close_to_reward([40, 30, 70, 80, 45], [50, 80]) == 3


def test_nobody_is_close_when_no_reward_is_on() -> None:
    assert close_to_reward([40, 45], []) == 0
