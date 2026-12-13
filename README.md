<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/logo/connektflow-wordmark.png">
    <img src="branding/logo/connektflow-wordmark-dark.png" alt="Connekt Flow" width="320">
  </picture>
</p>

<p align="center">
  <strong>Social media management for agencies and brands: publish, approve, answer and automate from one place.</strong>
</p>

<p align="center">
  <a href="https://github.com/sevenclickdigital/connektflow-app/actions/workflows/ci.yml"><img src="https://github.com/sevenclickdigital/connektflow-app/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg" alt="License: AGPL-3.0"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.12%2B-blue.svg" alt="Python 3.12+"></a>
  <a href="https://www.djangoproject.com/"><img src="https://img.shields.io/badge/Django-5.x-green.svg" alt="Django 5.x"></a>
</p>

---

## About Connekt Flow

Connekt Flow ([connektflow.com.br](https://connektflow.com.br)) is a social media management platform built by Seven Click. A team plans, composes, schedules, approves and publishes content, answers every channel from one inbox, follows the numbers and automates replies to comments and messages — for as many brands as it manages, each in its own workspace.

Every integration talks directly to the platform's official API with your own developer credentials. There is no aggregator between the app and the networks.

This repository is the application. It is a fork of the open-source [BrightBean Studio](https://github.com/brightbeanxyz/brightbean-studio) and stays under the same licence; see [License](#license).

## Features

| | |
|---|---|
| **Organizations, brands & teams** | Organizations hold workspaces (one per brand) and members. Role-based permissions with custom roles, invitations, and a separate Client role for external collaborators. |
| **Composer** | Per-platform caption and media overrides, version history, reusable templates, categories and tags, an idea board. |
| **Calendar & scheduling** | Calendar, list and board views of the same posts, recurring posting slots per account, queues that fill the next free slot, commemorative dates. |
| **Publishing engine** | Direct first-party API integrations, automatic retries, per-account rate-limit tracking, a publish audit log, and deletion of a published post from its network. |
| **Approval workflows** | Configurable stages (none / optional / internal / internal + client), threaded internal and external comments, reminders, audit trail. |
| **Client portal** | Passwordless magic-link access so a client approves or rejects posts without creating an account. |
| **Inbox** | Comments, mentions and direct messages from every connected channel, WhatsApp included, shown as conversations with assignment, status, saved replies and internal notes. |
| **Automations** | A flow builder that answers comments and messages by rule and can follow up by direct message. |
| **Contacts & funnels** | The people who wrote in, and sales funnels to move their conversations through. |
| **Tasks** | A task board for the team, including art requests tied to a post. |
| **Analytics** | Per-post and per-account figures from each platform's native API, with trend charts and a sortable table of every post. |
| **Media library** | Per-workspace and shared libraries with folders, platform-optimized variants, alt text, and Unsplash search in the composer. |
| **Notifications** | In-app, email and webhook delivery with per-user preferences. |
| **Billing** | Priced per workspace, charged through [Asaas](https://www.asaas.com/), with included disk space and paid extra storage. |
| **API & MCP** | A REST API and an MCP server so scripts and agents can read analytics, manage media and create or schedule posts. |
| **Security & ops** | Encrypted token and credential storage, Google sign-in, error tracking (GlitchTip or Sentry: server, queue and browser errors, queue health), and a grace period before an organization's data is deleted. |

What each feature does, and where it lives in the code, is in [`docs/features.md`](docs/features.md). How the pieces fit together is in [`docs/architecture.md`](docs/architecture.md).

## Supported Platforms

| Platform | Publish | Comments | DMs | Insights |
|---|:---:|:---:|:---:|:---:|
| <img src="https://cdn.simpleicons.org/facebook" width="16" height="16"> Facebook | ✓ | ✓ | ✓ | ✓ |
| <img src="https://cdn.simpleicons.org/instagram" width="16" height="16"> Instagram | ✓ | ✓ | ✓ | ✓ |
| <img src="https://cdn.simpleicons.org/instagram" width="16" height="16"> Instagram (Direct) | ✓ | ✓ | ✓ | ✓ |
| <img src="https://api.iconify.design/logos/linkedin-icon.svg" width="16" height="16"> LinkedIn (Personal) | ✓ | ✓ | — | ✓ |
| <img src="https://api.iconify.design/logos/linkedin-icon.svg" width="16" height="16"> LinkedIn (Company) | ✓ | ✓ | — | ✓ |
| <img src="https://cdn.simpleicons.org/tiktok" width="16" height="16"> TikTok | ✓ | — | — | ✓ |
| <img src="https://cdn.simpleicons.org/youtube" width="16" height="16"> YouTube | ✓ | ✓ | — | ✓ |
| <img src="https://cdn.simpleicons.org/pinterest" width="16" height="16"> Pinterest | ✓ | — | — | ✓ |
| <img src="https://cdn.simpleicons.org/x" width="16" height="16"> X | ✓ | — | — | ✓ |
| <img src="https://cdn.simpleicons.org/threads" width="16" height="16"> Threads | ✓ | ✓ | — | ✓ |
| <img src="https://cdn.simpleicons.org/bluesky" width="16" height="16"> Bluesky | ✓ | — | — | — |
| <img src="https://api.iconify.design/logos/google-icon.svg" width="16" height="16"> Google Business Profile | ✓ | reviews | — | ✓ |
| <img src="https://cdn.simpleicons.org/mastodon" width="16" height="16"> Mastodon | ✓ | ✓ | — | — |
| <img src="https://cdn.simpleicons.org/devdotto/000000" width="16" height="16"> DEV.to | ✓ | — | — | — |
| <img src="https://cdn.simpleicons.org/whatsapp" width="16" height="16"> WhatsApp (Cloud API) | — | — | ✓ | — |

---

## Environment Variables

Production runs on Dokploy — see [Production Deployment](#production-deployment).

After deploying, set these environment variables in Dokploy's Environment tab:

| Variable | Required | Description |
|----------|----------|-------------|
| `DJANGO_SETTINGS_MODULE` | Auto-set | `config.settings.production`. Already set by `docker-compose.dokploy.yml`. |
| `SECRET_KEY` | Yes | Django secret key — a random 50+ character string. |
| `ENCRYPTION_KEY_SALT` | Yes | Encryption salt. Never change it once tokens are stored. |
| `DATABASE_URL` | Yes | PostgreSQL connection string: the "Internal Connection URL" of the database created in Dokploy's Databases tab. |
| `ALLOWED_HOSTS` | Yes | Your app's domain, e.g. `studio.example.com` |
| `APP_URL` | Yes | Full public URL, e.g. `https://studio.example.com` |
| `BIO_PAGE_URL` / `BIO_DOMAIN` | No | The link-in-bio pages' own domain: the origin (e.g. `https://segue.bio`) and its host name (`segue.bio`), which the compose file routes to the app. Point the domain's DNS at the server before setting them. Empty: the pages are served at `<APP_URL>/bio/<address>`. |
| `BIO_RESERVED_SLUGS` | No | The addresses no brand's link-in-bio page can take, comma-separated. It replaces the whole built-in list (in `.env.example`); empty or unset, that list stands. A page keeps an address it already holds when the name is reserved afterwards, which is how a reserved name is handed to a brand of your own: deploy without it, save the address, put it back. |
| `STORAGE_BACKEND` | No | Set to `s3` for S3/R2 storage. Default: `local`, which keeps uploads on the `media_data` volume. |
| `SERVE_MEDIA` | No | Only used with `STORAGE_BACKEND=local`. Default: `true`, so Django serves uploads at `/media/`. Those files are served **unauthenticated** — anyone with the path can fetch them. That is required in this mode: Instagram, Threads, Facebook, Pinterest, Google Business and dev.to fetch attachment URLs server-side when publishing, so `/media/` must be publicly reachable. Only the media library, avatars and workspace icons are exposed this way (`PUBLIC_MEDIA_PREFIXES` in `config/urls.py`); comment attachments go through a permission-checked view. Set to `false` only when a reverse proxy or CDN serves those prefixes on the same public path instead. |
| `S3_ENDPOINT_URL` | If using S3 | S3-compatible endpoint URL |
| `S3_ACCESS_KEY_ID` | If using S3 | S3 access key |
| `S3_SECRET_ACCESS_KEY` | If using S3 | S3 secret key |
| `S3_BUCKET_NAME` | If using S3 | S3 bucket name |
| `EMAIL_HOST` | No | SMTP server for sending invitations and password resets |
| `EMAIL_PORT` | No | SMTP port (default: `587`) |
| `EMAIL_HOST_USER` | No | SMTP username |
| `EMAIL_HOST_PASSWORD` | No | SMTP password |
| `GOOGLE_AUTH_CLIENT_ID` | No | For Google OAuth login. Get from [Google Cloud Console](https://console.cloud.google.com/) → Credentials. |
| `GOOGLE_AUTH_CLIENT_SECRET` | No | Google OAuth secret |
| `CUSTOM_SIGNUP_URL` | No | Where "Sign up" links point, e.g. a waitlist or marketing page: the login page's link, the email sent when someone resets the password of an address with no account, and the redirect after an owner deletes their organization. Must be an `http(s)://` URL or a path starting with `/`. Default: the built-in `/accounts/signup/`. With `SIGNUP_MODE=open` that page stays open either way (so your page can link back to it); with `invite` or `closed`, everyone who may not sign up is redirected here instead (see [Restricting Sign-up](#restricting-sign-up)). People with a pending invite are sent to the built-in signup, since only it accepts the invite (except with `closed`, where invites cannot create accounts). |
| `UNSPLASH_ACCESS_KEY` | No | Enables Unsplash stock-photo search in the composer. Create a free app at [unsplash.com/developers](https://unsplash.com/developers). |

For social media API keys, see [Platform Credentials](#platform-credentials). Full variable reference: `.env.example`.

## Quick Start (Docker)

```bash
git clone https://github.com/sevenclickdigital/connektflow-app.git
cd connektflow-app
cp .env.example .env
```

Edit `.env` - change `DATABASE_URL` to point to the Docker service name:

```
DATABASE_URL=postgres://postgres:postgres@postgres:5432/brightbean
```

Then start everything:

```bash
docker compose up -d --build
docker compose exec app python manage.py createsuperuser
```

Database migrations run automatically via the `migrate` Compose service before
the `app` and `worker` services start, so there is no separate migrate step.

Mail sent by the dev stack (signup, password reset, invitations, notifications)
is caught by the `mailpit` Compose service and never delivered: open
<http://localhost:8025> to read it.

Tailwind compiles automatically via the `tailwind` Compose service. First build
takes ~60–90 seconds (running `npm install` in a fresh container); subsequent
starts are instant. Watch progress with `docker compose logs -f tailwind`.

Open http://localhost:8000 - you're running.


## Fully Local Development (without Docker)

Run everything natively - no Docker, no PostgreSQL install. Uses SQLite for the database.

### Prerequisites

- Python 3.12+
- Node.js 20+

### Setup

**1. Clone and configure**

```bash
git clone https://github.com/sevenclickdigital/connektflow-app.git
cd connektflow-app
cp .env.example .env
```

**2. Switch to SQLite**

Open `.env` and replace the `DATABASE_URL` line:

```
DATABASE_URL=sqlite:///db.sqlite3
```

That's it - no database server to install or manage.

**3. Set up Python**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

**4. Set up Tailwind CSS**

```bash
cd theme/static_src
npm install
cd ../..
```

**5. Run database migrations**

```bash
python manage.py migrate
```

**6. Create your admin account**

```bash
python manage.py createsuperuser
```

**7. Start the app (3 terminal tabs)**

Tab 1 - Tailwind watcher:
```bash
cd theme/static_src && npm run start
```

Tab 2 - Django dev server:
```bash
source .venv/bin/activate
python manage.py runserver
```

Tab 3 - Background worker:
```bash
source .venv/bin/activate
python manage.py run_studio_worker
```

Open http://localhost:8000 and log in with the superuser you created.

### Daily workflow (Docker-free)

```bash
source .venv/bin/activate                # activate Python env
python manage.py runserver               # start web server
# (open another tab)
python manage.py run_studio_worker           # start worker
```

> **Note:** SQLite is fine for local development and small deployments. For production or heavy concurrent usage, switch to PostgreSQL.

## Running Tests

```bash
pytest
```

With coverage:

```bash
pytest --cov=apps --cov-report=term-missing
```

## Linting & Type Checking

```bash
ruff check .                             # lint
ruff format --check .                    # format check
mypy apps/ config/ --ignore-missing-imports  # type check
```

Auto-fix lint issues:

```bash
ruff check --fix .
ruff format .
```

## Production Deployment

### Dokploy

First create a **PostgreSQL 16** database in Dokploy's Databases tab and copy its "Internal Connection URL" into `DATABASE_URL`; the stack has no database of its own. Schedule its backups there too.

Then create a *Docker Compose* application in Dokploy and point its "Compose Path" at `docker-compose.dokploy.yml` alone (do not combine it with `docker-compose.yml`). Set the variables above in the Environment tab, including `APP_DOMAIN` (the site's host name): the compose file routes that host to the app with its own Traefik labels, so do not add a Domain for this application in Dokploy. Dokploy's Traefik terminates TLS.

The stack runs a one-shot `migrate` container, `app` and `app-standby` (Gunicorn) and one `worker-<lane>` per lane, all on `dokploy-network` so they reach the database; leave "Isolated Deployments" off, since it moves the stack to a network of its own. With the default `STORAGE_BACKEND=local`, Django serves uploads at `/media/` from the `media_data` volume; switch to `STORAGE_BACKEND=s3` once media volume grows, since Django's static serve has no byte-range support (no video seeking).

Create the first admin with `python manage.py createsuperuser` from the `app` container's terminal in Dokploy.

**Deploying without downtime.** Dokploy's default command (`docker compose up -d --build`) stops every container before it starts any, so the site is down while the migrations run and the server boots. Set this in the application's Advanced → Run Command instead, with the application's name from Dokploy (General tab, e.g. `connektflow-app-abc123`) in place of `APPNAME`:

```
compose -p APPNAME --env-file .env -f docker-compose.dokploy.yml build && docker compose -p APPNAME --env-file .env -f docker-compose.dokploy.yml run --rm migrate && docker compose -p APPNAME --env-file .env -f docker-compose.dokploy.yml up -d --no-deps --wait app-standby && docker compose -p APPNAME --env-file .env -f docker-compose.dokploy.yml up -d --no-deps --wait app && docker compose -p APPNAME --env-file .env -f docker-compose.dokploy.yml up -d --remove-orphans
```

It builds the new image while the old containers serve, runs the migrations (a failure stops here, with the old release still up), replaces `app-standby`, then `app`, then the workers. `app` takes every request and `app-standby` only those that arrive while `app` is out: a container told to stop first reports unhealthy (`deploy/drain.sh`), Traefik moves to the other one, and only then does Gunicorn finish its requests and exit. Every deploy rebuilds one image and replaces every container made from it, so the site and the workers never run different code; the workers are replaced together at the end, and their jobs wait in the queue for those seconds. The command needs a Dokploy that accepts `&&` between `docker compose` commands; an older one refuses it before running anything.

To deploy on every push to `main`, turn on Auto Deploy in the application's General tab (the repository connected through Dokploy's GitHub provider needs nothing else; for another provider, add the webhook URL shown in the Deployments tab to the repository).

**Memory sizing.** Importing the app costs roughly 100 MB before it serves a request, and a warmed Gunicorn worker settles near 200 MB - so the shipped command runs a single threaded worker (`--workers 1 --threads 4`), which fits a 512 MB container with room for media handling. Raise `--workers` only when you raise the memory to match; a rule of thumb is 250 MB per worker. Do **not** add `--max-requests`: gthread stops heartbeating at the start of the request that trips the counter, so the arbiter kills the worker mid-request once `--timeout` (30s) passes - which drops whichever upload happened to be that request, and uploads here can be up to 1 GB. The `worker` process needs the same headroom: it downloads videos to disk and streams them to the platform, and if it is killed mid-publish (an OOM kill, a deploy) the affected post is failed by the confirmation sweep rather than left in limbo.

**A lane per kind of work, a container per lane.** `run_studio_worker` runs a task execution lane per kind of work: publishing (publish and confirmation only), realtime (automatic replies, first comments), inbox, account syncs, e-mail, media (FFmpeg video trims, upload processing, image edits) and everything else, so an hour-long analytics sync never delays an automatic reply or a post. It claims jobs only when their lane is free and keeps the existing database locks, retries, and repeating schedules. Locally it runs every lane in one process; in production each lane runs in its own container (`--scope <lane>`, `worker-<lane>` in `docker-compose.dokploy.yml`), so a crash or a hung worker stops one kind of work only, and the media one is CPU- and memory-capped. A worker whose dispatcher stops going round, or whose task outlives `MAX_RUN_TIME`, exits so its container restarts. Task logs include dispatch delay and execution duration. The default dispatcher poll interval is one second (`--sleep`). With the shipped publisher and web concurrency limits, peak database demand is 32 connections (both web containers counted), so the database must grant at least 35 (`MIN_DATABASE_CONNECTIONS`, held by `apps/publisher/test_connection_budget.py`); the worker logs an error at startup when it grants fewer. PostgreSQL's default is 100.

**`MALLOC_ARENA_MAX`.** glibc gives each thread its own arena (up to 64 MB) capped at `8 x nproc`, and containers report the host's core count, so the cap is effectively unbounded. This app has real thread churn - the publisher builds a fresh pool every 15s and boto3's managed transfer adds ten threads per download - and those arenas are never returned to the OS. `docker-compose.dokploy.yml` sets it to 2 on both `app` and `worker`.

### Restricting Sign-up

A self-hosted install has to be reachable from the internet — that is where
the platforms deliver OAuth callbacks and webhooks — so by default anyone
who finds the domain can create an account. `SIGNUP_MODE` controls that:

| Value | Who may create an account |
|---|---|
| `open` (default) | Anyone. |
| `invite` | Only visitors who followed a valid invitation link. |
| `closed` | Nobody. Create accounts in the Django admin. Invitations can only be sent to people who already have an account. |

```bash
SIGNUP_MODE=invite
```

Applies to both the email form and social logins — guarding only the form
would leave the provider callback open, since `SOCIALACCOUNT_AUTO_SIGNUP`
creates the account there without ever rendering the signup page.

**Signing in is never affected**, including for users who authenticate
through Google: an existing account is connected by email rather than
signed up.

In `invite` mode the invitation must be unaccepted and unexpired, so a
single link cannot be reused indefinitely. Invitations are sent from
**Settings → Members**.

What a visitor who may not sign up sees depends on `CUSTOM_SIGNUP_URL`:

- **Empty:** a "Sign-up is closed" page, and the login page hides its
  "Sign up" link.
- **Set** (e.g. `https://example.com/signup`): they are redirected there —
  from `/accounts/signup/` and from the Google callback alike, before any
  account is created — and the login page's "Sign up" link points there too.
  In `invite` mode, visitors with a valid invitation still get the built-in
  signup. The app refuses to start if the URL points back at its own
  `/accounts/signup/`, which would loop.

Things to expect with a redirect: a new Google user goes through Google's
consent screen before being redirected; someone whose Google email differs
from the email of their existing account counts as new; and an invitee who
opens the link in one browser and signs up in another has no invitation
there.

An unrecognised value stops the app at startup rather than falling back to
a default — a typo that silently leaves sign-up open is the failure worth
being loud about.

## Project Structure

```
connektflow-app/
├── config/
│   ├── settings/              # base, development, production, test
│   ├── urls.py                # Root URL configuration
│   ├── wsgi.py
│   └── asgi.py
├── apps/
│   ├── accounts/              # Custom User model, auth, sessions
│   ├── organizations/         # Organizations
│   ├── workspaces/            # Workspaces (one per brand)
│   ├── members/               # RBAC, invitations, middleware, decorators
│   ├── credentials/           # Platform API credentials (encrypted)
│   ├── social_accounts/       # Connecting accounts, health checks
│   ├── composer/              # Writing posts
│   ├── calendar/              # Calendar, slots, queues
│   ├── approvals/             # Approval workflow
│   ├── publisher/             # Publishing engine
│   ├── client_portal/         # Magic-link access for clients
│   ├── inbox/                 # Conversations, webhooks, replies
│   ├── automations/           # Flow builder for comments and messages
│   ├── contacts/  funnels/    # Contacts and sales funnels
│   ├── tasks/                 # Task board and art requests
│   ├── analytics/             # Metrics sync and reports
│   ├── media_library/         # Media, folders, variants
│   ├── notifications/         # In-app, email and webhook notifications
│   ├── billing/               # Per-workspace billing through Asaas
│   ├── api/  mcp/  api_keys/  oauth_server/   # REST API, MCP server and their auth
│   └── common/                # Shared: encryption, scoped managers, the worker
├── providers/                 # Social platform API modules (one file per platform)
├── templates/                 # Django templates
│   ├── base.html              # Layout with sidebar + nav
│   └── components/            # Reusable HTMX partials
├── static/
│   └── js/                    # Vendored HTMX + Alpine.js
├── theme/                     # django-tailwind theme app
│   └── static_src/
│       ├── src/styles.css     # Tailwind directives
│       └── tailwind.config.js
├── Dockerfile
├── docs/                      # Architecture, features, brand and layout
├── branding/                  # Logo, mascot and design tokens
├── docker-compose.yml         # Dev: app + worker + postgres
├── docker-compose.dokploy.yml # Production (Dokploy)
└── .env.example               # All environment variables
```

> **Settings selection:** The `DJANGO_SETTINGS_MODULE` environment variable controls which settings file Django uses. The defaults are already wired for each context: `manage.py` uses `development`, `wsgi.py`/`asgi.py` use `production`, and `pytest` uses `test` (via `pyproject.toml`). The Docker Compose files also set it explicitly. You only need to override it manually if you want a non-default module for a specific command, e.g. `DJANGO_SETTINGS_MODULE=config.settings.production python manage.py check --deploy`.

## Platform Credentials

To connect social media accounts, you need API credentials from each platform's developer portal. You can set these via environment variables in `.env` (see `.env.example`) or, per organization, through the Django admin at `{APP_URL}/admin/` → **Credentials → Platform credentials** (superuser only). If a platform is configured in both places, the `.env` value takes precedence.

**Admin UI access (superuser only):** The Django admin at `{APP_URL}/admin/` (for example `https://app.example.com/admin/`) is restricted to superuser accounts — only a superuser can view or edit platform credentials there. If you don't already have one, create a superuser, then sign in and open **Credentials → Platform credentials**:

```bash
python manage.py createsuperuser
# Docker: docker compose exec app python manage.py createsuperuser
```

**Redirect URI:** When registering your app on any platform, set the OAuth redirect URI to:

```
{APP_URL}/social-accounts/callback/{platform}/
```

For example, if your `APP_URL` is `https://app.example.com`, the Facebook redirect URI would be `https://app.example.com/social-accounts/callback/facebook/`.

> **TikTok:** use the slug `social1` instead of `tiktok` — TikTok rejects redirect URIs containing their brand name. See the [TikTok](#tiktok) section.

### Meta (Facebook, Instagram, Threads)

Facebook and Instagram share the same Meta app credentials. Threads runs on the same Meta app but uses a **separate app identity** — its own App ID, App Secret, and redirect URI list (steps 6-7 below).

1. Go to [Meta for Developers](https://developers.facebook.com/) and create a new app (type: **Business**)
2. Under **App Settings → Basic**, copy your **App ID** and **App Secret** — the plain ones, for Facebook and Instagram. Once the Threads use case is added this page also lists a **Threads App ID** / **Threads App Secret**; those are a different app identity and belong in the Threads variables in step 7, not here.
3. In the App Dashboard, go to **Use cases** and add the following four use cases. For each use case, click into it and go to **Permissions and features** to add the required optional permissions:

   **Use case: "Manage everything on your Page"** (Facebook)
   - This use case auto-includes `business_management`, `pages_show_list`, and `public_profile`
   - Add these optional permissions: `pages_manage_posts`, `pages_manage_engagement`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_metadata`, `read_insights`

   **Use case: "Messenger from Meta"** (Facebook Messaging)
   - Required to enable the `pages_messaging` permission, which is not available under the "Manage Pages" use case
   - Add the optional permission: `pages_messaging`

   **Use case: "Manage messaging & content on Instagram"** (Instagram)
   - Add these permissions: `instagram_basic`, `instagram_content_publish`, `instagram_manage_comments`, `instagram_manage_insights`, `instagram_manage_messages`, `pages_manage_metadata`, `instagram_manage_contents`
   - `instagram_manage_contents` deletes published Instagram posts from Connekt Flow. The Instagram login always asks for it, so the app must carry it: Facebook Login refuses the whole dialog over a scope the app was not given. Accounts connected before the app had it reconnect to grant it. Serving other businesses needs Advanced Access (App Review, with a screencast of a post being deleted)

   **Use case: "Access the Threads API"** (Threads)
   - This use case auto-includes `threads_basic`
   - Add these optional permissions: `threads_content_publish`, `threads_manage_insights`, `threads_manage_replies`, `threads_read_replies`, `threads_delete` (the sign-in asks for all of them, so one missing here makes Threads refuse the connection)
   - `threads_delete` deletes published Threads posts from Connekt Flow. Profiles connected before the app had it reconnect to grant it.
   - For replies to reach the inbox at once: under the use case's **Settings**, add the sub-use case **Get real-time notifications with Threads Webhooks**, set the callback URL to `https://your-domain.com/webhooks/threads/` with the verify token in `THREADS_WEBHOOK_VERIFY_TOKEN` (it defaults to `FACEBOOK_WEBHOOK_VERIFY_TOKEN`), and subscribe to the **`replies`** field of the *moderate* topic. Meta delivers these only once the Threads permissions have advanced access (App Review) and never for a private profile; until then, and as a fallback, replies arrive by the 5-minute poll.

4. Under **Facebook Login → Settings → Valid OAuth Redirect URIs**, add the following redirect URIs:
   ```
   {APP_URL}/social-accounts/callback/facebook/
   {APP_URL}/social-accounts/callback/instagram/
   ```
   > **Threads is separate.** Its callback does **not** belong here — the Threads use case keeps its own redirect URI list. See step 7.
   Under **App settings → Basic → User data deletion**, choose **Data deletion callback URL** and enter `{APP_URL}/data-deletion/`. Facebook POSTs a signed request there when someone asks for their data to be deleted; the app removes the Pages and Instagram profiles that person granted and answers with a confirmation code. The same address opened in a browser is the instructions page.
5. **Webhooks (required for the inbox).** In the App Dashboard, go to **Webhooks** (also reachable via **Use cases → Manage everything on your Page → Webhooks**) and subscribe to the **Page** object:
   - **Callback URL:** `{APP_URL}/webhooks/facebook/`
   - **Verify token:** the value of `FACEBOOK_WEBHOOK_VERIFY_TOKEN` from your `.env` (any random string; generate one and set the env var before clicking *Verify and save*)
   - After verification, subscribe to the `feed`, `mention`, and `messages` fields. `feed` is what carries comments on your Page's posts.

   > **This step is easy to miss and fails silently.** Connecting a Page subscribes it to your app automatically, so the account shows as healthy either way — but without the callback URL configured here, Meta never delivers anything. Comments then arrive only through the 5-minute polling fallback, and mentions not at all. Run `python manage.py diagnose_facebook --account-id <uuid>` to check.

   **If you connect Instagram through this Facebook app, also subscribe to the `Instagram` object** on the same Webhooks page:
   - **Callback URL:** `{APP_URL}/webhooks/facebook/` (the same endpoint — it handles both platforms)
   - Subscribe to the `comments`, `mentions`, and `messages` fields.

   > `comments` and `mentions` belong to the **Instagram** object, not the Page — a Page accepts only its own fields (`feed`, `mention`, `messages`, …). The app subscribes the Instagram *account* automatically on connect, but the object-level configuration here can only be done in the dashboard. Without it, Instagram comments arrive only via the 5-minute poll and mentions not at all.
6. Set the environment variables:
   ```
   PLATFORM_FACEBOOK_APP_ID=your-app-id
   PLATFORM_FACEBOOK_APP_SECRET=your-app-secret
   # Optional: Facebook Login for Business configuration ID for agency/multi-business onboarding
   PLATFORM_FACEBOOK_CONFIG_ID=your-configuration-id
   FACEBOOK_WEBHOOK_VERIFY_TOKEN=your-random-verify-token
   ```
   When `PLATFORM_FACEBOOK_CONFIG_ID` is set, Facebook and the Facebook-login
   Instagram connector use that Login for Business configuration instead of
   sending an ad-hoc `scope` list. Configure the required permissions and asset
   selection in Meta's configuration, and include every business whose Pages
   should be available to the login.
   Include `instagram_manage_messages` and `pages_manage_metadata` in that
   configuration too; changing the code's scope list does not change Meta's configuration.
7. **Threads:** the "Access the Threads API" use case gets its own App ID, App Secret, and redirect URIs. Go to **Use cases → Access the Threads API → Settings** and add the Threads redirect URI:
   ```
   {APP_URL}/social-accounts/callback/threads/
   ```
   Then copy the **Threads App ID** and **Threads App Secret** (also listed under **App settings → Basic**, alongside — and different from — your Facebook App ID) and set:
   ```
   PLATFORM_THREADS_APP_ID=your-threads-app-id
   PLATFORM_THREADS_APP_SECRET=your-threads-app-secret
   ```
   On the same Settings page, fill in the two callbacks Threads sends about a person's grant. Both are signed with the Threads App Secret:
   ```
   Uninstall Callback URL: {APP_URL}/webhooks/threads/deauthorize/
   Delete Callback URL:    {APP_URL}/webhooks/threads/data-deletion/
   ```
   The first marks that person's connection as needing a reconnect; the second deletes it with its stored data and answers with a confirmation code the person can check at `{APP_URL}/exclusao-de-dados/?code=…`.

   These have no fallback: until both are set, Threads shows as **Not Configured** on the connect page. Sending the Facebook App ID to Threads fails with error `4476002`.
8. **Meta Ads** (sidebar → Ads) signs in through the same app (`PLATFORM_FACEBOOK_APP_ID` / `_SECRET`). Add the use case **"Create & manage ads with Marketing API"** (`MARKETING_API_ADS_MANAGEMENT`). It brings `ads_management`, `ads_read`, `business_management`, `pages_read_engagement`, `pages_show_list` and the *Marketing API Access Tier* feature; under its **Permissions and features**, also add the optional `pages_manage_ads`, which creating an ad as the Page needs. Then add this redirect URI under **Facebook Login → Settings → Valid OAuth Redirect URIs**:
   ```
   {APP_URL}/ads/meta/callback/
   ```
   With a Login for Business configuration, create a separate one carrying those permissions and set `PLATFORM_META_ADS_CONFIG_ID`; the Pages one (`PLATFORM_FACEBOOK_CONFIG_ID`) has none of them and is not reused. The Marketing API runs on the same Graph version as Facebook (`providers/meta_ads.py` imports it from `providers/facebook.py`).

### Meta App Review: permissions and features to request

Everything above works for people with a role on the app (admin, developer, tester) while it is in development mode. To serve other businesses, the app needs **business verification** and **Advanced Access** for each permission it uses, granted in **App Review**. Some screens also need a *feature*, which is requested separately and is not a permission: the code cannot work around a missing one, and the screen that depends on it shows the reason Meta gave instead of failing silently.

| What to request | Type | Used by | Without it |
|---|---|---|---|
| Permissions in step 3 (Facebook, Messenger, Instagram, Threads) | Advanced Access | Publishing, inbox, analytics | Only app roles can connect accounts |
| **Page Public Metadata Access** | Feature | Composer place picker: the Facebook post's place and the Instagram location (`/pages/search`) | The picker says the search isn't enabled; posts go out without a place |
| **Instagram Public Content Access** | Feature | Radar → Instagram research → Hashtags (`ig_hashtag_search`, `top_media`, `recent_media`) | The Hashtags tab says the search isn't enabled |
| **Human Agent** | Feature | Replying to a Messenger / Instagram DM between 24 hours and 7 days after the customer wrote | Replies close at 24 hours; see [Instagram DMs and reply windows](#instagram-dms-and-reply-windows) |
| `whatsapp_business_management`, `whatsapp_business_messaging` | Advanced Access | WhatsApp | See [WhatsApp](#whatsapp-cloud-api-via-embedded-signup) |
| `ads_management`, `ads_read`, `pages_manage_ads` + **Ads Management Standard Access** | Advanced Access / Feature | Meta Ads (step 8) | Only app roles can connect; Standard Access lifts the development-tier Marketing API rate limits |

These need **no new request**, only the permissions already in step 3 and the Instagram webhook fields in step 5:

- Instagram collaborators, tagged people, Reel cover and "show on profile grid" when publishing (`instagram_content_publish`).
- Instagram mentions in the inbox with their real text, replies to them through `/{ig-user-id}/mentions`, and posts that tag the account (`/tags`, filed as *Tag*) (`instagram_basic`, `instagram_manage_comments`, `pages_read_engagement`; webhook field `mentions`). Meta lets no one reply to a post the account was only tagged in.
- Radar → Instagram research → Watched profiles, through Business Discovery (`instagram_basic`, `instagram_manage_insights`, `pages_read_engagement`). Only business and creator accounts can be read.
- Facebook feed posts with up to 15 photos, and a place on Facebook Reels (`pages_manage_posts`). Meta does not let this app create Page albums, so there is no larger set.

Limits Meta applies whatever is approved: 30 distinct hashtags per Instagram account in a rolling 7 days; up to 3 collaborators and 20 tagged people per Instagram post.

For the review itself, record each screen the request is for, end to end: for Page Public Metadata Access, searching a place in the composer and the published post showing it; for Instagram Public Content Access, a hashtag search in the Radar and opening a result on Instagram.

### Instagram DMs and reply windows

Both Instagram connectors receive DMs and supported incoming media in the unified
inbox and send text replies. The Facebook Login connector uses the selected
Page's token and ID for conversations and sending, while incoming webhook entries
identify the Instagram account. The app adds `messages` to that Page's existing
subscription without replacing Facebook feed/mention fields.

For Facebook Login Instagram messaging, the login needs `instagram_manage_messages`
and `pages_manage_metadata`, a linked professional account, and the Page's
`MESSAGING` task. In Instagram, enable **Settings → Messages and story replies →
Message controls → Connected tools → Allow access to messages**. Reconnect existing
accounts after adding permissions, including permissions in any Login for Business
configuration. Missing DM permissions do not disable publishing or comment polling.

Self-hosted installations must configure the required permissions and access
levels on their own Meta apps.

When `PLATFORM_FACEBOOK_CONFIG_ID` is set, Facebook Login for Business gets its
permissions from Meta's configuration rather than the OAuth scope list. Include
`instagram_manage_messages` and `pages_manage_metadata` in that configuration;
changing the code's scope list does not change Meta's configuration.

For external customers, complete Meta App Review, the required Advanced Access,
and business verification. Prepare a review recording showing login and account
selection, a customer DM appearing in the inbox, an incoming attachment, a text reply,
and receipt of that reply in Instagram. Configure the Instagram object's `messages`
field and callback in the Meta dashboard; the Page subscription alone does not
configure the app-level callback.

REST/MCP sends use the 24-hour window measured from the customer's latest verified
message to that account. They may save drafts after that window closes. A person
can review and send from the web inbox for up to seven days only after Meta approves
**Human Agent** access and an administrator enables the matching app setting:

- `PLATFORM_FACEBOOK_HUMAN_AGENT_ENABLED=true` for Facebook Messenger and Instagram via Facebook Login.
- `PLATFORM_INSTAGRAM_HUMAN_AGENT_ENABLED=true` for Instagram Direct.
- For organization credentials, set `human_agent_enabled` to `true` on the applicable platform's credential JSON.

These settings default to false. Do not enable them before approval. No endpoint
or MCP argument can declare a programmatic reply human-operated. After seven days,
or when the message timestamp cannot be verified, wait for a new customer message.

After deployment, apply migrations and check each affected connection:

```sh
python manage.py migrate
python manage.py diagnose_instagram_messages --account-id <uuid> --refresh-scopes
python manage.py subscribe_webhooks --platform instagram --retry-failed
```

The diagnostic command does not send DMs; `--refresh-scopes` saves the verified
permission result. Reconnect any account with missing grants before retrying its
subscription. Live verification should cover text and media reception, a text
reply within 24 hours, duplicate/echo suppression, and an approved human support
reply after 24 hours. Incoming media URLs may expire; open Instagram if an
attachment cannot load. Outgoing media and new automated reply workflows are not
included.

### WhatsApp (Cloud API, via Embedded Signup)

WhatsApp is a messaging-only channel: it never appears in the composer, calendar, analytics or automations. A workspace connects a business phone number from **Social Accounts** through Meta's **Embedded Signup** popup (`templates/social_accounts/partials/_whatsapp_signup.html`), which hands back the WhatsApp Business Account (WABA), the phone number and a code the server exchanges for a business token (`providers/whatsapp.py`). The Cloud API has no endpoint that lists past messages, so **messages arrive only through the webhook**.

It runs on the same Meta app as Facebook by default.

1. **Partner status.** Embedded Signup is only offered to apps of a **Tech Provider** (or Solution Partner). In the App Dashboard, add the **WhatsApp** use case ("Connect with customers through WhatsApp") and complete the Tech Provider onboarding it asks for, including **business verification** of the business portfolio that owns the app. Onboarding more than 200 businesses a week requires becoming a Meta Business Partner.
2. **Permissions.** Add `whatsapp_business_management` and `whatsapp_business_messaging` to the use case, and request **Advanced Access** for both in App Review. In development mode only people with a role on the app can complete the signup.
3. **Allowed domains.** Under **Facebook Login for Business → Settings → Client OAuth settings**, set *Client OAuth login*, *Web OAuth login*, *Enforce HTTPS*, *Embedded Browser OAuth Login*, *Use Strict Mode for redirect URIs* and **Login with the JavaScript SDK** to **Yes**, and add your domain (HTTPS only) to both **Allowed domains for the JavaScript SDK** and **Valid OAuth Redirect URIs**. Without it the popup opens but never returns the WABA and phone number.
4. **Configuration.** Under **Facebook Login for Business → Configurations**, create one from the template *WhatsApp Embedded Signup Configuration With 60 Expiration Token* (or a custom one with the login variation **WhatsApp Embedded Signup**), product **WhatsApp Cloud API**, asset **WhatsApp accounts** only, and the two permissions above. Copy its **Configuration ID**.
5. **Webhook.** On **Webhooks**, choose the **WhatsApp Business Account** object:
   - **Callback URL:** `{APP_URL}/webhooks/whatsapp/`
   - **Verify token:** `WHATSAPP_WEBHOOK_VERIFY_TOKEN` (falls back to `FACEBOOK_WEBHOOK_VERIFY_TOKEN`)
   - Subscribe to **`messages`** (incoming messages and delivery/read statuses) and **`account_update`**, which Meta requires for Embedded Signup. The app subscribes each connected WABA to the app itself (`/subscribed_apps`) and registers the number on the Cloud API if it isn't yet.
6. Set the environment variables:
   ```
   # Optional: only when WhatsApp runs on a different Meta app than Facebook
   PLATFORM_WHATSAPP_APP_ID=
   PLATFORM_WHATSAPP_APP_SECRET=
   # Required: the Embedded Signup configuration ID from step 4
   PLATFORM_WHATSAPP_CONFIG_ID=your-configuration-id
   WHATSAPP_WEBHOOK_VERIFY_TOKEN=your-random-verify-token
   ```

What the app does and doesn't do once connected: replies are free text within **24 hours** of the customer's last message (`apps/inbox/reply_policy.py`); after that WhatsApp delivers only approved **template messages**, so the reply box explains why it is closed and offers **Send a template**, which opens a window with the number's approved templates, the chosen one's whole text and a field per variable of that text, and sends it (with the window open too). A number already in use in the WhatsApp Business app needs the *Coexistence* onboarding, which this flow does not enable.

> **Embedded Signup version.** The popup opens **v5** (`providers.whatsapp.EMBEDDED_SIGNUP_VERSION`, sent as `extras.version`); v5 takes its products from the Facebook Login for Business configuration, so the configuration in step 4 must have **WhatsApp Cloud API** selected. It switches off v5's default onboarding of numbers already in the WhatsApp Business app (*Coexistence*), which this integration doesn't support, and reads the account from `messaging_account_ids` (v5's name for the former `waba_id`). Meta's [versions table](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/versions): v2 and v3 retired on 15 October 2026 (requests for them are served as v4); v4 (8 Oct 2025) and v5 (20 Oct 2026) have no end date announced yet.

> **Connected, but no message arrives.** When the WhatsApp account already has another responder (another partner's app, a Meta Business Agent), Meta's **Conversation Routing** delivers each incoming message only to the primary responder of its entry point, and a partner that joins through Embedded Signup does not replace the current one. Nothing reaches `/webhooks/whatsapp/`, and nothing fails on our side. Only the business that owns the number can change it, in Meta Business Suite → WhatsApp accounts → the number → **Conversation routing** → **Manage**: set *Customer sends a message* to the business portfolio that owns this app. A conversation already open stays with its previous owner for 24 hours. There is no API to change the routing ([Meta's guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/conversation-routing/overview)).

### Instagram (Direct, via Instagram Login)

> **Hidden from the connect page.** Migration `0026_hide_instagram_login_platform` sets `PlatformVisibility.is_visible = False` for `instagram_login`. The API itself is alive - Meta serves the Instagram API with Instagram Login and has announced no retirement date - but the **App Dashboard setup for it is gone**. Apps created after the Unified Login rollout see only *API setup with Unified login* and *API setup with Facebook login*, so there is nowhere to read the **Instagram App ID** that `PLATFORM_INSTAGRAM_APP_ID` needs, and the card can never leave the "Not configured" state. Steps 1-6 below only apply to an older app that still exposes the Instagram Login setup panel.
>
> Going forward, the path that keeps the "no Facebook Page required" promise is the **Instagram API with Unified Login**. It is not a drop-in swap for `providers/instagram_login.py`: the host moves to `graph.facebook.com`, permissions move from `instagram_business_*` to `instagram_*`, onboarding runs through a `config_id`, and the token becomes a Business Integration System User Access Token scoped to the client's business portfolio. The provider is kept as the starting point for that work; to re-expose the card, flip `is_visible` back on in the admin.

The Instagram (Direct) connector uses the **Instagram API with Instagram Login** - a separate OAuth flow from the Facebook Login-based Instagram connector above. It works with **Professional** Instagram accounts (Business or Creator) **without** requiring a linked Facebook Page.

> **Account-type requirement:** Personal Instagram accounts have no API access since the Instagram Basic Display API was retired on 2024-12-04. Users must convert their account to Professional first (free, in IG Settings → *Account type and tools* → *Switch to professional account*).

1. In the same Meta app, go to **Use cases** and add the **"Instagram API"** use case
2. Under **API setup with Instagram Login**, note your **Instagram App ID** and **Instagram App Secret** (these are different from your Facebook App ID/Secret)
3. Go to **Permissions and features** and add the required permissions:
   - `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_comments`, `instagram_business_manage_messages`, `instagram_business_manage_insights`
4. Under **API setup with Instagram Login → Step 4: Set up Instagram business login**, click **Set up** and add the redirect URI (must match exactly, including the trailing slash):
   ```
   {APP_URL}/social-accounts/callback/instagram_login/
   ```
5. Under **API setup with Instagram Login → Step 3: Configure webhooks**, set:
   - **Callback URL:** `{APP_URL}/webhooks/instagram_login/`
   - **Verify token:** the value of `INSTAGRAM_LOGIN_WEBHOOK_VERIFY_TOKEN` from your `.env` (any random string; generate one and set the env var before clicking Verify and save). After verification, subscribe to the `messages`, `comments`, and `mentions` fields.
6. Set the environment variables:
   ```
   PLATFORM_INSTAGRAM_APP_ID=your-instagram-app-id
   PLATFORM_INSTAGRAM_APP_SECRET=your-instagram-app-secret
   INSTAGRAM_LOGIN_WEBHOOK_VERIFY_TOKEN=your-random-verify-token
   ```

### LinkedIn

Connekt Flow supports two LinkedIn paths. Pick whichever your LinkedIn dev app can obtain - or both, on separate apps.

**Path A - Personal-only (any individual developer can do this):**

1. Go to the [LinkedIn Developer Portal](https://developer.linkedin.com/) and create a new app (no Company Page verification required).
2. Under **Products**, request access to (both auto-approved):
   - **Sign In with LinkedIn using OpenID Connect**
   - **Share on LinkedIn**
3. Under **Auth**, add the redirect URI:
   ```
   {APP_URL}/social-accounts/callback/linkedin_personal/
   ```
4. Scopes: `openid`, `profile`, `email`, `w_member_social`.
5. Set the environment variables:
   ```
   PLATFORM_LINKEDIN_PERSONAL_CLIENT_ID=your-client-id
   PLATFORM_LINKEDIN_PERSONAL_CLIENT_SECRET=your-client-secret
   ```

> **Limitations of Path A:** access tokens last ~60 days and LinkedIn does not issue refresh tokens for these scopes - users must manually reconnect every ~60 days. Inbox / comment-reading is not available for personal accounts on this path.

**Path B - Company Pages (also enables full Personal features):**

1. Go to the [LinkedIn Developer Portal](https://developer.linkedin.com/) and create a new app.
2. Verify the app's association with a LinkedIn Company Page.
3. Under **Products**, request access to:
   - **Community Management API** *(restricted - requires LinkedIn review)*
4. Under **Auth**, add **both** redirect URIs:
   ```
   {APP_URL}/social-accounts/callback/linkedin_personal/
   {APP_URL}/social-accounts/callback/linkedin_company/
   ```
5. Scopes:
   - **Personal:** `r_basicprofile`, `w_member_social`, `r_member_social`
   - **Company:** `r_basicprofile`, `w_member_social`, `w_organization_social`, `r_organization_social`, `rw_organization_admin`
6. Set the environment variables:
   ```
   PLATFORM_LINKEDIN_COMPANY_CLIENT_ID=your-client-id
   PLATFORM_LINKEDIN_COMPANY_CLIENT_SECRET=your-client-secret
   ```

If you set only the Path B (Company) credentials, Connekt Flow automatically reuses them for personal connections too - refresh tokens (365-day) and inbox both work. You only need Path A vars if you have a separate Personal-only app.

> **Note:** "Sign In with LinkedIn using OpenID Connect" / "Share on LinkedIn" and "Community Management API" are **mutually exclusive** on a single LinkedIn app. You need separate apps for Path A and Path B.

> **Backwards compatibility:** the legacy `PLATFORM_LINKEDIN_CLIENT_ID` / `PLATFORM_LINKEDIN_CLIENT_SECRET` env vars are still honored as a fallback for both `linkedin_personal` and `linkedin_company` - existing self-hosters keep working without changes. The legacy credentials are assumed to be CM-approved; if your legacy app is OIDC-only, migrate it to `PLATFORM_LINKEDIN_PERSONAL_*`.

### TikTok

1. Go to the [TikTok Developer Portal](https://developers.tiktok.com/) and create a new app
2. Add the products **Login Kit** and **Content Posting API**
3. Configure the redirect URI — use `social1`, not `tiktok` (TikTok rejects URIs containing their brand name):
   ```
   {APP_URL}/social-accounts/callback/social1/
   ```
4. Required scopes: `user.info.basic`, `video.publish`, `video.upload`, `video.list`
5. Note: TikTok uses **Client Key** (not Client ID). Copy the **Client Key** and **Client Secret** from your app dashboard
6. Set the environment variables:
   ```
   PLATFORM_TIKTOK_CLIENT_KEY=your-client-key
   PLATFORM_TIKTOK_CLIENT_SECRET=your-client-secret
   ```
7. For production review, record the demo video against a TikTok **Sandbox** showing every requested scope in use.

### Google (YouTube, Google Business Profile)

YouTube and Google Business Profile share the same Google Cloud credentials.

YouTube analytics uses native channel reports: views, total watch time, average
percentage viewed, likes, comments, shares and subscribers gained. The 7/30/90-day
windows follow Pacific calendar dates and end yesterday. Missing reports remain
unavailable; daily chart gaps are not reconstructed from lifetime totals. YouTube
engagement rates are not calculated. Headline averages come from the whole-period
report rather than averages of daily percentages.

Existing YouTube connections keep their grants and do not require a migration
reconnect. New connections and voluntary renewals record the user who authorized
them. Disconnecting YouTube, deleting that recorded authorizing user, or requesting
organization deletion immediately removes YouTube connections and copied API data,
including comment and publish-error notification copies. Original authored posts
and uploaded media remain; other organization data keeps its 14-day deletion grace
period. Cancelling organization deletion requires reconnecting YouTube.

The daily YouTube compliance worker checks authorization and retained video
existence in every connection status, including videos older than 90 days. Copied
profiles/comments are refreshed by day 25 and removed by day 29 if retrieval still
fails. Authorized statistical history is retained for 180 days; current lifetime
statistics also require verified authorization and video existence. Revocation is
attempted after local cleanup commits; transient failures use an encrypted outbox
that expires after seven days.

Automatic age-based enforcement defaults to off until staging counts and worker
execution have been reviewed (`YOUTUBE_COMPLIANCE_ENFORCEMENT=false`). Explicit
deletion requests and confirmed permanent grant rejection still trigger immediate
cleanup. See [the YouTube compliance rollout checklist](docs/platforms/google/youtube-compliance-rollout.md)
before enabling enforcement. Intelligence is outside this remediation.

1. Go to the [Google Cloud Console](https://console.cloud.google.com/) and create a new project (or select an existing one)
2. Enable the following APIs under **APIs & Services → Library**:
   - **YouTube Data API v3** (for YouTube)
   - **YouTube Analytics API** (for native YouTube channel reports)
   - **My Business Account Management API**, **My Business Business Information API**, and **Google My Business API** (for Google Business Profile)
3. Go to **APIs & Services → Credentials** and create an **OAuth 2.0 Client ID** (type: Web application)
4. Add the following redirect URIs under **Authorized redirect URIs**:
   ```
   {APP_URL}/social-accounts/callback/youtube/
   {APP_URL}/social-accounts/callback/google_business/
   ```
5. Copy the **Client ID** and **Client Secret**
6. Required scopes:
   - **YouTube:** `https://www.googleapis.com/auth/youtube.upload`, `https://www.googleapis.com/auth/youtube.readonly`, `https://www.googleapis.com/auth/youtube.force-ssl`, `https://www.googleapis.com/auth/yt-analytics.readonly`
   - **Google Business Profile:** `https://www.googleapis.com/auth/business.manage`
7. Set the environment variables:
   ```
   PLATFORM_GOOGLE_CLIENT_ID=your-client-id
   PLATFORM_GOOGLE_CLIENT_SECRET=your-client-secret
   ```

### Pinterest

1. Go to the [Pinterest Developer Portal](https://developers.pinterest.com/) and create a new app
2. Under your app settings, add the redirect URIs (the second one is Pinterest Ads):
   ```
   {APP_URL}/social-accounts/callback/pinterest/
   {APP_URL}/ads/pinterest/callback/
   ```
3. Copy the **App ID** and **App Secret**
4. Required scopes: `user_accounts:read`, `boards:read`, `boards:write`, `pins:read`, `pins:write`, and `ads:read`, `ads:write` for Pinterest Ads (whose sign-in also asks `pins:read`, `pins:write`, `boards:read` and `boards:write`, to create the ad-only pin of an uploaded image)
5. Set the environment variables:
   ```
   PLATFORM_PINTEREST_APP_ID=your-app-id
   PLATFORM_PINTEREST_APP_SECRET=your-app-secret
   ```

### X

1. In the [X Developer Portal](https://developer.x.com/), create a project and an app. Publishing needs a paid API tier with write access (Basic or higher); the Free tier cannot create posts with media.
2. Under **User authentication settings**, enable **OAuth 2.0**, choose **Web App, Automated App or Bot** (a confidential client) and set **App permissions** to **Read and write**.
3. Add the callback URI:
   ```
   {APP_URL}/social-accounts/callback/x/
   ```
4. Copy the OAuth 2.0 **Client ID** and **Client Secret** (not the API Key / Secret, which are OAuth 1.0a).
5. Scopes requested: `tweet.read`, `tweet.write`, `users.read`, `media.write`, `offline.access`
6. Set the environment variables:
   ```
   PLATFORM_X_CLIENT_ID=your-client-id
   PLATFORM_X_CLIENT_SECRET=your-client-secret
   ```

Posts take up to 280 characters and either up to 4 photos or one video or GIF. Analytics read each post's public metrics (impressions, likes, replies, reposts, bookmarks) and the follower count.

### Bluesky

No developer app registration needed. Users connect by entering their Bluesky handle and an **App Password**:

1. Log in to [Bluesky](https://bsky.app/)
2. Go to **Settings → Privacy and Security → App Passwords**
3. Create a new app password and use it when connecting your account in Connekt Flow

### Mastodon

No developer app registration needed. Connekt Flow automatically registers an OAuth application on each Mastodon instance when a user connects their account. Users just need to enter their instance URL (e.g., `mastodon.social`).

### DEV.to

No developer app registration needed. Users connect by entering a personal **API key**:

1. Log in to [DEV.to](https://dev.to/) and open **[Settings → Extensions](https://dev.to/settings/extensions)**
2. Under **DEV Community API Keys**, enter a description (e.g. `Connekt Flow`) and click **Generate API Key**
3. Copy the generated key and paste it when connecting your account in Connekt Flow

Posts publish as DEV.to articles (title + Markdown body). The key can be revoked at any time from the same settings page.

## Inbox: Backfill Historical Messages

See the [Supported Platforms](#supported-platforms) matrix above for per-platform inbox capabilities.

An account connected in the app starts with an empty inbox; the person can bring the older messages in with **Import history** in the account's menu on the Social Accounts page. From the command line, to import historical messages (e.g., from the last 7 days):

```bash
python manage.py backfill_inbox --days 7
```

Options:
- `--days N` - Number of days to backfill (default: 7)
- `--platform NAME` - Only backfill a specific platform (e.g., `facebook`, `youtube`, `linkedin`, `tiktok`)
- `--account-id UUID` - Only backfill a specific account

For Facebook this recovers comments on the Page's posts from the last 30 days — useful after fixing a webhook that was never delivering, since comments missed while it was broken are otherwise invisible:

```bash
python manage.py backfill_inbox --platform facebook --days 30
```

## Inbox: Diagnosing a Facebook Page That Receives Nothing

When a Page's comments never reach the inbox, or a post's first comment never appears, the cause is usually a permission that was not granted or a webhook that was never configured — neither of which is visible from inside the app. Ask Meta directly:

```bash
python manage.py diagnose_facebook --account-id <uuid>
```

It reports the token's granted scopes (a missing `pages_manage_engagement` is why first comments fail), which app is subscribed to the Page and to which fields (`feed` is what carries comments), and whether comments are readable at all. Add `--subscribe` to repair a missing Page subscription in place, or `--json` for output to paste into an incident.

## API & MCP for Agents

Connekt Flow ships a REST API and an MCP (Model Context Protocol) server so agents and scripts can read analytics, manage media, and create or schedule posts. Both share the same authentication, permission model, rate limits, and audit log. Pick whichever protocol fits your client.

**Base URL:** `{APP_URL}/api/v1/` (e.g. `https://your-studio.example.com/api/v1/`)

### Authentication

Issue an API key from **Organization → API Keys**. Keys are workspace-scoped, can be allowlisted to specific social accounts, and inherit a subset of the issuer's workspace permissions. Revocation takes effect immediately. Send the key as a Bearer token:

```
Authorization: Bearer bb_studio_...
```

Also send a `User-Agent` header naming your client (e.g. `User-Agent: my-agent/1.0`). When Cloudflare fronts the deployment, its Browser Integrity Check (on by default) rejects Python's standard-library default (`Python-urllib/3.x`) with `403` and a plain-text `error code: 1010` body before the request reaches the app. Any value of your own gets through; `requests`, `httpx`, curl, and Node clients already send one that does.

Permission keys: `create_posts`, `publish_directly`, `upload_media`, `view_analytics`, `use_inbox`, `reply_from_inbox`. Each endpoint requires the relevant permission; missing permissions return `403`.

### Rate Limits

| Scope | Limit |
|---|---|
| Per-key writes | 120 / min |
| Per-key reads | 300 / min |
| Per-workspace aggregate | 1000 / min |
| Per-key calls, all kinds | 1,000 / hour |
| Per-key calls, all kinds | 20,000 / day |

The hourly and daily caps count REST and MCP calls together (every JSON-RPC message, including `ping` and `tools/list`), over fixed UTC hours and UTC days. Calls refused with `429` don't count against them. An MCP batch counts each of its entries against the per-minute write limits, and as one call in the hourly and daily caps. Rate-limit responses (`429`) include a `tier` (`per_key_hourly`, `per_key_daily`, …) and `Retry-After`, `X-RateLimit-Limit`, and `X-RateLimit-Remaining` headers; for the hourly and daily caps `Retry-After` is the time until the window resets.

Don't poll faster than the data changes. The app syncs the inbox every 5 minutes and analytics every hour, so `GET /inbox/` more often than every 5 minutes, or analytics more often than hourly, returns the same data and spends your budget.

### REST Endpoints

| Method | Path | Purpose | Permission |
|---|---|---|---|
| `GET` | `/me` | Inspect caller scope and workspace permissions | — |
| `GET` | `/accounts` | List connected social accounts | — |
| `POST` | `/posts` | Create a draft or scheduled post | `create_posts` (+ `publish_directly` to schedule) |
| `GET` | `/posts/{post_id}` | Read a single post | — |
| `PATCH` | `/posts/{post_id}` | Update draft fields | `create_posts` |
| `POST` | `/posts/{post_id}/schedule` | Schedule a draft | `create_posts` + `publish_directly` |
| `POST` | `/posts/{post_id}/cancel` | Revert a scheduled post to draft | `create_posts` |
| `GET` | `/analytics/accounts/{account_id}` | Channel analytics summary (7/30/90-day window) | `view_analytics` |
| `GET` | `/analytics/posts/{post_id}` | Post analytics with per-platform metrics | `view_analytics` |
| `POST` | `/media` | Upload a media file (multipart) | `upload_media` |
| `GET` | `/media/{media_asset_id}` | Retrieve a media asset | — |
| `GET` | `/media` | List media assets (filter, paginate) | — |
| `GET` | `/inbox` | List inbox messages (filter by status/type/account, paginate) | `use_inbox` |
| `GET` | `/inbox/{message_id}` | Read one inbox message with its reply thread | `use_inbox` |
| `POST` | `/inbox/{message_id}/replies` | Draft a reply (set `send: true` to deliver it now) | `use_inbox` (+ `reply_from_inbox` to send) |
| `PATCH` | `/inbox/replies/{reply_id}` | Edit a draft reply | `use_inbox` |
| `POST` | `/inbox/replies/{reply_id}/send` | Deliver a draft reply to the platform | `reply_from_inbox` |
| `DELETE` | `/inbox/replies/{reply_id}` | Discard a draft reply | `use_inbox` |
| `POST` | `/mcp` | JSON-RPC 2.0 endpoint for MCP clients | — |

Post creation, media uploads, and inbox reply creation accept `idempotency_key` (or `Idempotency-Key` header) for safe retries.

For inbox reply creation, reuse the same key and request to replay the original response without creating or sending another reply. A failed create-and-send response is replayed too; retrieve the retained failed reply from the message thread and retry delivery via `/inbox/replies/{reply_id}/send`.

### MCP Tools

The MCP server lives at `POST {APP_URL}/mcp` (the same endpoint also answers at `/api/v1/mcp`, among the API routes) and speaks JSON-RPC 2.0 over Streamable HTTP. It implements the standard `initialize`, `tools/list`, `tools/call`, and `ping` methods.

**Tools by area.** `tools/list` publishes `list_brands` and two tools per area of the app, one that reads and one that writes: `posts_read` / `posts_write`, `media_read` / `media_write`, `inbox_read` / `inbox_write`, `analytics_read`, `tasks_read` / `tasks_write`, `ideas_read` / `ideas_write`, `brand_profile_read` / `brand_profile_write`. Each runs the actions of its area, called as `{"action": "list_tasks", "arguments": {…}, "brand_id": "…"}`. The tool that reads is the way into an area: called with no action it answers with what the brand has there now (the task board, the newest posts, the channels…), every action of the area with its fields, the writing ones included, and the steps of the area's usual requests, so one call tells an agent what there is and what it can do next. Action `help` answers with the actions and the steps alone. An action also stays callable by its own name. Actions:

| Action | Purpose | Permission |
|---|---|---|
| `list_brands` | List the brands the connection can work on, with the permissions held in each. Takes no `brand_id` | — |
| `list_accounts` | List the channels (connected social accounts) of the brand that the connection can act on | — |
| `create_draft` | Create a draft post (caption, title, media, first comment, optional proposed publish time) | `create_posts` |
| `schedule_post` | Create and schedule a post in one step | `create_posts` + `publish_directly` |
| `schedule_draft` | Schedule an existing draft | `create_posts` + `publish_directly` |
| `get_post` | Retrieve a post with aggregate status and per-platform state | — |
| `list_posts` | List posts newest-first, with optional status filter and cursor pagination | — |
| `cancel_post` | Revert a scheduled post back to draft | `create_posts` |
| `search_media` | Find media assets by query, type, tags, or folder | — |
| `get_media` | Retrieve a single media asset by ID | — |
| `upload_media` | Upload a file written inside the call as base64 (≤ 1 MB raw; in practice a file of a few kilobytes). Any other file takes `request_media_upload` | `upload_media` |
| `request_media_upload` | First step of an upload from disk: takes the file's name and what is saved with it (title, alt text, tags, folder), which is the one table the user approves, and returns a short-lived address to send the bytes to (the bucket's presigned POST, or the app's `POST /api/v1/media/uploads/{ticket}/` on a storage without one, the local disk included) | `upload_media` |
| `finalize_media_upload` | Second step: validates the file that was sent and registers it as approved in the request. Asks for no confirmation of its own | `upload_media` |
| `get_account_analytics` | Channel analytics over a rolling 7–90 day window | `view_analytics` |
| `get_post_analytics` | Per-platform metrics for a single post (safe for polling drafts) | `view_analytics` |
| `list_inbox_messages` | List inbox items (comments, mentions, DMs, reviews) with their reply threads | `use_inbox` |
| `get_inbox_message` | Retrieve one inbox message and its reply thread | `use_inbox` |
| `create_reply_draft` | Draft a reply to an inbox message (saved, not sent) | `use_inbox` |
| `update_reply_draft` | Replace the body of a draft (or failed) reply | `use_inbox` |
| `discard_reply_draft` | Delete a draft (or failed) reply | `use_inbox` |
| `send_reply` | Deliver a reply (`reply_id`, or `message_id` + `body` to draft-and-send) | `reply_from_inbox` |
| `list_tasks` | The task board: columns with their tasks, the members a task can be assigned to and the brand's tags; `tag` lists only the tasks filed under one | `create_posts` |
| `get_task` | One task with its reference images, its checklists (each item with the file delivered on it) and the moves the board offers from its column | `create_posts` |
| `list_art_formats` | The art formats a task can ask for, by network, with their sizes | `create_posts` |
| `create_task` | Create a task (column, priority, start and due date, assignees, tags, checklists), asking for arts by format as the task board does (`arts`, `briefing`). A tag name the brand does not have yet is created in its tag list, as an internal tag. Files the brand's media library already has are attached by id: arts already made in `arts[].media_asset_ids` (delivered and ticked, one per piece), reference images in `reference_ids` | `create_posts` |
| `update_task` | Change a task in one call and one confirmation: its fields (title, description, arts' briefing, priority, start and due date, assignees, tags), new arts (`add_arts`) and checklists (`add_checklists`), and the checklists and items it has, by id (`checklists`: rename, add items, delete; `items`: text, note, file settings, quantity, tick, delete, and `media_asset_id` to deliver a file of the media library on an item that asks for one, or `null` to take it off), and its reference images (`reference_ids`). A part refused leaves the task as it was | `create_posts` |
| `move_task` | Move a task to a column, or to another place in its own | `create_posts` |
| `delete_task` | Delete a task for good, with its checklists, their items and comments. The files attached to it stay in the media library | `create_posts` |
| `list_ideas` | The idea board: columns with their ideas, and the brand's tags | `create_posts` |
| `get_idea` | One idea | `create_posts` |
| `create_idea` | Save an idea (column, tags, target date) | `create_posts` |
| `update_idea` | Change an idea's title, description, tags or target date | `create_posts` |
| `move_idea` | Move an idea to a column, or to another place in its own | `create_posts` |
| `get_brand_profile` | What the brand is, sells and sounds like: essentials, tone, offers, proofs, personas, content and visual identity | `create_posts` |
| `suggest_brand_profile` | Propose a change to the brand profile; it waits for an owner or manager to accept it on the profile page | `create_posts` |
| `suggest_mascot` | Propose the brand's whole mascot at once, one suggestion per part of it | `create_posts` |

**Several at once.** A tool that writes also takes `batch`: `{"action": "create_task", "arguments": {…fields for all…}, "batch": [{…}, {…}], "brand_id": "…"}` runs the action once per entry (at most 100) under one approval, so twenty tasks are one call, answered with each entry's id, or its error. An entry that cannot be saved refuses the whole batch before anything is saved.

**The user's yes.** The handshake's `instructions` and every writing tool tell the agent to show the user a table of exactly what it will send and to call only after an explicit yes; the call then saves. Set `MCP_CONFIRM_WRITES=true` to have the server hold that yes itself: a writing call then saves nothing and returns the table to approve with a `confirmation_token`, and a second call with that token saves what the table showed (for a batch, the action and the token alone). It is off by default because the second call makes every write, even a simple one, noticeably slower.

**Brands.** Every tool except `list_brands` works inside one brand and takes its id as `brand_id`. A connection that reaches a single brand (an API key, or a person who ticked one brand) may leave it out; one that reaches several must name it on every call, and a call that names none is refused rather than sent to a default. A brand outside the connection's reach is refused the same way, and so is one whose subscription is not active, without closing the others. The handshake's `instructions` tell the agent to call `list_brands` first and to ask the user which brand the work is for.

### Connecting an MCP client

The server is at `{APP_URL}/mcp` and supports two authentication modes — pick whichever your client uses. The page **My profile → AI agents** shows the address and the steps for each kind of agent.

**Claude Desktop (and other native OAuth connectors).** In Claude Desktop open **Settings → Connectors → Add custom connector**, name it, and enter the server URL `{APP_URL}/mcp`. Claude registers itself (Dynamic Client Registration) and opens a browser to log in to Connekt Flow and approve access — **no API key required**. Any user can connect. On the consent screen, and afterwards in **My profile → AI agents**, they tick the brands the agent may work on: one connection reaches all of them, the choice is the person's and holds for every app they connected, and unticking every brand closes the access. In each brand the connection acts with **their own** permissions there (read-only roles get the read tools, while posting/scheduling/uploading require the matching permission). Someone who never chose keeps the earlier rule: each app works on the one brand it was authorized for. Requires the app to be served over a public **https** URL. The sign-in serves Claude, ChatGPT, Antigravity and apps installed on the person's computer (Claude Code, Codex, Gemini CLI): registration accepts an https return address, or an http one on `localhost` / `127.0.0.1`, and the consent screen may only send the browser back to the sites in `CONSENT_RETURN_SOURCES` (`apps/oauth_server/urls.py`) or to a local port. Serving another web agent means adding its return address there and its steps to `apps/oauth_server/guides.py`; until then it uses an API key.

**Claude Code (sign-in).** `claude mcp add --transport http connektflow {APP_URL}/mcp`, then `/mcp` inside Claude Code and **Authenticate**: the browser opens the same consent screen. Codex (`codex mcp add connektflow --url …`, `codex mcp login connektflow`) and Gemini CLI (`gemini mcp add --transport http connektflow …`, `/mcp auth connektflow`) sign in the same way. An app on the computer is asked every time it connects, since any program there could present its id.

**Custom agents (static API key).** An agent that cannot sign in points at the same URL and sends an API key of one brand as a Bearer token (`Authorization: Bearer bb_studio_...`). With Claude Code's syntax:

```bash
claude mcp add --transport http connektflow {APP_URL}/mcp \
  --header "Authorization: Bearer bb_studio_..."
```

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Django 5.x |
| Frontend | Django templates, HTMX, Alpine.js |
| CSS | Tailwind CSS 4 via django-tailwind |
| Database | PostgreSQL 16+ |
| Background jobs | django-background-tasks (no Redis required) |
| Auth | django-allauth (email + Google OAuth) |
| Media | Pillow (images), FFmpeg (video) |
| Deployment | Docker, Gunicorn, Dokploy |

---

## Troubleshooting

**Docker: `postgres` container is unhealthy**
Wait 10-15 seconds after `docker compose up` for the health check to pass, then retry your command. Check logs with `docker compose logs postgres`.

**`python manage.py migrate` fails with connection errors**
Make sure PostgreSQL is running and healthy. For Docker: `docker compose ps` should show postgres as "healthy". For local: verify the `DATABASE_URL` in `.env` matches your setup.

**Tailwind CSS changes not appearing**
Make sure the Tailwind watcher is running: `cd theme/static_src && npm run start`. If styles still don't update, try `npm run build` for a full rebuild.

**OAuth callback errors ("redirect URI mismatch")**
The redirect URI registered on the platform must exactly match `{APP_URL}/social-accounts/callback/{platform}/`. Check that `APP_URL` in `.env` matches the URL you're accessing (including `http` vs `https` and port number).

**Threads: "No app ID was provided in the request" (error `4476002`)**
Threads uses its own App ID, not the Facebook one. Set `PLATFORM_THREADS_APP_ID` / `PLATFORM_THREADS_APP_SECRET` from **Use cases → Access the Threads API → Settings**, and register `{APP_URL}/social-accounts/callback/threads/` in that same panel — the Facebook Login redirect URI list does not cover Threads. See the [Meta](#meta-facebook-instagram-threads) section.

**Background tasks not running (posts not publishing)**
Make sure the worker is running: `python manage.py run_studio_worker`. In Docker: check `docker compose logs worker`.

**A post is stuck on "Publishing"**
It shouldn't stay there. `confirm_pending_publishes` runs every 60s and settles anything in that status: asynchronous publishes (TikTok accepts the upload, then transcodes) are confirmed against the platform and marked published or failed with the platform's own reason, and a post whose worker died mid-publish is failed after `PUBLISHER_STALE_PUBLISHING_TIMEOUT` so it becomes editable and retryable again. It is never re-published automatically - we can't tell "the platform never saw it" from "the platform took it and we crashed before recording that", and a duplicate video on a live account can't be undone. A third case is kept distinct on purpose: when the platform accepted the upload but we can't reach it to ask what happened, the sweep keeps reconciling for `PUBLISHER_UNCONFIRMED_TIMEOUT` (6h by default) and, if it never learns the answer, fails the post with copy that tells the user to **check the account before republishing** rather than to try again - the post may already be live. If posts sit on "Publishing" for longer than that, the worker isn't running (see above) or is being killed repeatedly - check its memory.

**Uploaded images 404 in production (and Instagram/Facebook/Pinterest posts fail)**
With `STORAGE_BACKEND=local`, `/media/` must be publicly reachable. Check that `SERVE_MEDIA` is not set to `false` unless your reverse proxy serves `MEDIA_ROOT` at that same path, and that `MEDIA_ROOT` is on a persistent volume. Those platforms fetch attachment URLs server-side, so a 404 there fails the publish, not just the thumbnail.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, coding guidelines, and how to submit pull requests.

## Security

To report a security vulnerability, see [SECURITY.md](SECURITY.md). Do not open a public issue.

## License

[AGPL-3.0](LICENSE).

Connekt Flow is a fork of [BrightBean Studio](https://github.com/brightbeanxyz/brightbean-studio), which its authors publish under the AGPL-3.0. The changes made here by Seven Click are published under the same licence, in this repository.
