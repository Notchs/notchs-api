# notchs-api
This is the backend code of Notchs web application.

Built with **FastAPI**, **SQLAlchemy 2.0 (async)**, **PostgreSQL** and **Alembic**.

## Project structure

```
notchs-api/
├── app/
│   ├── main.py                 # App factory: middleware, exception handlers, routers
│   ├── cli.py                  # python -m app.cli: seed, create-admin, admin-link, roles
│   ├── api/
│   │   └── router.py           # Registers every module router under /api/v1
│   ├── jobs/                   # Background jobs on Redis: queue, worker, the email job
│   ├── core/                   # Cross-cutting concerns
│   │   ├── config.py           # Settings (env / .env)
│   │   ├── logging.py          # Logging setup
│   │   ├── redis.py            # Async Redis client + connection check
│   │   ├── rate_limit.py       # Fixed-window rate limits in Redis
│   │   └── exception_handlers.py # Turns exceptions into the error JSON response
│   ├── db/
│   │   ├── base.py             # Declarative Base, mixins, `Entity` base model
│   │   ├── session.py          # Async engine + per-request session
│   │   ├── models.py           # Model registry for Alembic autogenerate
│   │   └── seed.py             # Idempotent seed data (cities, areas)
│   ├── common/                 # Shared, reusable building blocks (DRY)
│   │   ├── exceptions.py       # AppException + BadRequest/NotFound/Conflict/... to raise and subclass
│   │   ├── crypto.py           # Reversible encryption (Fernet), e.g. TOTP secrets
│   │   ├── geo.py              # Coordinates in GeoJSON order ([longitude, latitude])
│   │   ├── google_maps.py      # Google Maps links: which we accept, and the pin inside one
│   │   ├── http.py             # Request helpers: client IP, user agent
│   │   ├── phone.py            # Phone numbers to E.164 (+919876543210)
│   │   ├── schemas.py          # BaseSchema, TimestampSchema, EntitySchema, CustomResponse, PaginatedResponse, ErrorResponse
│   │   ├── dependencies.py     # DBSession, RedisClient, Pagination
│   │   ├── repository.py       # Generic async CRUD repository
│   │   └── service.py          # Generic CRUD service (get/list/create/update/delete)
│   ├── clients/                # External services: email (Resend), CAPTCHA (Turnstile), WhatsApp (Meta), Google Maps short links
│   ├── middleware/
│   │   └── request_context.py  # X-Request-ID + request timing logs
│   └── modules/                # One package per feature
│       ├── admin_users/        # Notchs staff accounts (model only; login comes with auth)
│       ├── auth/               # Sessions, venue + admin login, passwords, email codes
│       ├── dropdowns/          # GET /dropdowns/{name}: option lists for every form
│       ├── health/
│       ├── locations/          # Cities and areas, and the public list of live cities
│       ├── leaderboards/       # City ranks in Redis, rebuilt from the points ledger
│       ├── tags/               # Tags (admins only), venue tags and items, "What did you try?"
│       ├── users/              # Customers (model only)
│       ├── venue_applications/ # "Apply as a venue" form + admin review (approve/reject)
│       ├── venues/             # Venues, venue members, counter phone pairing and display, the public map
│       └── whatsapp/           # WhatsApp: messages table, sender, webhook, processing
├── alembic/                    # Database migrations
├── tests/                      # Mirrors app/ layout
├── .devcontainer/              # VS Code Dev Container config
├── .env.example
├── Dockerfile                  # Multi-stage: dev / prod
├── docker-compose.yml          # Local stack: api + redis (+ optional local postgres)
├── requirements.txt / requirements-dev.txt
└── pyproject.toml              # Ruff + pytest config
```

## Module convention

Every feature lives in `app/modules/<name>/` with the same layers:

| File              | Responsibility                                                        |
|-------------------|-----------------------------------------------------------------------|
| `models.py`       | SQLAlchemy models — subclass `app.db.base.Entity`                     |
| `schemas.py`      | Pydantic request/response schemas — subclass `BaseSchema`/`EntitySchema` |
| `repository.py`   | Data access — subclass `BaseRepository[Model]`, set `model = Model`   |
| `service.py`      | Business logic — subclass `BaseService[Model]`, raise exceptions from `app/common/exceptions.py` |
| `exceptions.py`   | The module's own error codes — subclass the classes in `app/common/exceptions.py` |
| `dependencies.py` | `Annotated` dependency aliases that wire repository → service         |
| `router.py`       | HTTP layer only — thin, delegates to the service                      |

Request flow: `router → service → repository → database`. Routers never touch the DB
directly; services never build HTTP responses.

To add a module:
1. Create the package with the files above (only those it needs).
2. Import its models in `app/db/models.py` (for migrations).
3. Include its router in `app/api/router.py`.
4. Add tests under `tests/modules/<name>/`.

## Getting started

Development runs **only in Docker** — no local Python or virtualenv is needed.
Prerequisite: [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
cp .env.example .env
docker compose up --build
```

This starts the API (with hot reload) against the database in `.env` (shared Neon DB), plus
your own Redis container. The API refuses to start if it cannot reach either.

- API docs: http://localhost:8000/docs (disabled in production). The search box finds endpoints
  by path, name, method or section (`login`, `/me`, `claims`). To try endpoints as someone, run
  their login endpoint on the page first: the browser keeps the login cookie and sends it with
  every later call, and 🔒 shows which login an endpoint needs. The page's top explains each
  login (admin, venue, customer, counter phone). Built in `app/core/api_docs.py`.
  To be a test customer there, log in as an admin and use `POST /dev/login-as-customer` with
  their number (admins only, never in production; the number must belong to an active customer
  who has agreed). It runs the real login-link path, with the same 3-links-per-15-minutes limit.
- Liveness: `GET /api/v1/health` · Readiness (checks DB and Redis): `GET /api/v1/health/ready`

### Editor (VS Code)

Install the **Dev Containers** extension, then run *Dev Containers: Reopen in Container*.
VS Code runs inside the `api` container, so the Python interpreter, Pylance, Ruff
(format on save) and the test explorer all use the container's environment.

## Common commands

Run from the host while the stack is up (inside the dev container, drop the
`docker compose exec api` prefix):

```bash
docker compose exec api pytest                                        # run tests
docker compose exec api ruff check . --fix                            # lint
docker compose exec api ruff format .                                 # format
docker compose exec api alembic revision --autogenerate -m "message"  # create a migration
docker compose exec api alembic upgrade head                          # apply migrations
docker compose down                                                   # stop (add -v to wipe the DB)
```

After changing `requirements*.txt`, rebuild: `docker compose up --build`.

## Database

The team shares one [Neon](https://neon.tech) Postgres database, Neon branch `development`, and
everyone works in its `public` schema (team decision, 17 Dec 2026). Put its two URLs (pooled and
direct, from the password manager) in `.env` with `DB_SCHEMA=public`; `docker compose up` and a
local run both use them. Compose never migrates `public` on startup; only CI does. For an
offline Postgres, use `docker compose --profile local-db up`
(see the comment in `docker-compose.yml`).

| Setting | Purpose |
|---|---|
| `DATABASE_URL` | Neon **pooled** URL (`-pooler` host), used by the app. Paste it as Neon shows it. |
| `MIGRATION_DATABASE_URL` | Neon **direct** URL (no `-pooler`), used by Alembic. Empty = reuse `DATABASE_URL`. |
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_SSL` | Local Postgres only; ignored while `DATABASE_URL` is set. |
| `DB_SCHEMA` | `public`, for everyone. Only CI migrates it. |
| `DB_USE_POOLER` | `true` for Neon's pooled URL (PgBouncer, transaction mode). |

Check your settings without starting the API (the API also checks on startup and refuses
to start if it can't connect):

```bash
python -m app.db.check
```

Try a new migration on the offline Postgres, never on the shared database:

```bash
docker compose --profile local-db up   # with the local DB_* settings in .env (see docker-compose.yml)
alembic upgrade head
```

CI also runs every migration up, down and up again on a throwaway database before anything can
merge.

Rules for the shared DB:

- Everyone uses `public`. Only CI changes its structure, after a merge to `development`. Never
  run `alembic upgrade` or `alembic downgrade` against it by hand, and never change tables or
  columns from a SQL editor. To undo a change, write a new forward migration.
- The data in `public` is shared: everything you create while testing shows up for the whole
  team and behind the website. Use clearly-test names (e.g. "Test Cafe") and delete what you made.
- Add columns as nullable or with a default first, so teammates' running code keeps working.
- A record's state is a `status` column (text + CHECK, e.g. `active` / `disabled`), never an
  `is_active` flag. Settings people choose (`is_public`, `visible_on_discover`) stay booleans,
  and "when" columns (`revoked_at`, `disabled_at`) sit next to the status.
- Backfills use real rows only. When old rows can't know a value (who removed a Notch before it
  was recorded), leave it empty or say "Not recorded (before migration 0012)"; never make it up.
- Never use the `neondb_owner` login in `.env`. The app connects as `notchs_app` and Alembic as
  `notchs_migrator`.

## IDs and public codes

- Every table's primary key is `id`, a UUIDv7 made by the app (`app/common/ids.py`), so new rows
  land at the end of the index. Foreign keys (`<entity>_id`) always hold this UUID.
- Tables people read also get a public code, `<entity>_code`, e.g. `VEN-7K3M9QX2`: a 3-letter
  prefix and 8 random Crockford Base32 characters (no I, L, O, U). Use it in support chats, admin
  screens and URLs, never as a foreign key. Codes are stored uppercase; lookups accept any case.
- Declare one with `venue_code: Mapped[str] = public_code_column("VEN")` and validate it in
  schemas with `PublicCode`.

| Table | Column | Prefix |
|---|---|---|
| `venues` | `venue_code` | `VEN` |
| `admin_users` | `admin_user_code` | `ADM` |
| `venue_applications` | `application_code` | `APP` |
| `visit_claims` | `claim_code` | `CLM` |
| `admin_roles` | `admin_role_code` | `ROL` |
| `rewards` | `reward_code` | `RWD` |
| `reward_redemptions` | `redemption_code` | `RDM` |

Add a row here when a new table gets a code. A prefix is never reused or changed.

**Venue scan codes** are different: `venues.scan_code` (e.g. `KAHWA`) is what customers send to
get notched. It is made from the venue's name when the venue is created (`KAHWA`, then `KAHWA2`...),
3–10 capital letters and digits starting with a letter, unique, and an admin may change it. The
counter phone's QR opens WhatsApp with **"Hey Notchs!, get me notched. KAHWA-482913"**, where
`482913` is the live code it shows. `GET /api/v1/display/config` returns `whatsapp_qr.whatsapp_link_template`: replace
`{code}` with the live code and draw it as a QR.

## Redis

Redis holds rate limits, one-time codes, leaderboards and the job queue. Unlike Postgres it is
**not shared**: `docker compose up` starts a `redis` container for you and the API reaches it at
`redis://redis:6379/0`. Existing `.env` files need no change. Set `REDIS_URL` in `.env` only to
point at a different Redis.

```bash
docker compose exec redis redis-cli            # inspect keys
docker compose exec redis redis-cli FLUSHDB    # wipe your local Redis
```

## Background jobs (emails)

Every email goes through a job queue on Redis (`app/jobs/`): a request only queues it, and the
job worker sends it. So an email survives a restart and is retried when Resend fails.

- **Where the worker runs:** inside every API server by default (`JOBS_WORKER_IN_API=true`), so
  deploying needs nothing extra. It can also run on its own: `python -m app.jobs.worker` (or
  `docker compose --profile worker up worker`), then set `JOBS_WORKER_IN_API=false` on the API.
  Running both is safe.
- **Each job once:** the `jobs` stream is read by one consumer group, so however many workers run,
  each job goes to one of them.
- **Retries:** a failed job is tried again after 1, 2, 4, 8 and 16 minutes, then dropped with an
  error in the log. A job a stopped worker had taken is picked up by another on the same schedule.
- **Never twice:** a done job keeps a marker for a day and is never run again, and Resend gets the
  job id as its `Idempotency-Key`, so a retry after a lost answer sends nothing new.
- **No personal data left behind:** a job is deleted from Redis once done or dropped, and the log
  shows job ids only, never addresses or email text.
- **Redis down:** the email is sent at once instead of queued, so it is not lost.
- **A new kind of job:** write an `async def handler(payload, job_id)`, add it to
  `app/jobs/handlers.py`, and queue it with `app.jobs.queue.enqueue(redis, kind, payload)`.

The admin panel's "send a test email" is the one exception: it sends straight away, because its
job is to show whether Resend works right now.

## Auth, email, CAPTCHA and WhatsApp settings

Local work needs none of these: the defaults use a built-in development JWT secret, write
emails to the log instead of sending them, and `.env.example` skips the CAPTCHA. Staging and
production refuse to start until the real values are set.

| Setting | Purpose |
|---|---|
| `JWT_SECRET` | Signs the session cookies. At least 32 characters outside local/development. |
| `ACCESS_TOKEN_TTL_MINUTES` | How long an access cookie works before the site refreshes it (15 minutes). |
| `ADMIN_SESSION_IDLE_MINUTES`, `ADMIN_SESSION_MAX_HOURS`, `VENUE_SESSION_IDLE_DAYS`, `VENUE_SESSION_MAX_DAYS`, `CUSTOMER_SESSION_IDLE_DAYS`, `CUSTOMER_SESSION_MAX_DAYS` | Automatic logout (team decision, 25 Dec 2026): a login ends after the idle time with no use, and in any case the max time after logging in. Defaults: admins 60 minutes / 12 hours, venues 7 / 30 days, customers 30 / 90 days. A refresh after that is `401 auth.session_expired` (audited). |
| `TOTP_ENCRYPTION_KEY` | Fernet key that encrypts counter phones' code secrets. Required outside local/development. **Never change it without re-encrypting**: existing counters would stop working. Pair real counters only on the live site: one paired through an API with another key can't be read there, so its scans are refused and the log names the counter to pair again. |
| `EMAIL_DRY_RUN` | `true`: log emails (with their codes and links) instead of sending. Must be `false` in production. |
| `RESEND_API_KEY`, `EMAIL_FROM` | Resend account key and sender. Needed when `EMAIL_DRY_RUN=false`, unless `SMTP_HOST` is set. |
| `SMTP_HOST`, `SMTP_PORT` | Local and development only: send to this server instead of Resend. Set `SMTP_HOST=mailpit` with `EMAIL_DRY_RUN=false` to read every email at http://localhost:8025. Mailpit delivers nothing. |
| `VENUE_APP_URL`, `ADMIN_APP_URL`, `CUSTOMER_APP_URL` | Where links point, e.g. `https://venue.notchs.com`, `https://admin.notchs.com`, `https://www.notchs.com`. https outside local/development. |
| `ADMIN_NOTIFY_EMAIL` | Optional. Gets a "New venue application" email (no applicant contact details in it). |
| `TURNSTILE_SECRET` | Cloudflare Turnstile secret for the CAPTCHA on public forms. |
| `TURNSTILE_DISABLED` | `true` skips the CAPTCHA. Local and development only. |
| `WHATSAPP_DRY_RUN` | `true`: WhatsApp replies are written to the log instead of sent (phone numbers masked). Must be `false` in production. |
| `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN` | From Meta (WhatsApp → API Setup). Needed when `WHATSAPP_DRY_RUN=false`. |
| `WHATSAPP_API_VERSION` | Meta Graph API version, e.g. `v23.0`. |
| `WHATSAPP_APP_SECRET` | Meta app secret (App settings → Basic). Checks the signature on every webhook call; without it, all are refused. Required in production. |
| `WHATSAPP_VERIFY_TOKEN` | Any random string; also entered in Meta's webhook form. Required in production. |
| `WHATSAPP_PUBLIC_NUMBER` | The number customers message, digits with the country code (e.g. `15556755530`, the test number). Counter phones put it in their scan QR. Required in production. |
| `WHATSAPP_STAMP_IMAGE_URL` | Optional public https image sent with a stamp. Unset: the stamp is a text message. |
| `WHATSAPP_SWEEP_INTERVAL_SECONDS` | How often the API retries incoming messages left unhandled (default `60`; `0` turns it off). |
| `JOBS_WORKER_IN_API` | `true` (default): the API runs the job worker that sends emails. Set `false` only when the worker runs as its own process. |

### Sessions (for the frontends)

Logins are kept in HttpOnly cookies, never in the response body, one pair per app:
`nx_venue_*` (venue app), `nx_admin_*` (admin panel), `nx_user_*` (customer site).

- The access cookie (`nx_<app>_at`) lasts 15 minutes and is sent with every request.
- When an API call returns `401 auth.not_authenticated`, call `POST /api/v1/auth/<app>/refresh`
  once and retry. If refresh also returns 401, send the person to the login page.
- `POST /api/v1/auth/<app>/logout` ends the session and clears the cookies.

`<app>` is `venue`, `admin` or `user`. Each Next.js app should proxy `/api/*` to this backend,
so the cookies belong to the app's own domain.

Venue app endpoints (all under `/api/v1`):

| Endpoint | Body | Notes |
|---|---|---|
| `POST /venue/auth/login` | `{email, password}` | Sets the cookies. Same error for any wrong combination; 5 failures lock it for 15 minutes. |
| `POST /venue/auth/set-password` | `{token, password}` | The page behind the emailed link (`/set-password?token=...`), for the first password and for resets. Logs in. |
| `POST /venue/auth/forgot-password` | `{email, turnstile_token}` | Always `202` with the same message. |
| `GET /venue/me` | – | The logged-in member and their venue, and `waiting_codes` (reward codes waiting at the counter now, for the "1 code waiting" badge). Call it when the dashboard loads. |
| `POST /venue/auth/change-password` | `{current_password, new_password}` | Logged in. Sets new cookies: this device stays logged in, other devices are logged out. |
| `POST /venue/me/email/send-code` | `{new_email, current_password}` | Logged in. Emails a 6-digit code to the new address. Always `202`. |
| `POST /venue/me/email/verify` | `{code}` | Logged in. Switches the login email; the old address gets a notice. |

Locally, emails are written to the API log (`EMAIL_DRY_RUN=true`), so copy links from there, or
read them in Mailpit at http://localhost:8025 (`EMAIL_DRY_RUN=false`, `SMTP_HOST=mailpit`).

"Apply as a venue" form (public, no login):

| Endpoint | Body | Notes |
|---|---|---|
| `POST /venue-applications/email/send-code` | `{email, turnstile_token}` | Emails a 6-digit code (10 minutes). One resend per minute. An email already in use gets no code: `409 applications.pending` (application under review) or `409 applications.email_registered` (has a venue login). After 5 such answers in an hour a connection gets `429 applications.check_rate_limited`. |
| `POST /venue-applications/email/verify` | `{email, code}` | Returns `verification_token` (30 minutes). |
| `POST /venue-applications` | the form + `verification_token` | `201 {application_code}`. Fields: `venue_name`, `category`, `city_id`, `google_maps_url`, `contact_name`, `phone`; optional `landmark`, `latitude` + `longitude`, `notes`. |

**Where a venue is** comes from its Google Maps link, so nobody types coordinates. On submit the API
opens the link (3 seconds at most, Google's short-link hosts only) and saves the place's exact pin
as the application's `latitude` and `longitude`, unless the form sent its own. Some links have no
exact pin: the application still goes through and the admin sets the location. Approval copies it
to the venue. To fix a venue later: `PATCH /admin/venues/{code}/location`.

Counter phone (one per venue). The owner pairs a spare phone that then shows the rotating code:

| Endpoint | Who | Notes |
|---|---|---|
| `GET /venue/counter` | owner | Label, paired, `online` (checked in within 2 minutes), last seen. 404 before the first pairing link. |
| `POST /venue/counter/pairing-link` | owner | `{url, expires_at}`: open on the phone (or show as a QR it scans). 10 minutes, single use. Creates the counter the first time, re-pairs after. |
| `PATCH /venue/counter` | owner | `{counter_name}` |
| `DELETE /venue/counter` | owner | Removes the counter; the phone stops on its next call. |
| `POST /display/pair` | phone | `{token}` from the link. Sets the `nx_device` cookie (a year, `/api/v1/display` only) and returns the display config. |
| `GET /display/config` | phone | Venue, `counter_name` and `code_settings` (TOTP: `secret` base32, 6 digits, 30 s, SHA1): the phone makes the codes itself, offline. 401 `devices.not_paired`: no valid pairing. 401 `devices.pair_again`: paired, but the server can't read the counter's secret, so the owner must make a new pairing link. |
| `POST /display/heartbeat` | phone | "I'm on", for the owner's online dot. Call about once a minute. |

Pairing gives the counter a new secret, so a replaced phone's codes stop working. The first pairing
moves the venue from `signed` to `counter_live`.

Customer site (`nx_user_*` cookies): customers log in with the link the WhatsApp bot sends after
they type LOGIN, or send what the website's "Continue with WhatsApp" button pre-types,
`Hey Notchs, I want to login` (open `https://wa.me/<WhatsApp number>?text=Hey%20Notchs%2C%20I%20want%20to%20login`).
New numbers get an account and the consent question first, the same as a first scan.
The link opens `/login/verify?token=...`; that page must `POST /auth/customer/consume`
with `{token}` (opening the link alone does nothing, so WhatsApp's link preview can't use it up).
The link works once and expires after 15 minutes.

Admin panel (`nx_admin_*` cookies): `POST /admin/auth/login`, `/admin/auth/set-password`,
`/admin/auth/forgot-password`, `/admin/auth/change-password`, `GET /admin/me`, and the review queue:

| Endpoint | Who | Notes |
|---|---|---|
| `GET /admin/venue-applications?status=pending&page=1&size=20` | admin, reviewer | Oldest first. `status`: `pending` (default), `approved`, `rejected`. |
| `GET /admin/venue-applications/{id or APP-code}` | admin, reviewer | One application, with the Maps link. |
| `POST /admin/venue-applications/{ref}/approve` | admin | Body (all optional): `area_id`, `address`, `latitude` + `longitude`. Creates the venue (`signed`) and the owner's login, then emails the set-password link. |
| `POST /admin/venue-applications/{ref}/reject` | admin | Body: `reason`, `notify` (default `true` emails the applicant). |
| `GET /admin/venues?status=&q=&page=1&size=20` | admin, reviewer | Venues, newest first (`q` searches the name or `VEN-` code): area, counter phone, real Notch counts, and `scans_last_7_days` / `refused_scans_last_7_days` (scan attempts since midnight 6 days ago, India time; many refusals can mean a confused counter or someone trying codes). |
| `PATCH /admin/venues/{VEN-code}/location` | admin | `{google_maps_url}` or `{latitude, longitude}`, and/or `{area_id}` (in its city). A link with no exact pin is `422 admin.maps_link_unreadable`. The public map follows within a few minutes (it is cached). |
| `GET /admin/venues/{VEN-code}` | admin, reviewer | Everything about one venue: `profile` (the same as the venue's own `GET /venue/profile`, with its area and amenity options), status reason and dates, location, founding number, free-until date, rewards, real Notch counts, tags and menu by name, its `APP-` code, the counter phone, and its logins (name, email, status, whether a password is set, last login; the phone number as its last 4 digits only, team decision 25 Dec 2026). Unknown: `404 admin.venue_not_found`. |
| `GET /admin/venues/{VEN-code}/scans?range=7d` | admin, reviewer | Every scan attempt at the venue over `7d` (default) or `30d`: `scan_totals` (the same numbers as the venue's own `GET /venue/insights/scans`) and the newest 500 attempts, each with its result, Notch number, code, counter and the customer's `@handle` (never a phone number, team decision 25 Dec 2026; `null` once they delete their account). Scans that matched no venue are not shown. Unknown: `404 admin.venue_not_found`. |
| `PATCH /admin/venues/{VEN-code}` | admin | Fixes the fields the venue edits itself, with the same rules (body as `PATCH /venue/profile`; an area of another city is `400 venues.location_invalid`). Never the kind of place: a `category` sent is ignored (team decision, 25 Dec 2026: founding numbers and points depend on it). Audited as `venue.profile_updated` by the admin. Returns the venue page. |
| `POST /admin/venues/{VEN-code}/owner/send-link` | admin | Emails the owner a new set-password link: the welcome email while no password is set, a password-reset email after. Older links stop working. A login that is turned off is `409 admin.venue_login_disabled`. |
| `PUT /admin/venues/{VEN-code}/owner/email` | admin | `{email}`: fixes a wrong email. The old address may be a stranger's who used the link sent there, so the password is cleared (the login goes back to `invited`), every session and link ends, and only the new address gets a link; the old address is not told. `409 auth.email_taken`, `422 auth.email_unchanged`, `422 auth.email_not_allowed`. |
| `POST /admin/venues/{VEN-code}/owner/sign-out` | admin | Ends every session of the owner (a lost phone). Their last access cookie works up to 15 more minutes. |
| `POST /admin/venues/{VEN-code}/owner/unblock` | admin | Lifts the 15-minute lock after too many wrong passwords. Returns `{was_blocked}`. |

Admin Settings (`/admin/users`, Admin role only): `GET` lists every admin (with `role_code` and
`role_name`); `POST {name, email, role_code}` adds one and emails a set-password link;
`PATCH /{ADM-code} {role_code?, is_active?}` changes the role or turns them off (which logs them
out at once); `POST /{ADM-code}/link` emails a new link. `role: "admin" | "reviewer"` still works
instead of `role_code`. Nobody can remove their own admin access and there is always an active
admin. The CLI below is only needed for the very first admin.

Each admin has a `status`: `invited` until they use their set-password link, then `active`, or
`disabled` when turned off (with who did it and when). Venue logins have the same three statuses.

### Team roles (permissions)

Team decision, 25 Dec 2026. Each person on the team has one role, and each role has ticks: **view,
create, edit or delete** on each admin-panel module. The website's Roles editor (profile menu >
System management > Roles editor) shows them as a grid.

- **Admin** (built in) has every tick, including modules added later, and can't be changed. Only
  the Admin role opens System management: the Team page, the Roles editor and system status
  (`403 auth.admin_role_required` for anyone else).
- **Reviewer** (built in) starts with what reviewers could always do (migration 0017). Its ticks
  can be changed; it can't be renamed or deleted.
- **Other roles are made, renamed and deleted only with the script** (`create-role`,
  `rename-role`, `delete-role` below), never on a screen. A new role starts with no ticks. A role
  someone still has can't be deleted.
- Every admin endpoint checks its tick: without it, `403 admin.permission_denied`. A saved change
  works from each person's next click. `GET /admin/me` sends `permissions` (e.g. `"venues.edit"`)
  so the website can hide what isn't allowed.
- **Modules live in one list**, `app/modules/admin_users/permissions.py`. `GET /admin/permissions`
  sends it and the website draws the grid from it, so a new module shows up in the Roles editor by
  itself, unticked for every role but Admin. Give each new admin endpoint
  `dependencies=[allow(Module.X, Action.Y)]` (or `CurrentFullAdmin` for System management);
  `tests/modules/admin_users/test_route_guards.py` fails for an endpoint with neither.

| Module | view | create | edit | delete |
|---|---|---|---|---|
| `dashboard` | `GET /admin/overview` | | | |
| `venue_applications` | list, one application | | approve, reject | |
| `venues` | list, venue page, scans | | details, location, status, owner-login help, rewards switch and access requests | |
| `notchs` | `GET /admin/notchs` | | | revoke a Notch |
| `customers` | `GET /admin/customers` | | block or unblock | delete their data |
| `claims` | queue, one claim, photo | | approve, reject | |
| `rewards` | `GET /admin/rewards` | | approve, turn down | |
| `redemptions` | every venue's claims, a venue's last 30 days | | | |
| `tags` | list, one tag | add | change | delete |
| `audit_log` | `GET /admin/audit-logs` | | | |

The "Who" column in the tables of this README says who could do it before roles; this table is
what the API checks now.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /admin/permissions` | Admin role | The modules, each with its actions and what each allows (`[{module, label, actions: [{action, description}]}]`) |
| `GET /admin/roles` | Admin role | Every role, Admin first: `admin_role_code`, `name`, `description`, `is_locked` (Admin), `member_count`, `permissions` |
| `GET /admin/roles/{ROL-code}` | Admin role | One role. `404 admin_roles.not_found` |
| `PUT /admin/roles/{ROL-code}/permissions` | Admin role | `{permissions: [...]}`, the full list after saving. Create, edit or delete also ticks the module's view. `409 admin_roles.locked` for Admin, `422 admin_roles.permission_unknown` for a key not in the list. Audited as `admin_role.permissions_changed` with the ticks before and after |

### Venue roles (permissions)

Team decision, 25 Dec 2026. The same Roles editor has a **Venue** group: the Admin role ticks what
a venue login may do on the venue site, module by module. One role covers **every venue at once**;
today that is **Venue owner** (every venue has one login, its owner). Venue manager comes in
Phase 2.

- Venue owner starts with every tick (migration 0018), so no venue loses anything.
- **Account** (`GET /venue/me`, change password, change email) is always allowed and never a tick,
  so a venue can always reach its own login. It is in the grid as a greyed-out row
  (`always_on: true`).
- Every other venue endpoint checks its tick: without it, `403 venue.permission_denied`. A saved
  change works from each venue's next click. `GET /venue/me` sends `permissions`.
- Whatever is ticked, a venue only ever sees and changes its own place.
- **Modules live in one list**, `app/modules/venues/permissions.py`, sent by
  `GET /admin/venue-permissions`; the website draws the grid from it. Give each new venue endpoint
  `dependencies=[venue_allow(VenueModule.X, Action.Y)]`, and the owner its ticks in a migration;
  `tests/modules/admin_users/test_route_guards.py` fails for a venue endpoint without one.

| Module | view | create | edit | delete |
|---|---|---|---|---|
| `insights` | overview, scans, guests | | | |
| `profile` | `GET /venue/profile` | | `PATCH /venue/profile` | |
| `billing` | `GET /venue/billing` | | | |
| `menu_tags` | `GET /venue/tags`, `/venue/items` | | `PUT /venue/tags`, `/venue/items` | |
| `counter_phone` | `GET /venue/counter` | pairing link | rename | remove |
| `rewards` | `GET /venue/rewards` | suggest a reward, ask for rewards access | resend a turned-down reward, switch one on or off | |
| `redemptions` | today's claimed rewards | | check a code, give, refuse | |

| Endpoint | Who | Notes |
|---|---|---|
| `GET /admin/venue-permissions` | Admin role | The venue grid's rows (same shape as `GET /admin/permissions`), then Account with `always_on: true` |
| `GET /admin/venue-roles` | Admin role | `[{role: "owner", name: "Venue owner", member_count, permissions}]`. `member_count` counts venue logins that aren't turned off |
| `PUT /admin/venue-roles/{role}/permissions` | Admin role | `{permissions: [...]}`, the full list; changes every venue. Create, edit or delete also ticks the module's view. `404 venue_roles.not_found` for any role but `owner`, `422 venue_roles.permission_unknown`. Audited as `venue_role.permissions_changed` with the ticks before and after |

## Command-line tasks

```bash
docker compose exec api python -m app.cli seed            # Ahmedabad + areas; safe to repeat
docker compose exec api python -m app.cli create-admin --email you@notchs.com --name "Your Name"
docker compose exec api python -m app.cli admin-link --email you@notchs.com   # new set-password link
docker compose exec api python -m app.cli list-roles                # team roles and their ticks
docker compose exec api python -m app.cli create-role --name "Support" --description "..."
docker compose exec api python -m app.cli rename-role --name "Support" --to "Customer care"
docker compose exec api python -m app.cli delete-role --name "Support"   # only if nobody has it
```

They use the database and schema in `.env`. `create-admin` prints the set-password link (and emails
it unless `EMAIL_DRY_RUN=true`); `--role reviewer` makes a view-only admin.

**An admin without a shell** (e.g. Render's free plan): set `FIRST_ADMIN_EMAIL`,
`FIRST_ADMIN_NAME` and `FIRST_ADMIN_PASSWORD` (10+ characters; `ADMIN_EMAIL`, `ADMIN_NAME` and
`ADMIN_PASSWORD` work too) on the API and redeploy
(`app/modules/admin_users/bootstrap.py`). If no admin has that email, one is created and can log
in straight away; no email needs to arrive. Without the password it is emailed a set-password
link instead. An admin who never set a password gets this one; an account that already has a
password is never touched. After logging in, change the password and remove
`FIRST_ADMIN_PASSWORD`.

**Is email really being sent?** Admin → Settings → System shows whether email, WhatsApp and the
bot check are switched on (`GET /admin/system`: states only, never keys), and "Send test email"
(`POST /admin/system/test-email`) sends one to your own address now and shows the provider's
reason if it is refused. With `EMAIL_DRY_RUN=true` (the default outside production) emails are
only written to the server log.

## Renamed fields

Some response fields got clearer names (December 2026). **Both names are sent for now, with the
same value**, so nothing breaks while the website moves over. Use the new names in new code. Once
the website no longer reads the old ones, remove `OLD_NAMES` (and the old name in each
`AliasChoices`) from the schemas. Database columns and URLs did not change.

| Where | Old name → new name |
|---|---|
| Everywhere | `notch_no` → `notch_number`, `guest_no` → `guest_number`, `visit_no_at_venue` → `visit_number_here`, `as_of` → `calculated_at`, `founding_no` → `founding_number`, `founding_member_no` → `founding_member_number` |
| Notch counts | `notchs`, `notches`, `notchs_total` → `total_notchs`; `notchs_7d` → `notchs_last_7_days`; `customers_new_7d` → `new_customers_last_7_days` |
| Kind of place as a code (`cafe`): `/me/notches`, `/me/places`, `/me/home` | `niche` → `category` |
| Kind of place in words (`café`) | `/me/places`: `label` → `category_name`. `/venue/profile`, `/venue/billing` and claims: `niche` → `category_name` |
| `/me`, `/me/reward` | `age.adult_confirmed_at` → `age.confirmed_18_plus_at`; `needed` → `new_cafes_needed`, `eligible` → `qualifies_for_reward`, `value_rupees` → `reward_amount_rupees` |
| `/me/referral` | `code` → `invite_code` (also in `POST /me/referral/inviter`), `link` → `invite_link`, `invited` → `friends_invited`, `rewarded` → `friends_notched` |
| `/leaderboards` | `rows` → `leaders`, `total_ranked` → `total_people_ranked`, `rank_points_percent` → `points_counted_percent` |
| `/venue/counter`, `/display/*` | `label` → `counter_name` (also in `PATCH /venue/counter`), `code_interval_s` and `totp.interval_s` → `code_changes_every_seconds`, `totp` → `code_settings`, `scan` → `whatsapp_qr`, `link_template` → `whatsapp_link_template`, `text_example` → `example_message` |
| `/venue/insights/*` | `days` → `daily_visits`, `previous_days` → `previous_daily_visits`, `target` → `visits_target`, `funnel` → `scan_totals`, `attempts` → `total_scans`, `outcome` → `scan_result`, `segment` → `guest_type`, `average_gap_days` → `average_days_between_visits`, the count `at_risk` → `not_seen_lately` (the `guest_type` value is still `at_risk`) |
| `/venue/profile` (also in `PATCH`) | `description` → `tagline`, `about` → `full_description` |
| Admin | `phone_last4` → `phone_last_4_digits`, an application's `phone_e164` → `phone`, `bot_check` → `captcha_status` |

## WhatsApp webhook

Meta delivers incoming WhatsApp messages and delivery statuses to
`/api/v1/webhooks/whatsapp`. In Meta (WhatsApp → Configuration → Webhook) set:

- **Callback URL:** `https://<api host>/api/v1/webhooks/whatsapp`
- **Verify token:** the value of `WHATSAPP_VERIFY_TOKEN`
- **Webhook fields:** subscribe to `messages`

Every call must carry Meta's `X-Hub-Signature-256` signature (made with `WHATSAPP_APP_SECRET`).
Messages are stored in `whatsapp_messages` once each, even if Meta delivers them again;
statuses (`delivered`, `read`, `failed`) update the messages we sent and never move backwards.

After answering Meta, the API handles each new message once (the row is locked while it runs).
A message whose handling fails is retried, at most 3 times, then marked
`error_code = processing_failed`. Every `WHATSAPP_SWEEP_INTERVAL_SECONDS` (and at startup) the
API also picks up messages left unhandled, e.g. by a restart.

What the bot replies:

| Customer sends | Bot |
|---|---|
| Their first message | Creates the customer (the phone number is their identity) |
| `LOGIN`, `Hey Notchs, I want to login` (pre-typed by the website), or taps **🔑 Login link** | A single-use passport login link (15 minutes; at most 3 links per 15 minutes). If they have not agreed yet, the consent question instead |
| A scan: `Hey Notchs!, get me notched. KAHWA-482913` | Counts the visit: stamp, notch number, points and a login link. Or says why not (wrong or expired code, already notched today, already a Notch in this niche today); the same refusal at most once a minute |
| `CHANGE 123456` from a new number (code from `POST /me/phone-change`, 10 minutes, works once) | Moves the customer's account to that number. Refused if the number already has its own account; never creates one. Wrong codes: 5 per number per 15 minutes |
| The scan sentence with no code | No stamp, a login link |
| `CLAIM CLM-7K3M9QX2` (pre-typed by the passport's claim link) | "Now send the bill photo". Or says the photo already came, or that no open claim has that code (at most once a minute) |
| A photo | Goes to their claim waiting for a photo today (or the one named in the caption): "we'll check it soon". With no such claim: how to start one (at most once a minute) |
| Taps **I agree, I'm 18+** | Records the privacy consent and 18+ confirmation, replies with a login link |
| Picks from the **What did you try?** menu (sent after a stamp, once they have agreed, if the venue has items) | Saves the answer for that visit, up to 24 hours later. Several answers are fine. No points |
| Anything else | A short help message with a **🔑 Login link** button (at most once every 10 minutes) |

Customers who have not agreed yet never get a link, only the consent question; a scan's visit
still counts. Blocked and deleted customers get no reply. With `WHATSAPP_DRY_RUN=true` replies, login links
included, are written to the log instead of sent.

### Trying the bot without WhatsApp

Logged in as an admin (role `admin`), outside production:

```
POST /api/v1/dev/simulate-inbound
{"phone": "98765 43210", "text": "LOGIN"}
{"phone": "98765 43210", "button": "login"}   # a tap on the 🔑 Login link button
{"phone": "98765 43210", "text": "Hey Notchs!, get me notched. KAHWA-482913"}   # a scan: needs the counter's real live code
{"phone": "98765 43210", "button": "consent_agree"}   # a tap on I agree, I'm 18+ (a new number needs this before a link)
```

The text goes through the same steps as a real WhatsApp message, and the response lists the
bot's replies (`data.replies`, buttons shown as `[title]` lines), login links included.
Nothing is sent to Meta.

## The owner's own place

One login per place (team decision): the owner's. With it they see and edit their place, but
never the numbers, which only come from real Notchs (`app/modules/venues/profile.py`).

| Endpoint | Notes |
|---|---|
| `GET /venue/profile` | Name, kind of place, scan code, status, city, area, address, landmark, `tagline`, `full_description`, opening hours |
| `PATCH /venue/profile` | Any of `name`, `tagline` (160), `full_description` (1000), `address` (300), `landmark` (120), `area_id` (in its city), `opening_hours`, `menu_url` and `website_url` (https links), `instagram_handle`, `contact_phone` (the place's own number), `amenities` (from the fixed list in `venues/amenities.py`), `visible_on_discover`. Kind of place, scan code, status and billing can't be changed here; renaming keeps the link and the scan code |
| `GET /venue/billing` | `amount_due_paise` (0), `free_months` (3), and the founding discount: `founding_number`, `founding_spots`, `founding_spots_left`, `founding_discount_percent` |

**Founding places and free months** (team decisions, `app/modules/venues/founding.py`): every place
pays nothing for its first 3 months, then the subscription charges apply (amount not decided).
The first 100 places of each kind (the first 200 turfs, box grounds and gyms) get 25% off for life.
A place gets its founding number, within its kind, when the team approves it. Kinds of place:
café, restaurant, bar, hotel, turf / box ground / gym, theatre, other.

## Protection on every request

`app/middleware/protection.py` runs before any route:

- **Global rate limit:** one visitor (IP address) gets `GLOBAL_RATE_LIMIT_PER_MINUTE` requests a
  minute (default 600) over the whole API, then `429` with `Retry-After`. Health checks and Meta's
  webhook are never counted. If Redis is down the limit is skipped, never the request. The
  per-feature limits (logins, codes, scans, applications) still apply on top.
- **Redis down:** the public map and leaderboard skip their own limits too. Anything that needs
  Redis to be safe (login codes, password resets, sessions' limits) answers
  `503 service_unavailable` ("try again in a minute"), never a 500.
- **The visitor's address** (`app/common/http.py`): the API is behind proxies, so it reads
  Netlify's `X-Nf-Client-Connection-Ip`, then the edge's `CF-Connecting-IP`, then the last public
  entry of `X-Forwarded-For`. The first entries of `X-Forwarded-For` can be made up and are never
  used. Because a direct caller could still invent a header, anything that guards an account is
  also counted per account: 20 wrong passwords for one account from anywhere lock it for 15
  minutes.
- **The website's secret:** set the same long random value as `PROXY_SECRET` here and as
  `API_PROXY_SECRET` on the website. The website then sends it with every API call, next to the
  visitor's address, and the API believes that address only when the secret matches. A caller
  who goes straight to the API can no longer invent an address. `GET /health/whoami` shows a
  caller which address the limits use for them and where it came from.
- **Body size:** more than `MAX_REQUEST_BODY_BYTES` (1 MB) is refused with `413`.
- **Headers:** `X-Content-Type-Options: nosniff`, and `Cache-Control: no-store` unless the route
  sets its own, so a CDN can never store one person's data and serve it to another.

**Capacity** (measured on a laptop, one process, default pool of 5 database connections): about
1,400 requests a second on a database-backed route, and 2,000 new customers scanning within
seconds with every message handled and no over-counting. For real traffic, raise `DB_POOL_SIZE`
and `DB_MAX_OVERFLOW` (and use the database's pooler, `DB_USE_POOLER=true`), and run on a
plan that doesn't sleep.

## Audit log

`audit_logs` keeps who did what, to which record, when and from where (IP address and request
id), for admins, venues and customers (team decision, 25 Dec 2026). The app's database role can
only add and read rows, never change or delete them. The table is split by month.

- **Writing:** routers build an `Actor` (`actor(request, ActorType.ADMIN, admin.id)`, or
  `visitor(request)` before a login) and services call `record()` after the change, in the same
  transaction: if the change fails, its entry goes too. A failed login or a wrong current
  password is the exception: `record_and_keep()` commits it before the error.
- **What it holds:** the changed fields only (`before`, `after`), and the record by its public
  code (`VEN-`, `APP-`, `CLM-`, `RWD-`...). Accounts (`users`, `venue_members`, `admin_users`) are
  stored by id, since handles and emails change; a venue's Notch is `visits`,
  `<venue code>/<notch number>`.
- **Never in it:** phone numbers, emails, names of customers, passwords, tokens, codes or secrets.
  `clean()` drops keys like `phone`, `email`, `password`, `token`, `otp`, `secret` and a bare
  `code` even if a caller passes them, and logs the key's name.
- **Not recorded:** plain page views (only sensitive ones, such as opening a claim's bill photo),
  scans and Notchs (they have their own tables), routine session refreshes, and failed logins
  while that email is already locked out.
- **Recorded so far:** admin and venue logins, failed logins (with the reason), passwords set,
  changed and reset, wrong current passwords, logouts, a stolen session reused, venue email
  changes; every admin action (applications, venue status and location, removing a Notch,
  claims and bill photos, blocking and deleting customers, the admin team, tags, rewards, the
  test tools); every venue action (profile edits with the changed fields, tags and menu by
  name, the counter phone as `counter_devices`, `<venue code>/counter`: link, pairing by the
  phone itself (actor `device`, which also records the venue going live), rename, removal; the
  application form's email code, verification and submission, as a visitor); every customer
  action (joining on WhatsApp and agreeing to the privacy notice, login links sent, refused and
  used, a bad or blocked link (kept), profile edits by field name only, the photo, leaderboard
  visibility, phone change started, done or refused, deleting their own account (`by: self`;
  support deletions say `by: support`), starting a claim and sending its bill photo, adding who
  invited them). Admins helping a venue owner log in (`venue_member.link_sent`, `.email_changed`, `.signed_out`, `.unblocked`) and automatic logouts (`auth.session_expired`, actor `system`, reason `idle` or `max_age`). Messages from WhatsApp have no IP address. Team roles: ticks saved in the Roles editor (`admin_role.permissions_changed`), and roles made, renamed or deleted with the script (`admin_role.created`, `.renamed`, `.deleted`, actor `system`); a person's role change (`admin.updated`) names the role. Venue role ticks saved in the Roles editor (`venue_role.permissions_changed`, about `owner`). Admins made with `python -m app.cli`
  or from `FIRST_ADMIN_*` at startup are recorded with the actor `system`.
- **Keeping:** 2 years. The app can't delete rows; removing old months (and adding the months
  after December 2027) is a job still to build. Later rows go to the default part of the table
  until then, so nothing is lost.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /admin/audit-logs` | `audit_log.view` (Admin role by default) | Newest first, paginated. Filters: `actor_type`; `actor` (an `ADM-` code, a `VEN-` code for that venue's logins and counter phone, or a customer's `@handle`); `about` (any public code, or a `@handle`; a `VEN-` code also finds its Notchs and its logins); `action` (exact, or a group ending in a dot, e.g. `auth.`); `since` and `until` (default: the last 30 days, at most a year apart, else `422 audit.range_invalid`). An unknown `actor` or `about` finds nothing. People are shown by code, handle or venue (`actor.ref`, `actor.name`, `entity_ref`), never by internal id |

## Customer profile (passport)

Logged-in customers (`nx_user_*` cookies) only, and only their own data.

| Endpoint | Notes |
|---|---|
| `GET /me` | Profile and totals. Includes their **own phone number in full** (only here, never to venues or lists; team decision 18 Nov 2026), `photo_url` (a signed link that works 15 minutes), and `age`: `birth_date`, `age_range` (18-24, 25-34, 35-44, 45+, worked out, never stored), when they confirmed 18+, and the consent words to show next to the date field |
| `PATCH /me` | Name, area, theme, Instagram, show-Instagram-to-venues, `birth_date` (`null` removes it). A date must make them 18+. Saving the first date records a `consents` row (purpose `birthday`, exact words); removing it withdraws that consent |
| `GET /me/home` | The home page in one call: `notchs_this_month` (India time), this month's `rank` in their home city, `next_step` (the live place with the most visits still short of Regular, 5 visits ever, as venues see it) and `unnotched` (a place on the map in their city they have no Notch at, with the most different customers in the last 7 days, at least 2; ties go to the higher map score). Each is `null` when there is nothing real to show; no other customer's data, not even a count. If Redis is down only `rank` is `null`. Rules in `app/modules/passport/home.py` |
| `GET /me/places` | Places visited by kind (cafés, restaurants, turfs...): each place with visits and first and last day. Counted Notchs only |
| `GET /me/notches/by-location` | Notchs and places per city, then per area |
| `PUT /me/photo` | Multipart field `photo`: JPG, PNG or WebP up to 5 MB. Checked, all metadata (GPS) removed, cropped square, 512 px WebP, stored in the private S3 bucket. 10 an hour |
| `DELETE /me/photo` | Removes the picture (and its file) |
| `POST /me/phone-change` | A code to send from the new number on WhatsApp (see the WhatsApp table) |

Pictures need `AWS_S3_BUCKET`, `AWS_REGION`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`
(a private bucket; the keys' IAM user may only put, get and delete objects in it). Without
them uploads answer `503 passport.photo_storage_not_configured` and profiles show no photo.

**Cloudflare R2 instead of AWS:** R2 speaks the S3 API, so the same settings are used, plus
`S3_ENDPOINT_URL=https://<account id>.r2.cloudflarestorage.com` (without the bucket name, or the
API refuses to start) and `AWS_REGION=auto`. The keys come from an R2 API token with "Object Read &
Write" on that bucket only. Keep the bucket's public access off: pictures are only read through
links that work for 15 minutes. Set all five values together; with `S3_ENDPOINT_URL` empty the API
talks to AWS.

Birthday treats never use WhatsApp messages we start (paid templates are not allowed).

## Deleting an account

A customer deletes their account from the passport (`POST /me/delete` with `{"confirm": "DELETE"}`),
or an admin does it when they ask support (`POST /admin/customers/{handle}/delete` with the handle
typed again; `admin` role). It is permanent (team decision) and happens at once
(`app/modules/users/deletion.py`):

- **Deleted:** phone number, name, Instagram, area, date of birth, profile picture (also from
  storage), consent (and its stored wording), logins, bill-photo claims, invites and
  their Star Points, and the number, text and raw data of every WhatsApp message to or from them.
- **Kept, anonymous (team decision):** their visits and points, so venues' past totals don't change.
  The account row stays as an empty shell (status `deleted`, random handle, no number). It is never
  shown on leaderboards, admin lists or venue screens and can't log in.
- A later message from the same number starts a brand-new account.

## Bill-photo claims

When a counter phone is down, a customer can still get the Notch: they start a claim in their
passport, send `CLAIM CLM-...` and then a photo of the bill on WhatsApp, the same day (India time),
and an admin checks it. Notchs stores only WhatsApp's id for the photo, never the photo; the admin
screen fetches it from WhatsApp when opened. **WhatsApp keeps media about 30 days**, so claims must be
checked within that time. An approved claim is a normal visit with points, marked `verified`.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /me/claims/venues?q=` | Logged-in customer | Live places by name (2–60 characters), up to 10 |
| `POST /me/claims` | Logged-in customer | `{venue_code}`. A `CLM-` code and a WhatsApp link pre-typed with `CLAIM CLM-...`. Up to 3 a day; one per place a day; not where they already have a Notch today, or one of that kind |
| `GET /me/claims` | Logged-in customer | Their last 20 claims: `awaiting_photo`, `expired` (no photo that day), `in_review`, `approved` (with the Notch number) or `rejected` (with the reason) |
| `GET /admin/claims?status=in_review` | admin, reviewer | Oldest first. The customer's handle, never their number, and when the counter phone last checked in |
| `GET /admin/claims/{code}` | admin, reviewer | One claim |
| `GET /admin/claims/{code}/photo` | admin, reviewer | The image, fetched from WhatsApp now (`Cache-Control: no-store`). 410 once WhatsApp no longer has it, or in dry-run mode |
| `POST /admin/claims/{code}/approve` | admin, reviewer | Checks the day's limits again, then adds the visit |
| `POST /admin/claims/{code}/reject` | admin, reviewer | `{reason}` (3–200 characters), shown to the customer, and `code` (optional, default `other`): `unreadable`, `wrong_venue`, `wrong_date`, `duplicate_bill` or `other` |

The customer hears the result on WhatsApp only while that is a free reply (within 24 hours of their
own last message); otherwise it shows in their passport. No paid templates.

## Leaderboards

Ranks live in Redis per city, this month (India time) and all time, and points go on the board of
the city the visit happened in. Postgres (`points_ledger`) is the truth: boards are rebuilt from it
at startup and every `LEADERBOARD_REBUILD_INTERVAL_SECONDS`, so an emptied Redis repairs itself. To
do it now: `python -m app.cli rebuild-leaderboards`.

With several API servers, only one rebuilds each round: it takes a Redis lock that lasts 90% of
the interval and ends by itself, so a server that stops mid-rebuild never blocks the others.

**Rank decay** (team decision, provisional; the rate is ours, in `app/modules/leaderboards/decay.py`):
after 15 days without a Notch, the points that count for rank drop 10% a week (day 16: 90%, day 23:
80%... down to 0%), and the next Notch brings them all back. The points a customer earned never
change: the passport shows them all and `points_ledger` is untouched, so changing the rule only takes
a rebuild. `GET /leaderboards/me` returns `points_counted_percent` and `rank_drops_on`.

Everyone with points is ranked and equal points share a rank. Customers are private by default: they
keep their place, but their row has no name or handle until they choose to be public.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /leaderboards?city_id=&period=month&limit=50` | Public | `period` is `month` or `all`; `limit` up to 100; 60 calls a minute per IP |
| `GET /leaderboards/me` | Logged-in customer | Their rank and points in their home city, and `is_public` |
| `PATCH /leaderboards/me` | Logged-in customer | `{is_public}`: show or hide their name |

## Cities

`GET /cities` lists the live cities for the website's city picker and its "Use my location"
button, as `[{id, slug, name, center}]`. `center` is `[longitude, latitude]`, or null until the
city has coordinates: such a city can be picked by hand but never matched by location.

The website finds the visitor's nearest city in the browser, then asks for that city's map. **A
visitor's location is never sent to the API**, so it is never stored or logged. It also never
changes a customer's home city, which their first scan sets and their rank depends on.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /cities` | Public | Coming-soon and hidden cities are left out; `sort_order` first, then A to Z; 60 calls a minute per IP; browsers may reuse it for 5 minutes |

## Map

`GET /venues/map?city=<slug>&category=cafe` gives a live city's places for the website's map
(MapLibre GL). `category` is optional, so one call can fetch every kind of place and the website
can highlight cafes. A place shows when it is live (`counter_live`) or paused by the team, its
owner left `visible_on_discover` on, it has coordinates and it is not deleted. Real rows only.

**Paused places** (team decision, 25 Dec 2026): the team's Pause / Resume
(`PATCH /admin/venues/{code}/status`) is the venue's on/off switch. A paused place stays on the
map with `is_open: false`, for the website to grey out as "temporarily closed": it has no rank,
comes after the open places, and takes no Notchs (scans, claims and rewards refuse it, as
before). The pause reason is never public. Closed-for-good and never-live places stay off the
map, and the passport's suggestions only use open places. The map updates within a few minutes
(it is cached).

`data.venues` is a GeoJSON `FeatureCollection` that MapLibre takes as is
(`map.addSource("venues", {type: "geojson", data: body.data.venues})`). Each point has
`venue_code`, `name`, `slug`, `category`, `area`, `rank` and `is_open`, and nothing about owners,
billing or customers. Open places come first (ranked best first, then unranked A to Z), then the
temporarily closed ones A to Z. `data.city` gives
`slug`, `name` and `center` (`[longitude, latitude]`, or null) for the first view.

**Ranks** (user decision 27 Nov 2026, numbers provisional, in `app/modules/venues/ranking.py`):
places are ranked within their city and kind (cafes against cafes), among the open places the
map shows, from valid visits only:

- a visit in the last 30 days counts 100%, then 10% less each week, so after about 3 months it
  stops counting. Ranks are live: no reset on the 1st;
- one customer counts once a day at a place (the `visits` table already enforces it) and adds at
  most 8 visits' worth to it, so staff or one regular can't push a place up;
- equal scores go to the place with more different customers; still equal, they share the rank
  (1, 2, 2, 4). A place with no counting visit has `rank: null`.

Only the rank is public. Visit counts are never sent.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /venues/map?city=&category=` | Public | Hidden, coming-soon and unknown cities get the same `404 venues.map_city_not_found`; 60 calls a minute per IP; kept in Redis for 60 seconds per city and kind, and browsers may reuse it for 5 minutes |

## Tags

One shared list, and only admins change it. Kinds: `cuisine`, `vibe`, `activity`, `item`. There is
no starter list, so venues have nothing to pick until an admin adds tags.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /admin/tags`, `GET /admin/tags/{id}` | Admin or reviewer | `?kind=item` filters; paginated |
| `POST /admin/tags` | Admin | `{name, kind}`. The slug comes from the name; a taken one is `409 tags.name_taken` |
| `PATCH /admin/tags/{id}` | Admin | `{name?, kind?}`. The kind cannot change once in use (`409 tags.kind_locked`) |
| `DELETE /admin/tags/{id}` | Admin | Also takes it off venues' lists. Refused once a customer has picked it (`409 tags.in_use`) |
| `GET`, `PUT /venue/tags` | Venue owner | `{tag_ids}`: what the place is. At most 5, any kind but `item` |
| `GET`, `PUT /venue/items` | Venue owner | `{tag_ids}` in menu order: the bot's "What did you try?" menu. At most 10, kind `item` only |

Pickers get their options from `GET /api/v1/dropdowns/tags?kind=item`.

## Rewards at each place

A venue offers free items ("Free Cold Coffee") for points customers earn **at that venue**. The
Notchs team approves each item. This is separate from the monthly reward (`GET /me/reward`).

Rules (team decisions, 21 Dec 2026):

- **Points at a place** are 10 for each counted Notch there, and a customer's visits to one place
  count once a day (India time). They are worked out from real rows, never stored, and can be spent
  only at that place. Spending never touches `points_ledger`, City XP or ranks. Points never expire,
  and they stay when a place leaves Notchs (its rewards just can't be claimed).
- **A removed Notch** (`POST /admin/venues/{code}/notchs/{n}/revoke`) stops counting at once: its
  10 points come off the balance there. If that takes the balance below what was already spent,
  the balance shows 0 and the next visits fill the gap before anything can be claimed again. The
  venue never sees a debt.
- **Approval**: a venue suggests a reward (`pending`). Reviewers and admins approve it (`live`, off
  until the venue switches it on) or turn it down with a note the venue sees (`rejected`). A
  turned-down reward can be edited and sent again. Nothing is deleted. A venue can have at most 5
  waiting at once.
- **Rewards are off for a venue** until an admin (not a reviewer) switches them on. Until then the
  venue can only ask for early access. Switching them off keeps the rewards; customers just can't
  claim them.
- **Claiming**: a customer claims a live reward that is switched on, at a place that is live
  with rewards on, where they have a counted Notch **today**, if their points there cover it and
  its daily limit isn't reached (given and waiting claims count; rejected and expired ones don't).
  Their points are locked and they get a **4-digit code for 10 minutes**. One waiting code per
  customer per place; tapping Claim again returns the same code.
- **At the counter**: staff type the code. Only codes claimed at their place work. Valid shows
  what to hand over; then **give** (the points are spent) or **reject** with a reason (`stock`,
  `person`, `changed_mind`, `other`; the points come back). Each works once; repeating the same
  one changes nothing. A code nobody uses expires and its points come back on their own (it
  counts as expired the moment its time is up; the row is updated when the place's codes are
  next read). Removing the customer's Notch there, or deleting their account, cancels their
  waiting codes.
- **Guessing**: 4 digits are easy to guess, so wrong codes are limited to 20 per place and 10 per
  venue login in 15 minutes (`429 rewards.too_many_wrong_codes`). An expired real code is not a
  wrong guess. Codes are compared with `hmac.compare_digest`.
- **Races**: a claim locks the reward's row (daily limit) and the customer's row (balance), so
  taps at the same moment can't overspend; give and reject lock the claim. A code is unique among
  a place's waiting codes (a partial unique index); a clash just draws another.
- **Venues never see who a customer is**: rewards responses carry totals only, and a claim shows
  a guest number (as in venue insights), the visit number there, "customer since" and the balance
  before and after, fixed when it was claimed.
- Every venue and team change is written to `audit_logs` (see "Audit log").
- WhatsApp: only the free reply to a customer's own scan may say a reward is ready: when that
  Notch takes their points there past a reward that is on, at a place that is live with rewards
  on, the reply names it once (not again at later visits), above the login link. Customers who
  haven't agreed yet don't get the line. Results of a claim show on the passport page, never in a
  message we start.
- **The customer's page** (`GET /me/rewards`) lists every place where they have a counted Notch,
  with their points there. Places with a ready reward come first, then most points. A place that
  is paused or closed shows `on_notchs: false`: the points are safe but nothing can be claimed.
  While rewards are off at a place its rewards aren't listed. `can_claim` also needs a Notch there
  today.

| Endpoint | Who | Notes |
|---|---|---|
| `GET /venue/rewards` | Venue owner | `rewards_enabled`, `access_requested_at`, `rules`, `this_month` (`visits`, `rewards_given`, `points_spent`, `points_earned`), `points_customers_hold`, `customers_close_to_reward` (10 points or less from their next reward that is on) and `rewards`, newest sent first |
| `POST /venue/rewards` | Venue owner | `{name, points_needed, cost_rupees?, daily_limit?, note?}`. `points_needed` is 30, 50, 80, 100 or 150. The name gets "Free " in front if missing (60 characters at most); `note` up to 300. `403 rewards.not_enabled` while rewards are off; `409 rewards.too_many_pending` past 5 |
| `POST /venue/rewards/{reward_code}/send-again` | Venue owner | The same body, for a turned-down reward only (`409 rewards.not_rejected`) |
| `PATCH /venue/rewards/{reward_code}` | Venue owner | `{is_on}`, live rewards only (`409 rewards.not_live`). Switching off always works; on needs rewards switched on for the venue |
| `POST /venue/rewards/access-request` | Venue owner | "Ask for early access". Asking again keeps the first time |
| `GET /venue/redemptions` | Venue owner | Today's claims (India time), newest first, and `waiting_count` |
| `POST /venue/redemptions/check` | Venue owner | `{code}` (4 digits) → `{result: valid\|expired\|unknown, redemption}`. Expired means it ran out today |
| `POST /venue/redemptions/{redemption_code}/give` | Venue owner | `409 rewards.code_expired` or `409 rewards.code_closed` (already rejected) |
| `POST /venue/redemptions/{redemption_code}/reject` | Venue owner | `{reason}`. `409` as for give |
| `POST /me/rewards/{reward_code}/claim` | Logged-in customer | `201` with the code and `expires_at`, or `200` with the code already waiting for that reward. `409`: `rewards.paused`, `rewards.place_unavailable`, `rewards.notch_today_needed`, `rewards.not_enough_points`, `rewards.daily_limit_reached`, `rewards.code_waiting` (another reward's code is waiting there). `404` for a reward that isn't approved |
| `GET /me/rewards` | Logged-in customer | `{points_per_visit, ready_count, places}`. Each place: `venue_code`, `venue_name`, `area_name`, `category`, `visits`, `points` (never below 0), `on_notchs`, `rewards_enabled`, `notched_today`, `rewards` (cheapest first: `reward_code`, `name`, `points_needed`, `is_paused`, `is_ready`, `visits_to_go`, `can_claim`), `ready_reward` (the best one ready), `next_reward` (the cheapest one not covered yet) and `waiting` (a code still working, as for the claim) |
| `GET /me/rewards/history?page=&size=` | Logged-in customer | Their finished claims, newest first, paginated: the claim's fields plus `result` (`given`, or `returned` when rejected, expired or cancelled and the points came back) |
| `GET /me/redemptions/{redemption_code}` | Logged-in customer | Their own claim: `waiting`, `given`, `rejected` (with `reject_reason`), `expired` or `cancelled`. The passport checks it for the result |
| `GET /admin/rewards?status=pending` | Admin or reviewer | Paginated, with the venue's code and name. Pending oldest first; `live` and `rejected` most recently reviewed first |
| `POST /admin/rewards/{reward_code}/approve` | Admin or reviewer | `409 rewards.not_pending` once reviewed |
| `POST /admin/rewards/{reward_code}/turn-down` | Admin or reviewer | `{review_note}`, 1–300 characters, shown to the venue |
| `GET /admin/rewards/access-requests` | Admin | Venues that asked and don't have rewards yet, oldest first |
| `PATCH /admin/venues/{venue_code}/rewards` | Admin | `{rewards_enabled}` |

### Redemptions for the team (view only)

The team only looks at claims (team decision, 26 Dec 2026): nobody on the team gives, refuses or
cancels one. Codes run out on their own and the venue refuses at the counter. Both endpoints need
the `redemptions.view` tick, which only the Admin role has at first.

- Customers show by `@handle` only (none once they deleted their data), never a phone number, and
  the 4-digit code is never sent.
- Dates are India days. With none given, the last 30 days; a range of more than a year, or a start
  after the end, is `422 admin.range_invalid`.
- A waiting code past its 10 minutes counts as `expired`, with `closed_at` at the time it ran out.
- `totals` count every claim in the range for the venue and @handle filters, whatever the result
  filter: `claimed`, `waiting`, `given`, `rejected`, `rejected_by_reason`, `expired`, `cancelled`,
  `points_given`, `cost_rupees_given` (the rupee cost the venue entered for each reward given) and
  `given_without_cost` (rewards given that have no cost entered).
- **Warning signs** on a venue's page, from its last 30 days: `shared_codes` when at least 3
  claims were refused for "a different person" and that is at least 1 in 5 of the claims it
  decided; `many_expired` when at least 5 codes ran out and that is at least 3 in 10 claims.
  They are hints for the team to talk to the venue; nothing happens by itself.

| Endpoint | Tick | Notes |
|---|---|---|
| `GET /admin/redemptions?venue_code=&status=&handle=&since=&until=&page=&size=` | `redemptions.view` | Newest first, paginated, plus `since`, `until` and `totals`. Each row: `redemption_code`, `claimed_at`, `venue_code`, `venue_name`, `reward_code`, `reward_name`, `customer_handle`, `points`, `status` (`waiting`, `given`, `rejected`, `expired`, `cancelled`), `reject_reason`, `closed_at` |
| `GET /admin/venues/{venue_code}/redemptions` | `redemptions.view` | `{venue_code, since, until, totals, warnings: [{kind, count, message}]}` for the last 30 days. `404` for an unknown venue |

## Dropdowns

Every form gets its option lists from one endpoint, as `[{value, label}]`:

```
GET /api/v1/dropdowns/venue_categories
GET /api/v1/dropdowns/cities                 # active cities only
GET /api/v1/dropdowns/areas?city_id=<uuid>
GET /api/v1/dropdowns?names=cities,venue_categories   # several at once (max 10)
```

To add a list, call `register(Dropdown("name", loader))` in your module's `dropdowns.py` and
import that file in `app/modules/dropdowns/lists.py`. No new endpoint is needed.

## Docker images

The `Dockerfile` is multi-stage:

- `dev` — runtime + test/lint tooling; source is bind-mounted by `docker-compose.yml`.
- `prod` — runtime dependencies and application code only, runs as a non-root user:
  `docker build --target prod -t notchs-api .`

## Contributing

Branch protection is not enforced on this private repo (GitHub Free), so these rules are
a team agreement. CI still runs on every PR.

### Branches

- `main`: production-ready code. Only updated by a PR **from `development`** for a release.
- `development`: integration branch. Every work branch starts here and comes back here.
  Merging into it migrates the shared Neon DB's `public` schema (CI job `migrate-shared-db`).
- `feature/<module-name>-module`: new features, e.g. `feature/auth-module`.
- `fix/<fix-name>`: bug fixes, e.g. `fix/login-token-expiry`.

### Rules

1. **Never push directly to `development` or `main`.** Always open a PR.
2. **Merge only when CI is green** ("Lint, tests, migrations") and one teammate has approved.
3. **PRs into `development`**, never from a feature branch straight into `main`.
4. **Update your branch before merging** if `development` moved on (`git pull origin development`),
   so CI tests what will actually land.
5. **Migrations:** try them on the offline Postgres first, one migration per PR where
   possible. If CI reports multiple Alembic heads, rebase and re-point `down_revision`.
   Never run `alembic upgrade` against `public` by hand.
6. **Never commit secrets** (`.env`, database URLs, dumps). Share credentials through the
   password manager only.
7. **Commit messages** start with the branch name: `feature/<module-name>-module: <message>`,
   e.g. `feature/scans-module: add tags and the menu` (bug fixes: `fix/<fix-name>: <message>`).

### Workflow

```bash
git checkout development && git pull           # start from the latest development
git checkout -b feature/auth-module            # create your branch
# ... work, commit ...
git push -u origin feature/auth-module         # then open a PR into development on GitHub
```

After the PR is merged, delete the branch and start the next one from `development` again.
