"""What a venue does is in the audit log: its profile, tags and menu, the counter phone, and the
application form before it had a login. Nothing personal is kept."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import ActorType
from app.modules.locations.models import Area, City, CityStatus
from app.modules.tags.models import Tag, TagKind
from app.modules.venues.models import CounterDevice, Venue, VenueMember
from tests.integration.test_counter import pair, pairing_token
from tests.integration.test_venue_applications import form, submit, verified_token
from tests.modules.audit.db.helpers import CLIENT_IP, dump, entries

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def owner_id(db: AsyncSession, owner) -> uuid.UUID:
    return await db.scalar(select(VenueMember.id).where(VenueMember.venue_id == owner["venue_id"]))


# --- the place --------------------------------------------------------------------------------


async def test_editing_the_profile(api: AsyncClient, db: AsyncSession, owner) -> None:
    member = await owner_id(db, owner)
    venue = owner["venue_code"]
    body = {
        "name": "Kahwa House & Co",
        "contact_phone": "079 4000 1234",
        "landmark": "Near CG Road",
    }

    first = await api.patch("/venue/profile", json=body, cookies=owner["cookies"])
    again = await api.patch("/venue/profile", json=body, cookies=owner["cookies"])

    assert (first.status_code, again.status_code) == (200, 200)
    (entry,) = await entries(db, "venue.profile_updated")  # the same values again: no entry
    assert (entry.actor_type, entry.actor_id) == (ActorType.VENUE_MEMBER, member)
    assert (entry.entity_type, entry.entity_id) == ("venues", venue)
    assert entry.before == {"name": "Kahwa House", "landmark": None}
    assert entry.after == {
        "name": "Kahwa House & Co",
        "landmark": "Near CG Road",
        # The contact number is listed as changed, its value never kept.
        "changed": ["contact_phone", "landmark", "name"],
    }
    assert "4000" not in dump([entry])
    assert str(entry.ip_address) == CLIENT_IP


async def test_the_area_by_name(api: AsyncClient, db: AsyncSession, owner) -> None:
    venue = await db.get(Venue, owner["venue_id"])
    area = Area(city_id=venue.city_id, name="Bodakdev", slug="bodakdev")
    db.add(area)
    await db.commit()

    response = await api.patch(
        "/venue/profile", json={"area_id": str(area.id)}, cookies=owner["cookies"]
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "venue.profile_updated")
    assert (entry.before, entry.after) == (
        {"area": None},
        {"area": "Bodakdev", "changed": ["area"]},
    )


async def test_tags_and_menu(api: AsyncClient, db: AsyncSession, owner) -> None:
    cozy = Tag(name="Cozy", slug=f"cozy-{uuid.uuid4().hex[:4]}", kind=TagKind.VIBE)
    chai = Tag(name="Masala Chai", slug=f"chai-{uuid.uuid4().hex[:4]}", kind=TagKind.ITEM)
    db.add_all([cozy, chai])
    await db.commit()

    for _ in range(2):  # the same list again adds nothing
        tags = await api.put(
            "/venue/tags", json={"tag_ids": [str(cozy.id)]}, cookies=owner["cookies"]
        )
        items = await api.put(
            "/venue/items", json={"tag_ids": [str(chai.id)]}, cookies=owner["cookies"]
        )
        assert (tags.status_code, items.status_code) == (200, 200)

    (tagged,) = await entries(db, "venue.tags_updated")
    (menu,) = await entries(db, "venue.items_updated")
    assert (tagged.entity_id, tagged.before, tagged.after) == (
        owner["venue_code"],
        {"tags": []},
        {"tags": ["Cozy"]},
    )
    assert (menu.before, menu.after) == ({"tags": []}, {"tags": ["Masala Chai"]})


# --- the counter phone ------------------------------------------------------------------------


async def test_the_counter_phone_from_link_to_removal(
    api: AsyncClient, db: AsyncSession, owner
) -> None:
    member = await owner_id(db, owner)
    venue = owner["venue_code"]

    paired = await pair(api, await pairing_token(api, owner))
    counter = await db.scalar(
        select(CounterDevice.id).where(CounterDevice.venue_id == owner["venue_id"])
    )
    renamed = await api.patch(
        "/venue/counter", json={"counter_name": "Front desk"}, cookies=owner["cookies"]
    )
    removed = await api.delete("/venue/counter", cookies=owner["cookies"])

    assert (paired.status_code, renamed.status_code, removed.status_code) == (200, 200, 204)
    rows = [row for row in await entries(db) if row.entity_type != "venue_members"]
    assert [(row.action, row.actor_type) for row in rows] == [
        ("counter.pairing_link_created", ActorType.VENUE_MEMBER),
        ("counter.paired", ActorType.DEVICE),
        ("venue.status_changed", ActorType.DEVICE),  # the first pairing puts the venue live
        ("counter.renamed", ActorType.VENUE_MEMBER),
        ("counter.unpaired", ActorType.VENUE_MEMBER),
    ]
    link, on, live, rename, off = rows
    assert link.actor_id == member and on.actor_id == counter
    assert {row.entity_id for row in (link, on, rename, off)} == {f"{venue}/counter"}
    assert link.after == {"new_counter": True}
    assert (live.entity_id, live.before, live.after) == (
        venue,
        {"status": "signed"},
        {"status": "counter_live"},
    )
    assert (rename.before, rename.after) == ({"label": "Counter 1"}, {"label": "Front desk"})
    assert off.after == {"status": "revoked", "revoke_reason": "removed_by_venue"}
    # The phone's secret and its cookie are never in the log.
    assert "totp" not in dump(rows) and "token" not in dump(rows)


async def test_the_counter_shows_on_the_venues_page_in_the_log(
    api: AsyncClient, db, owner, admin_cookies
) -> None:
    await pair(api, await pairing_token(api, owner))

    data = (
        await api.get(
            "/admin/audit-logs", params={"about": owner["venue_code"]}, cookies=admin_cookies
        )
    ).json()["data"]

    actions = [item["action"] for item in data["items"]]
    assert "counter.paired" in actions and "venue.status_changed" in actions
    paired = next(item for item in data["items"] if item["action"] == "counter.paired")
    assert paired["actor"] == {
        "type": "device",
        "ref": owner["venue_code"],
        "name": "Kahwa House",
    }


# --- the application form ---------------------------------------------------------------------


async def test_applying(api: AsyncClient, db: AsyncSession, outbox) -> None:
    city = City(
        name="Ahmedabad",
        slug=f"ahd-{uuid.uuid4().hex[:6]}",
        state="Gujarat",
        status=CityStatus.LIVE,
    )
    db.add(city)
    await db.commit()
    email = f"owner-{uuid.uuid4().hex[:6]}@kahwa.in"

    token = await verified_token(api, outbox, email)
    response = await submit(api, form(token, city))

    assert response.status_code == 201, response.text
    code = response.json()["data"]["application_code"]
    rows = await entries(db)
    assert [(row.action, row.entity_id) for row in rows] == [
        ("application.email_code_sent", None),
        ("application.email_verified", None),
        ("application.submitted", code),
    ]
    assert {(row.actor_type, row.actor_id) for row in rows} == {(ActorType.PUBLIC, None)}
    assert rows[2].after == {"status": "pending", "category": "cafe"}
    text = dump(rows)
    assert email not in text and "Riya" not in text and "43210" not in text
