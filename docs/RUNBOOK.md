# Runbook

How to set up, run, configure, test, back up and deploy the Leads System. The overview of
what the system does is in the [README](../README.md).

## Repository layout

```
backend/            FastAPI app, agents, orchestrator, policy layer, Alembic migrations, tests
dashboard/          Next.js dashboard
site-templates/     website templates (compiled once, rendered per lead to static HTML)
email-templates/    React Email templates and the render script
caddy/              Caddyfile for private previews
docker-compose.yml  the full local stack
```

## Setup

Requirements: Docker Desktop (or Docker Engine with Compose), Git, and for running tests on
the host, Python 3.11+ and Node 22. `make` is optional; on Windows `.\make.ps1 <target>`
provides the same targets.

```bash
cp .env.example .env      # then fill in the API keys (see Configuration)
make up                   # build and start the stack
make seed                 # runtime settings, the 100 USD package and source rows
make check-providers      # one live call per configured provider
```

| Service | URL |
|---|---|
| Dashboard | http://localhost:3000 |
| API and OpenAPI docs | http://localhost:8000/api/docs |
| Adminer (server `postgres`, user/password/db `leads`) | http://localhost:8081 |
| Website previews | `http://<preview_id>.preview.localhost:8080` |
| Preview-only port for a tunnel (static previews only) | `http://127.0.0.1:8090/p/<preview_id>/` |

All ports are bound to 127.0.0.1.

The daily search starts at 07:00 Pakistan time only while the laptop is on and Docker Desktop
is running: turn on Docker Desktop > Settings > General > "Start Docker Desktop when you sign
in" and keep the laptop plugged in (sleep off). A missed start runs as soon as it is back.

## Running

| Command | Description |
|---|---|
| `make up` / `make down` / `make logs` | start (rebuilds images), stop, follow logs |
| `make run-cycle` | run every enabled source once, then every waiting lead |
| `docker compose exec api python -m app.cli run-source <key>` | run one discovery source |
| `docker compose exec api python -m app.cli run-lead <lead_id>` | run or resume one lead |
| `docker compose exec api python -m app.cli run-pending` | resume every lead waiting mid-pipeline |
| `make clean-leads` (`python -m app.cli clean-leads [--dry-run]`) | move social posts that were older than 8 h when found (or undated) and freelance-platform leads to "Not useful"; idempotent; leads already drafted, sent or answered are kept |
| `make check-providers` | live provider check (secrets are never printed) |
| `make backup` | database backup now (the scheduler also runs one daily) |
| `make shell` | shell in the API container |

The scheduler runs discovery, sending, reply ingestion, delivery tracking, follow-ups, the
weekly report and backups on its own.

### Lanes

Every lead goes through the **fast lane**: a rule-based prefilter (no LLM), batch scoring
(up to 20 leads per Gemini call), contact finding, a light audit (static checks and cached
PageSpeed, no browser) and a text-only draft: an email for a verified address, otherwise
**Track B** manual drafts (a public reply, a DM and a contact-form message that a person
posts by hand; nothing is ever posted automatically). Leads that hit a provider cap or a
transient error wait for the sweep (every 5 minutes) instead of retrying in place.

The **heavy lane** adds logo sets (wordmark, mark, reversed, mono, animated), a website preview
in three designs and the full audit (screenshots, vision review, competitors, PDF), then
redrafts the proposal with those attachments. High-intent leads (75+) go there as soon as their
fast lane ends, and their fast draft waits for a person instead of auto-sending; the scheduler
fills the rest of the day's slots every 15 minutes (`heavy_lane_daily_limit`, default 10;
verified email first, then intent). **Generate assets** on a lead sends it there directly. No
picks are made while Gemini's own daily limit is used up (it resets at midnight Pacific).

The `worker` container runs the fast queue (`arq:queue`, several jobs side by side) and the
discovery queue (`arq:discovery`, source runs) in one process; the `worker-heavy` container runs
the heavy queue (`arq:heavy`, one job at a time), so a heavy job that runs out of memory never
stops the fast lane. Gemini's daily cap is split per lane (scoring, fast, heavy, other) so logos
can never starve scoring. The Overview's **Speed** panel shows median and p90 time per lane and
per step against the targets (fast < 3 min, heavy < 10 min).

Every lead with a contact route and a known need gets drafts, not only the top leads. A
**drafts sweep** (every 15 minutes) resumes reachable leads that stopped before their draft
(a fast run that ended on an error or a missing key, a lead older than the fast sweep's 7 days,
a heavy run that failed or whose job was lost); at most one attempt per lead per hour and five
in all. A verified email becomes a Track A proposal in the **Approval queue** (a person always
approves at Stage 1); a DM, comment or contact-form route becomes Track B drafts in **Manual
outreach**, where a person confirms the contact works (or marks it as not working), optionally
clicks **Prepare assets** (logo, website preview or both; the lead's requirement is
preselected; built on the heavy queue and the message is redrafted with them), sends the
message on the platform and clicks **Mark as sent** (starts the cooldown).

Leads with no contact route, low intent, an excluded market, a post older than 8 hours or a
freelance-platform origin go to **Not useful** with the reason; they never appear in any other
page or count. Parked languages, other parked countries, cooldown, duplicates and suppressed
businesses keep their own statuses, because they can still change or are tracked elsewhere.
Leads stopped under the old statuses are moved by the migration `a6d2861ea1b3`; the same
mapping can be run again at any time with `docker compose exec api python -m app.cli
map-not-useful` (idempotent).

Manual **Run now** on a source with a limited allowance (Apify, Serper) asks for
confirmation, is limited to one run per source per hour, and is refused when the remaining cap
cannot cover the run. Serper credits are one-time, so a daily ceiling
(`SERPER_DAILY_CAP`, default 60) spreads them out.

Day to day, the dashboard is the main interface:

1. **Gmail drafts**: every email for a lead with a verified address goes straight into the
   `GMAIL_SENDER` Gmail Drafts (Settings > Autonomy: "Put emails straight into Gmail Drafts",
   on by default; needs `GMAIL_APP_PASSWORD`). Read it in Gmail, press Send there, then **Mark
   as sent** here. Leads whose logos and preview are still being made wait for them, so the
   draft has its attachments.
2. **Approvals**: emails wait here instead while no App Password is set (they move to Gmail
   Drafts on the next draft sweep once it is), when the switch is off, or when the email adapter
   sends by itself; approve, edit or reject each one (keyboard: j/k/a/e/r).
3. **Manual outreach**: leads without an email. Post the copy by hand and mark it as sent, or,
   for "Find a contact" items, search for one. An email address (**Send to Gmail draft**) puts
   the drafted email in Gmail Drafts and the item leaves the queue; a link keeps it here to send
   by hand; **Not found** moves the lead to the trash.
4. **Completed**: every lead that was reached, with what was sent, when and how.
5. **Trash**: deleted leads, restorable for 15 days, then removed for good (03:45 daily).
   Files for messages sent by hand (social posts, DMs, forms, compose links) are shown with
   large logo and screenshot previews and download as one zip: attach them before sending.
6. **Inbox**: positive replies, and quote, contract, payment and delivery status per deal.
7. **Sources**: provider usage and source health. **Overview** shows worker and scheduler
   heartbeats and agent errors.
8. **Reports**: weekly results by source, service, country, trigger and template.

**Assets for manual leads.** Leads reached by hand get their logo concepts and website preview
automatically, two at a time (up to `asset_backfill_daily_limit`, 150 a day, in Settings data;
0 = off). These runs spend no Gemini or search credits. When the Gemini quota is used up,
logos for top leads are designed in code too (three original concepts per lead, lettering drawn
from bundled open fonts), so no lead waits for assets. Manual outreach groups items into Social
media, Find a contact, Website forms and Files ready.

**Signatures.** The sender's name is added by code: emails end with a closing phrase for their
language plus `SENDER_NAME` and `SENDER_BUSINESS_NAME`; comments, DMs and form messages end with
`SENDER_NAME` (and the website).

**Offer and wording.** Every email and follow-up shows one offer box in the client's language:
logo design with source files, website design with source code, development, hosting and
deployment for `OFFER_PRICE_USD` (100). DMs and contact-form messages end with the same sentence.
The model is told not to mention prices, long dashes are turned into commas by code, and a draft
full of stock phrases ("I hope this email finds you well", "elevate", "seamless") is written
again once. Drafts written before a wording change are brought up to date with
`docker compose exec api python -m app.cli refresh-emails` (`--dry-run` first): each waiting
draft is re-rendered and a Gmail draft whose text changed is moved to the Gmail Trash and
replaced, unless you edited or sent it.

**Our past work as references (private).** Put sample images in `Design Samples/` (logos,
brand boards, mockups) and `Websites Samples/` (website screenshots) in the project folder.
These folders and `design-library/` are in `.gitignore` and are never pushed. Build the
library after adding samples:
`docker compose exec api python -m app.cli build-design-library`. It stores a small copy of
each sample in `design-library/` with `index.json`; `design-library/categories.json` files each
sample under a category (brand: luxury, bold, fresh, tech, corporate; websites: clean, dark,
bold-colour, warm, people). Edit that file to move a sample; a new sample without a category
counts as "general". Every logo and website request sends two samples from the categories that
suit the lead's trade (one from the closest category, one from the next), with the house style
written in `backend/app/services/design_library.py`. Moving to another computer: copy
`design-library/` across (git does not carry it).

**Brand boards.** Every logo concept also gets a brand board (`brand-board-N.jpg`): the logo on
dark and light, the mark as app icons, the palette with hex codes, the typography, business
cards and a phone. They are drawn in code (free) and attached to the email with the logos.
`docker compose exec api python -m app.cli redesign-lead <lead id>` makes the logos, boards and
website of one lead again without writing or sending an email.

**Drafts sent from Gmail.** Twice an hour the scheduler looks in Gmail's Sent Mail (read only)
for our drafts; one found there is recorded as sent (lead to Completed, cooldown, follow-ups),
as if Mark as sent had been pressed. Run it now for all drafts with
`docker compose exec api python -m app.cli sync-sent`.

**Photos on the AI website.** Each page gets up to four real photos (hero, work, detail,
space) for the trade: from Pexels and Pixabay when `PEXELS_API_KEY` / `PIXABAY_API_KEY` are
set, otherwise Openverse's curated Rawpixel and StockSnap photos (no key), and a generated scene
from Pollinations (no key) for a place nothing fits. Black and white, sepia and clip art are
filtered out, one vision request picks the photo that fits each place, and the photos are saved
inside the preview.

**Several Gemini keys (`GEMINI_API_KEYS`).** Extra keys, comma separated, after the main
`GEMINI_API_KEY`. When Google answers that a key has used up a model for the day, the same
request goes out with the next key; a model is skipped only when every key has used it up. A key
Google rejects (invalid, expired, or "free tier not available for this project") is skipped from
then on. Used-up keys reset at Pacific midnight; the daily cap is `GEMINI_DAILY_REQUEST_CAP` per
key. This was the owner's decision, at the owner's risk: Google's terms forbid using several keys
to get around its free limits, and it may suspend the accounts behind them.

**Free designs.** `DESIGN_PROVIDER_ORDER` ends with `gemini,openrouter` (OpenRouter's free
models, `OPENROUTER_API_KEY`, design when Gemini cannot); `gemini`, the free design model: it designs
the logo concepts and a full one-page website for each lead from the daily Gemini quota (heavy
lane). Each lead gets its own art direction and font pairing suited to its trade; the bundled
open-licence typefaces (`backend/app/agents/branding/fonts/`) are embedded in the page and the
logo wording is drawn as outlines from them. The free asset backfill uses it only while more than
`FREE_DESIGN_RESERVE` heavy-lane requests are left for the day. When Gemini is busy or its quota
is used up, the in-house designer makes the logos (one of 14 layouts, a typeface matched to the
trade and a palette, chosen per business) and the templates make the website.

**Business search** lists countries by full name and each country's cities (GeoNames). Every
search adds up to 50 businesses new to the system; ones found by an earlier search are skipped.
A new business without a website on OpenStreetMap becomes a lead (source `business_search`) and
runs through the pipeline like any other.
The automatic world sweep starts each day at 07:00 Pakistan time (`OSM_SWEEP_DAY_START`).

Every country is a market except `EXCLUDED_COUNTRIES`, and all 16 draft languages are on for
drafting and sending. A lead in a language without templates (or none detected) is drafted in
English; only a language switched off in Settings parks its leads. Leads parked under older
rules are reopened with `docker compose exec api python -m app.cli reopen-markets`.

Gmail's own limits apply to what a person sends from the account: Google Workspace allows
2,000 messages a day per user (500 on a trial account) and a free Gmail account 500 a day.
`GMAIL_DAILY_SEND_CAP` (default 400) caps the drafts the system creates per day, and the
warm-up schedule in Settings keeps new sending low (5, 10, 20, 35, then 50 a day by week).

Replies are read every five minutes from the `GMAIL_SENDER` inbox over IMAP (needs
`GMAIL_APP_PASSWORD` and IMAP enabled in Gmail). Only replies to our own emails are taken;
other mail is not touched and nothing is marked as read.

## Configuration

All configuration lives in `.env`. Every variable maps 1:1 to a field in
`backend/app/config.py`, and `.env.example` lists all of them (a test checks that they stay in
sync). Runtime settings such as limits, budgets, languages and the autonomy stage are seeded
from the environment into the `settings` table and edited in the dashboard afterwards.

Main switches:

| Variable | Default | Meaning |
|---|---|---|
| `APP_TIER` | `free` | `free` keeps paid-plan integrations (Resend) off; switch when the APIs move to paid plans |
| `EXCLUDED_COUNTRIES` | `PK,IN,BD` | markets never searched, stored or contacted |
| `ALL_COUNTRIES_OUTREACH_ENABLED` | `true` | every other country is a market; `false` limits it to the target countries in Settings |
| `SOCIAL_MAX_POST_AGE_HOURS` | `8` | every social post must carry its time and be at most this old when stored; undated posts are dropped |
| `LLM_PROVIDER` / `LLM_FALLBACK_PROVIDER` | `gemini` / `groq` | Groq takes over text work when Gemini is capped or down (`GROQ_MODEL`, default `openai/gpt-oss-120b`) |
| `SEARCH_PROVIDER_ORDER` | `serper,serpapi,scrapingdog,searlo,tavily,exa` | search router order; each provider has its own `*_CAP` |
| `SOCIAL_SOURCES_ENABLED` / `SOCIAL_PLATFORMS` | `true` / all | social providers and platforms (LinkedIn only through the providers' LinkedIn endpoints) |
| `SOCIAL_PROVIDER_DAILY_CAP` | `50` | credits per social provider per day (1 per search; SocialCrawl LinkedIn 5) |
| `OUTREACH_EMAIL_MODE` | `gmail` | `gmail` (drafts or compose links from `GMAIL_SENDER`) or `provider` (`EMAIL_PROVIDER`: Resend) |
| `GMAIL_APP_PASSWORD` / `GMAIL_DELIVERY` | empty / `draft` | with an App Password: `draft` = IMAP draft with attachments, `send` = SMTP (587 STARTTLS, falls back to 465 SSL); without: compose links |
| `PUBLIC_PREVIEW_BASE_URL` | empty | tunnel hostname of the preview-only port; empty = screenshots only, no preview link |
| `CLOUDFLARE_TUNNEL_TOKEN` | empty | named tunnel token for the `tunnel` service; empty = quick tunnel with a changing `trycloudflare.com` address |
| `PUBLIC_API_BASE_URL` | empty | public API base for one-click unsubscribe; empty = mailto unsubscribe only |
| `EMAIL_VERIFICATION_PROVIDER` | `zerobounce` | ZeroBounce within `ZEROBOUNCE_MONTHLY_CAP`, local syntax + MX check as fallback |
| `MONTHLY_BUDGET_USD` / `DAILY_BUDGET_USD` | `0` | paid spend caps; `0` means no paid call can run |

Requests to Groq are spaced to its per-minute token limit (about two drafts a minute on the free
plan), and a request Gemini or Groq refuses does not count against our daily cap. Waiting for
quota never uses up a lead's draft attempts: it is drafted when the cap resets (00:00 UTC,
05:00 Pakistan time). The Audits page shows for each lead whether its draft is ready or waiting.

API keys: `GEMINI_API_KEY`, `GROQ_API_KEY`, `SERPER_API_KEY` (+ `_FALLBACK`),
`SERPAPI_API_KEY`, `SCRAPINGDOG_API_KEY`, `SEARLO_API_KEY`, `TAVILY_API_KEY`, `EXA_API_KEY`,
`APIFY_API_TOKEN` (Facebook and Instagram only), `ENSEMBLEDATA_API_TOKEN`, `SCRAPECREATORS_API_KEY`,
`SOCIALCRAWL_API_KEY`, `COMPANIES_HOUSE_API_KEY`,
`GOOGLE_PAGESPEED_API_KEY`, `EMAIL_VERIFICATION_API_KEY`. Open data (Overpass, FR
recherche-entreprises, NO brreg) needs no key. A missing key turns that integration
off and the Sources page shows "Needs API key"; the system keeps running without it.

Usage is tracked against each provider's own limit (by default Gemini 500
requests/day, Serper 2,500 credits, Exa $10 credit, Apify $5/month split between Facebook and Instagram, PageSpeed
400/day). When a limit is reached, that work pauses until it resets.

Outreach rules per country live in `backend/app/policy/country_rules.yaml`. Every listed
country and, through the file's `default` entry, every unlisted one may be drafted and sent to,
except `EXCLUDED_COUNTRIES`. `sending_enabled: false` switches sending off for one country and
`requires_prior_consent: true` blocks cold email; `legal_reviewed` only records whether a lawyer
has confirmed the entry. Caps and live usage per provider are on the Sources page, and
`docs/API_AND_ENDPOINTS.md` lists every external service. The pricing package (one, 100 USD) is seeded by `make seed`
(`backend/app/services/seed.py`) and shown in Settings.

## Testing

```bash
make test                 # backend and dashboard tests inside the containers
make lint                 # ruff, mypy and eslint/tsc
```

On the host:

```bash
cd backend
TEST_DATABASE_URL=postgresql+psycopg://leads:leads@127.0.0.1:5432/leads_test .venv/bin/pytest -q
cd ../dashboard && npm run lint && npm test
```

Tests are hermetic: they never read `.env`, never call live APIs, and use recorded fixtures
and mock adapters. Database tests run against the `leads_test` database and are skipped when
no database is reachable. One end-to-end test runs a lead through every agent.

## Deployment

### Backups and restore

Backups are written by `pg_dump` to `./backups/leads-YYYYMMDD-HHMMSS.sql.gz`; the newest 14
are kept. To restore, use the API container's `psql` (it matches the `pg_dump` version):

```bash
docker compose stop api worker scheduler
docker compose exec postgres psql -U leads -d postgres \
  -c "DROP DATABASE leads WITH (FORCE);" -c "CREATE DATABASE leads;"
gunzip -c backups/<file>.sql.gz | docker compose run --rm -T api \
  psql "postgresql://leads:leads@postgres:5432/leads" -v ON_ERROR_STOP=1
docker compose up -d
```

To check a backup without touching live data, restore it into a scratch database instead.

### Going live

1. Complete the legal review and set `legal_reviewed: true` for each country in
   `country_rules.yaml`.
2. Set up a separate sending domain with SPF, DKIM and DMARC. A warm-up schedule is
   configured in Settings.
3. Set `APP_TIER=paid`, `EMAIL_PROVIDER=resend`, `RESEND_API_KEY`, `SENDING_DOMAIN` (replies keep coming from the Gmail inbox).
4. Set the real sender identity (`SENDER_NAME`, `SENDER_BUSINESS_NAME`, `PORTFOLIO_URL`) and a
   long random `APP_SECRET`. No postal address is used (the business works virtually). Emails approved while the details were
   placeholders are drafted with the real ones: the footer and sign-off are rendered again
   just before delivery.
5. Optionally enable paid email verification (`EMAIL_VERIFICATION_PROVIDER=zerobounce`).

No code changes are needed. Autonomy starts at stage 1, where every email needs approval.

### Public preview links (Cloudflare Tunnel)

Recipients cannot open `localhost` links, so by default every proposal attaches the preview
screenshots and PDF and contains no preview link. To add live links without a server, expose
the preview-only Caddy port through a Cloudflare Tunnel.

Port `8090` (bound to 127.0.0.1 like every other port) serves only the static preview files at
`/p/<preview_id>/` from `./data/previews/<preview_id>/site`, read-only. It has no
`reverse_proxy`, so the API, the dashboard and Adminer cannot be reached through it.
There are no directory listings, dotfiles are hidden, only GET and HEAD are allowed, every
response is `noindex` with security headers, and anything else returns 404.

The `tunnel` service in `docker-compose.yml` (official `cloudflare/cloudflared` image) runs the
tunnel for you and points only at `http://caddy:8090`. It publishes no ports. Which kind runs
depends on `CLOUDFLARE_TUNNEL_TOKEN` in `.env`:

| `CLOUDFLARE_TUNNEL_TOKEN` | Tunnel | Preview links in new emails |
|---|---|---|
| empty (default) | quick tunnel on a random `https://<name>.trycloudflare.com` | the api reads the current address from cloudflared's metrics (`TUNNEL_METRICS_URL`) for each new email. **It changes when the tunnel restarts; links in older emails stop working** (the screenshots stay attached). Settings → Preview links shows the address and this note. |
| set | named tunnel on your own hostname | `PUBLIC_PREVIEW_BASE_URL` (the hostname you set up below). Stable: old links keep working. |

Order: `PUBLIC_PREVIEW_BASE_URL` > quick tunnel > no link. A `localhost` address is never used.
Start, stop or check it with `docker compose up -d tunnel`, `docker compose stop tunnel` and
`docker compose logs tunnel`.

1. **Named tunnel, click by click** (needs a domain on Cloudflare):
   1. Sign in at <https://one.dash.cloudflare.com> → **Networks** → **Tunnels** →
      **Create a tunnel**.
   2. Choose **Cloudflared**, name it `leads-previews`, **Save tunnel**.
   3. On the install page choose **Docker** and copy only the token (the long string after
      `--token`). Put it in `.env` as `CLOUDFLARE_TUNNEL_TOKEN=<token>`. Never paste it anywhere
      else; it is passed to the container as `TUNNEL_TOKEN`, never on the command line.
   4. **Next** → **Public hostname** → **Add a public hostname**: subdomain `preview`, your
      domain, path empty, **Service type** `HTTP`, **URL** `caddy:8090`. **Save**. Do not add
      any other hostname or service (never port 8000 or 3000).
   5. In `.env` set `PUBLIC_PREVIEW_BASE_URL=https://preview.<your domain>`.
   6. `docker compose up -d tunnel api worker worker-heavy scheduler`. The tunnel shows
      **Healthy** in the Cloudflare dashboard, and Settings → Preview links shows
      "Named tunnel" with the hostname.
2. **Quick tunnel**: leave `CLOUDFLARE_TUNNEL_TOKEN` and `PUBLIC_PREVIEW_BASE_URL` empty and run
   `docker compose up -d tunnel`. Settings → Preview links shows "Quick tunnel" and its address
   within a few seconds.
3. Check that only previews are reachable (locally and again through the tunnel hostname):

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/api/health        # 404
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/api/gmail/outbox  # 404
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/                  # 404
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/p/                # 404
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/p/<preview_id>/   # 200
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8090/p/<preview_id>/design/classic/  # 200
   curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8090/p/<preview_id>/        # 405
   curl -sI http://127.0.0.1:8090/p/<preview_id>/ | grep -i x-robots-tag  # noindex, nofollow, noarchive
   ```

   `<preview_id>` is a folder name under `./data/previews/`. Preview pages use root-relative
   links (`/styles.css`, `/design/<name>/`); a request carrying a preview page as its Referer is
   redirected back under that preview's `/p/<id>/`, so it never leaves the previews folder.

`PUBLIC_API_BASE_URL` works the same way for unsubscribe links: while it is empty (or local),
emails offer only the reply-based unsubscribe (`mailto:<reply address>?subject=unsubscribe`,
handled by the reply poller) and no one-click `List-Unsubscribe-Post` header. Never point the
preview tunnel at port 8000 or 3000; publishing one-click unsubscribe needs a setup that
exposes only `/u/<token>` of the API.

### Email attachments and links

Gmail accepts at most 25 MB per message, counted after base64 encoding (about a third larger
than the files). Each proposal's attachments are fitted when it is drafted, by one policy in
`backend/app/services/attachments.py`, against a budget of 23 MB encoded (about 16.8 MB of
files), leaving room for the text, HTML and headers. When they do not fit, the same steps run
in order and stop as soon as the email fits:

1. images over 300 KB are scaled to fit 1600 x 6000 px and saved as high-quality JPEG
   (quality 85) or optimised PNG, whichever is smaller (PNG only for transparent images);
2. the secondary images (logos, mobile screenshot) are merged into one `drafts.pdf`;
3. items are left out in this order: preview PDF, audit PDF, merged PDF, mobile screenshot,
   logos;
4. if the main screenshot alone is still too large it is shrunk further.

The main preview screenshot is never left out. Changed files are stored under
`data/outbox/<lead_id>/`, every attachment record carries its size, and the proposal's
`draft.attachment_report` lists what was done. The email text only mentions what is really
attached. The Gmail outbox shows the attachment count and size for each email.

Every outgoing email (proposals and follow-ups, any provider) is checked before it leaves: if
the subject, text, HTML, headers or attachment names contain `localhost`, `127.x.x.x`,
`*.localhost`, `0.0.0.0` or `[::1]`, it is not sent. A proposal goes to `needs_review`; a
follow-up is skipped and logged as `email_blocked`. A `localhost` `PORTFOLIO_URL` is left out
of the footer.

With `GMAIL_DELIVERY=send`, mail goes through `smtp.gmail.com:587` with STARTTLS. If that
connection is refused, times out, disconnects or fails the TLS upgrade, the same message is
sent over implicit TLS on port 465 (`GMAIL_SMTP_SSL_PORT`). A rejected login is not retried.
Drafts always use IMAP over SSL on port 993.

### Single Linux server

Use the same `docker-compose.yml` with a different `.env`: set `APP_MODE=server`, `API_TOKEN`
(and the same value as the dashboard's `NEXT_PUBLIC_API_TOKEN` build argument), `APP_SECRET`,
`PUBLIC_API_BASE_URL` for unsubscribe links and `PUBLIC_PREVIEW_BASE_URL` for preview links.
Put Caddy in front with TLS, keep Postgres, Redis and Adminer bound to 127.0.0.1 (or remove
Adminer), restore the latest backup, then run `make migrate` and `make up`. The stack needs
about 4.5 GB of memory; 4 vCPU / 8 GB is enough.

## Development

- Backend: Python 3.11+, type hints everywhere, `ruff` and `mypy --strict` clean. Agents read
  their input from the database and write structured results back; every agent must be
  idempotent.
- Every external fetch goes through the safe fetcher (`app/adapters/fetcher.py`), every LLM
  call through the LLM adapter, and every paid call through `orchestrator.budget.charge()`.
- New environment variables go into `config.py` and `.env.example` together.
- Schema changes need an Alembic migration (`alembic revision --autogenerate -m "..."` in the
  API container).
- Dashboard: TypeScript strict, eslint with zero warnings. After API changes, refresh the
  schema with `curl -s http://localhost:8000/api/openapi.json > dashboard/openapi.json` and
  regenerate the typed client with `npm run gen:api`.
- Install the pre-commit hooks with `pip install pre-commit && pre-commit install`.
- Before opening a pull request, run `make lint` and `make test`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Dashboard shows "API unreachable" | `docker compose ps` and `docker compose logs api --tail 50` |
| Ports stop answering after Docker restarts | `docker compose up -d --force-recreate` |
| A source shows "Degraded" | the provider failed or returned nothing; details are on the source card |
| Leads paused on a provider or budget cap | the cap resets daily or monthly (see Sources) |
| The first preview after a template change is slow | the template is compiled once per version (npm install + tsc + CSS); later previews render in about a second |
| Docker disk filling up | `docker builder prune --keep-storage 3GB` |
