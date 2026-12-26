"""Shared by team roles (admin_users/permissions.py) and venue roles (venues/permissions.py): the
four actions a module can have, and the rules for ticks. A permission is "<module>.<action>",
e.g. "venues.edit" or "counter_phone.delete"."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum


class Action(StrEnum):
    VIEW = "view"
    CREATE = "create"
    EDIT = "edit"
    DELETE = "delete"


@dataclass(frozen=True)
class ModuleInfo:
    label: str
    # What each action allows, in the order the grid shows them. Actions not here don't exist
    # for the module (a greyed-out box).
    actions: dict[Action, str]


def key(module: str, action: Action) -> str:
    return f"{module}.{action.value}"


def all_keys(modules: Mapping[str, ModuleInfo]) -> frozenset[str]:
    return frozenset(
        key(module, action) for module, info in modules.items() for action in info.actions
    )


def with_view(keys: Iterable[str], valid: frozenset[str]) -> frozenset[str]:
    """Create, edit or delete on a module also allows seeing it."""
    keys = frozenset(keys)
    views = {f"{k.split('.', 1)[0]}.{Action.VIEW.value}" for k in keys}
    return keys | (views & valid)


def ordered(keys: Iterable[str], modules: Mapping[str, ModuleInfo]) -> list[str]:
    """The grid's order: modules as listed, then view, create, edit, delete."""
    order = {
        key(module, action): (m, a)
        for m, (module, info) in enumerate(modules.items())
        for a, action in enumerate(info.actions)
    }
    return sorted(keys, key=lambda k: order.get(k, (len(order), 0)))
