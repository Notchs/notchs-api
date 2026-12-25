"""What a Notchs team role can be allowed to do: each admin-panel module, with the actions it has
out of view, create, edit and delete (team decision, 25 Dec 2026).

This list is the only place modules are named. `GET /admin/permissions` sends it to the website,
which draws the Roles editor grid from it, so a module added here shows up in the editor by
itself. A new module starts unticked for every role except Admin, which has everything.

A permission is stored as "<module>.<action>" in `admin_role_permissions`, e.g. "venues.edit".
Keys no longer in this list are ignored when read.

Team, Roles and System are not here on purpose: only the Admin role manages them, from System
management, so nobody else can ever hand out access.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class Action(StrEnum):
    VIEW = "view"
    CREATE = "create"
    EDIT = "edit"
    DELETE = "delete"


class Module(StrEnum):
    DASHBOARD = "dashboard"
    VENUE_APPLICATIONS = "venue_applications"
    VENUES = "venues"
    NOTCHS = "notchs"
    CUSTOMERS = "customers"
    CLAIMS = "claims"
    REWARDS = "rewards"
    TAGS = "tags"
    AUDIT_LOG = "audit_log"


@dataclass(frozen=True)
class ModuleInfo:
    label: str
    # What each action allows, in the order the grid shows them. Actions not here don't exist
    # for the module (a greyed-out box).
    actions: dict[Action, str]


MODULES: dict[Module, ModuleInfo] = {
    Module.DASHBOARD: ModuleInfo(
        "Dashboard",
        {Action.VIEW: "See the overview numbers"},
    ),
    Module.VENUE_APPLICATIONS: ModuleInfo(
        "Venue applications",
        {
            Action.VIEW: "See applications",
            Action.EDIT: "Approve or reject applications",
        },
    ),
    Module.VENUES: ModuleInfo(
        "Venues",
        {
            Action.VIEW: "See venues, a venue's page (its logins by the last 4 digits) and scans",
            Action.EDIT: (
                "Fix a venue's details and location, pause, close or reopen it, switch rewards "
                "on, and help the owner log in (new link, fix the email, log out, unblock)"
            ),
        },
    ),
    Module.NOTCHS: ModuleInfo(
        "Notchs",
        {
            Action.VIEW: "See Notchs",
            Action.DELETE: "Remove (revoke) a Notch",
        },
    ),
    Module.CUSTOMERS: ModuleInfo(
        "Customers",
        {
            Action.VIEW: "See customers by @handle",
            Action.EDIT: "Block or unblock a customer",
            Action.DELETE: "Delete a customer's data when they ask",
        },
    ),
    Module.CLAIMS: ModuleInfo(
        "Bill claims",
        {
            Action.VIEW: "See bill-photo claims and their photos",
            Action.EDIT: "Approve or reject claims",
        },
    ),
    Module.REWARDS: ModuleInfo(
        "Rewards",
        {
            Action.VIEW: "See rewards venues sent for review",
            Action.EDIT: "Approve or turn down rewards",
        },
    ),
    Module.TAGS: ModuleInfo(
        "Tags & badges",
        {
            Action.VIEW: "See tags",
            Action.CREATE: "Add tags",
            Action.EDIT: "Change tags",
            Action.DELETE: "Delete tags",
        },
    ),
    Module.AUDIT_LOG: ModuleInfo(
        "Audit log",
        {Action.VIEW: "See the audit log"},
    ),
}


def key(module: Module, action: Action) -> str:
    return f"{module.value}.{action.value}"


ALL: frozenset[str] = frozenset(
    key(module, action) for module, info in MODULES.items() for action in info.actions
)


def known(keys: Iterable[str]) -> frozenset[str]:
    """Only the keys still in the list (a removed module's ticks are ignored)."""
    return frozenset(keys) & ALL


def with_view(keys: Iterable[str]) -> frozenset[str]:
    """Create, edit or delete on a module also allows seeing it."""
    keys = frozenset(keys)
    views = {f"{k.split('.', 1)[0]}.{Action.VIEW.value}" for k in keys}
    return keys | (views & ALL)
