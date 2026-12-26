"""What a venue login may do on the venue site: each module of the site, with the actions it has out
of view, create, edit and delete (team decision, 25 Dec 2026). Ticks are per role, and one role
covers every venue at once: today every venue has one login, its owner; managers come in Phase 2.

This list is the only place venue modules are named. `GET /admin/venue-permissions` sends it to
the website, which draws the Roles editor grid from it, so a module added here shows up in the
editor by itself. A new module starts unticked: give the owner its ticks in the same change
(a migration, like 0018), or venues lose nothing they had but can't use the new part.

Account (login, password, email) is never a tick: a venue can always reach its own login.
Whatever is ticked, a venue only ever sees and changes its own place.
"""

from collections.abc import Iterable
from enum import StrEnum

from app.common.permissions import Action, ModuleInfo, all_keys
from app.common.permissions import ordered as _ordered
from app.common.permissions import with_view as _with_view


class VenueModule(StrEnum):
    INSIGHTS = "insights"
    PROFILE = "profile"
    BILLING = "billing"
    MENU_TAGS = "menu_tags"
    COUNTER_PHONE = "counter_phone"
    REWARDS = "rewards"
    REDEMPTIONS = "redemptions"


VENUE_MODULES: dict[VenueModule, ModuleInfo] = {
    VenueModule.INSIGHTS: ModuleInfo(
        "Insights",
        {Action.VIEW: "See the dashboard, every scan attempt and guests (as numbers)"},
    ),
    VenueModule.PROFILE: ModuleInfo(
        "Profile",
        {
            Action.VIEW: "See the place's details",
            Action.EDIT: "Change the name, description, address, area and opening hours",
        },
    ),
    VenueModule.BILLING: ModuleInfo(
        "Billing",
        {Action.VIEW: "See what the place pays"},
    ),
    VenueModule.MENU_TAGS: ModuleInfo(
        "Menu & tags",
        {
            Action.VIEW: "See the menu and what the place is",
            Action.EDIT: "Change the menu and the tags",
        },
    ),
    VenueModule.COUNTER_PHONE: ModuleInfo(
        "Counter phone",
        {
            Action.VIEW: "See the counter phone",
            Action.CREATE: "Pair a counter phone (a 10-minute link)",
            Action.EDIT: "Rename the counter",
            Action.DELETE: "Remove the counter phone",
        },
    ),
    VenueModule.REWARDS: ModuleInfo(
        "Rewards",
        {
            Action.VIEW: "See rewards, the rules and this month's numbers",
            Action.CREATE: "Suggest a reward, and ask the Notchs team for rewards",
            Action.EDIT: "Switch a reward on or off, fix and resend a turned-down one",
        },
    ),
    VenueModule.REDEMPTIONS: ModuleInfo(
        "Redeem at counter",
        {
            Action.VIEW: "See today's claimed rewards and waiting codes",
            Action.EDIT: "Check a customer's code, give or refuse the reward",
        },
    ),
}

VENUE_ALL: frozenset[str] = all_keys(VENUE_MODULES)

# Shown in the grid ticked and greyed out; never stored or checked.
ALWAYS_ON: dict[str, ModuleInfo] = {
    "account": ModuleInfo(
        "Account",
        {
            Action.VIEW: "See their own login",
            Action.EDIT: "Change their password and email",
        },
    ),
}


def venue_key(module: VenueModule, action: Action) -> str:
    return f"{module.value}.{action.value}"


def venue_known(keys: Iterable[str]) -> frozenset[str]:
    """Only the keys still in the list (a removed module's ticks are ignored)."""
    return frozenset(keys) & VENUE_ALL


def venue_with_view(keys: Iterable[str]) -> frozenset[str]:
    return _with_view(keys, VENUE_ALL)


def venue_ordered(keys: Iterable[str]) -> list[str]:
    return _ordered(keys, VENUE_MODULES)
