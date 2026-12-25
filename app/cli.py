"""Command-line tasks. Run inside the api container (or with the same .env):

    python -m app.cli create-admin --email you@notchs.com --name "Your Name" [--role admin]
    python -m app.cli admin-link --email you@notchs.com     # new set-password link
    python -m app.cli seed                                  # cities + their areas, idempotent
    python -m app.cli seed-demo [--remove] [--shared]       # made-up Rajkot cafés
    python -m app.cli rebuild-leaderboards                  # Redis ranks from the points ledger

They use DATABASE_URL and DB_SCHEMA from .env, like the API. Links are printed and emailed
(EMAIL_DRY_RUN=true only logs the email).
"""

import argparse
import asyncio
import sys

from sqlalchemy import make_url, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import setup_logging
from app.core.redis import redis_client
from app.db.demo import DemoNotAllowed, check_allowed, is_shared, remove_demo, seed_demo
from app.db.seed import seed
from app.db.session import AsyncSessionLocal, engine
from app.jobs.email import EmailQueue
from app.modules.admin_users.models import AdminRole, AdminUser
from app.modules.admin_users.roles import built_in_role
from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, record
from app.modules.auth.admin_auth import AdminAuthService
from app.modules.auth.emails import check_email
from app.modules.leaderboards.service import LeaderboardService

# Someone with a shell on the server: the audit log says "system".
CLI = Actor(ActorType.SYSTEM, None)


async def _send_invite(
    session: AsyncSession, admin: AdminUser, action: str, **after: object
) -> str:
    """Commit the new link and its audit entry, then queue the email (a running API or job
    worker sends it). Returns the text, which is also printed, so the link works before the
    email arrives."""
    message = await AdminAuthService(session, redis_client).invite_email(admin)
    await record(session, CLI, action, "admin_users", str(admin.id), after={"via": "cli"} | after)
    await session.commit()
    await EmailQueue(redis_client).enqueue(message)
    return message.text


async def create_admin(email: str, name: str, role: AdminRole) -> int:
    email = check_email(email)
    async with AsyncSessionLocal() as session:
        if await session.scalar(select(AdminUser).where(AdminUser.email == email)):
            print(f"An admin with {email} already exists. Use admin-link for a new link.")
            return 1
        admin = AdminUser(email=email, name=name.strip(), role=await built_in_role(session, role))
        session.add(admin)
        await session.flush()
        text = await _send_invite(session, admin, "admin.invited", role=role)
    print(f"Created {role.value} {admin.admin_user_code} <{email}>.\n\n{text}")
    return 0


async def admin_link(email: str) -> int:
    email = check_email(email)
    async with AsyncSessionLocal() as session:
        admin = await session.scalar(select(AdminUser).where(AdminUser.email == email))
        if admin is None:
            print(f"No admin with {email}. Use create-admin.")
            return 1
        text = await _send_invite(session, admin, "admin.link_sent")
    print(f"New set-password link for {email} (older links stop working).\n\n{text}")
    return 0


async def run_seed() -> int:
    async with AsyncSessionLocal() as session:
        counts = await seed(session)
        await session.commit()
    print(f"Seeded {counts['cities']} cities and {counts['areas']} areas (safe to run again).")
    return 0


async def run_seed_demo(remove: bool, shared: bool) -> int:
    try:
        check_allowed(settings, shared=shared)
    except DemoNotAllowed as exc:
        print(f"Refused: {exc}")
        return 1
    if is_shared(settings):
        host = make_url(settings.DATABASE_URL).host
        print(f"On the SHARED database: {host}, schema {settings.DB_SCHEMA}.")
    async with AsyncSessionLocal() as session:
        if remove:
            print(f"Removed {await remove_demo(session)} demo cafés.")
        else:
            await seed(session)
            added = await seed_demo(session)
            print(
                f"Added {added} demo cafés in Rajkot."
                if added
                else "The demo cafés are already there (--remove takes them out)."
            )
        await session.commit()
    return 0


async def rebuild_leaderboards() -> int:
    async with AsyncSessionLocal() as session:
        boards = await LeaderboardService(redis_client).rebuild(session)
    print(f"Rebuilt {boards} leaderboard(s).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser(
        "create-admin", help="Create an admin and send a set-password link"
    )
    create.add_argument("--email", required=True)
    create.add_argument("--name", required=True)
    create.add_argument(
        "--role", choices=[r.value for r in AdminRole], default=AdminRole.ADMIN.value
    )
    link = commands.add_parser("admin-link", help="Send an existing admin a new set-password link")
    link.add_argument("--email", required=True)
    commands.add_parser("seed", help="Add the cities and their areas (safe to repeat)")
    demo = commands.add_parser(
        "seed-demo", help="Made-up Rajkot cafés for demos (local or dev_ schema only)"
    )
    demo.add_argument("--remove", action="store_true", help="Delete the demo cafés")
    demo.add_argument(
        "--shared", action="store_true", help="Allow the shared database (team decision only)"
    )
    commands.add_parser("rebuild-leaderboards", help="Rebuild Redis ranks from the points ledger")

    args = parser.parse_args(argv)
    setup_logging()

    async def run() -> int:
        try:
            if args.command == "create-admin":
                return await create_admin(args.email, args.name, AdminRole(args.role))
            if args.command == "admin-link":
                return await admin_link(args.email)
            if args.command == "rebuild-leaderboards":
                return await rebuild_leaderboards()
            if args.command == "seed-demo":
                return await run_seed_demo(args.remove, args.shared)
            return await run_seed()
        except ValueError as exc:  # e.g. a malformed email
            print(f"Error: {exc}")
            return 2
        finally:
            await redis_client.aclose()
            await engine.dispose()

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main())
