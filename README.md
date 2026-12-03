<div align="center">

# Automated Lead Outreach

**Find businesses that need a better web presence, prepare the work in advance, and hand a
person a ready-to-send email.**

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-queue-DC382D?logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-workflows-1C3C3C)

[How it works](#how-it-works) · [Features](#features) · [Quick start](#quick-start) ·
[Dashboard](#dashboard) · [Testing](#testing) · [Docs](#documentation)

</div>

---

A lead-generation and outreach pipeline for a small web design agency. It finds individuals and
businesses that need a **logo**, a **new website**, a **redesign** or **SEO work**, checks that
they are a real fit, finds a verified way to reach them, audits their current site, drafts logo
concepts and a website preview, and writes a personalised email in their language.

> [!IMPORTANT]
> **A person always presses Send.** Approved emails become drafts in Gmail with the audit,
> logos and preview attached. Nothing is sent or posted automatically, and contracts,
> payments and changes to a client's live site are never automated.

## How it works

```mermaid
flowchart LR
    D[Discovery<br/><sub>search · social · registries · maps</sub>] --> Q[Qualify<br/><sub>intent score · locale · duplicates</sub>]
    Q --> C[Contact<br/><sub>verified email or form</sub>]
    C --> A[Audit<br/><sub>SEO · speed · a11y · design</sub>]
    C --> B[Branding<br/><sub>3 logo concepts</sub>]
    A --> W[Website preview<br/><sub>template · tested</sub>]
    B --> W
    W --> QC{Quality<br/>check}
    QC --> P[Proposal<br/><sub>evidence-backed email</sub>]
    P --> H([Person approves<br/>and sends from Gmail])
    H --> F[Follow-ups · replies<br/>learning loop]
```

Every lead runs as its own LangGraph workflow, and every step is recorded. An interrupted or
failed lead resumes at its first unfinished step instead of starting over.

| Lane | Runs for | Steps | Target |
|---|---|---|---|
| **Fast** | every lead | rule prefilter → batch LLM scoring → contact → light audit → text draft | < 3 min |
| **Heavy** | the day's best leads, or on request | full audit with PDF → logo set → website preview → quality check → redraft with attachments | < 10 min |

Leads with a known need but no contact still get their drafts and wait in **Manual outreach**
for a person to find a route.

## Features

<table>
<tr>
<td width="50%" valign="top">

**🔎 Discovery**
- Search router with free caps and automatic fallback (Serper, SerpAPI, ScrapingDog, Searlo,
  Tavily, Exa)
- Public social posts from the last 8 hours on TikTok, Reddit, X, Threads, YouTube,
  Instagram, Facebook and LinkedIn via licensed providers
- Business search by city and category from OpenStreetMap and free registries (UK, FR, NO)
- Proactive triggers: no website, broken or outdated site, newly registered business

</td>
<td width="50%" valign="top">

**🎯 Qualification and contact**
- Intent score from an LLM plus rule-based signals; low scores stop before any money is spent
- Country, language and time zone on every lead
- One record per business across sources (fuzzy matching), cooldowns, permanent suppression
- Emails come only from the lead's post, site or public bio, are verified, and are never
  guessed

</td>
</tr>
<tr>
<td valign="top">

**🩺 Website audit**
- Desktop and mobile screenshots (Playwright) with a vision design review
- PageSpeed / Lighthouse, axe-core accessibility, technical SEO, security headers, broken links
- Short competitor comparison
- Every finding links to stored evidence; a PDF report is attached for the client

</td>
<td valign="top">

**🎨 Branding and preview**
- Colours, fonts and logo extracted from the existing site
- Three SVG logo concepts, sanitised, exported to PNG and checked against competitor logos
- Website preview built from a tested template (never free-form), filled with verified facts
  and served privately

</td>
</tr>
<tr>
<td valign="top">

**✉️ Proposals and outreach**
- Personalised email in the lead's language; every claim maps to evidence
- Approval queue, then Gmail drafts with attachments, de-duplicated on retry
- Follow-ups, reply classification, unsubscribe links, sending windows in local business hours

</td>
<td valign="top">

**🛡️ Safety and cost control**
- Policy layer in plain code; AI can never override it
- Daily and monthly budget caps plus per-provider free-tier tracking
- Web content is treated as data, never instructions; crawlers block private IP ranges and
  respect robots.txt
- Staged autonomy (1 → 3), switched only from the dashboard

</td>
</tr>
</table>

## Architecture

```mermaid
flowchart LR
    subgraph local [Docker Compose]
        dash[Dashboard<br/>Next.js]
        api[API<br/>FastAPI]
        sched[Scheduler<br/>Arq cron]
        redis[(Redis<br/>job queues)]
        worker[Workers<br/>fast + heavy]
        pg[(PostgreSQL 16)]
        caddy[Caddy<br/>private previews]
    end
    ext[External APIs<br/>Gemini · Groq · search ·<br/>social · registries · PageSpeed]
    gmail[Gmail<br/>drafts · replies]

    dash --> api --> pg
    api --> redis
    sched --> redis --> worker
    worker --> pg
    worker --> ext
    worker -- IMAP --> gmail
    worker -- static builds --> caddy
```

Every vendor (LLM, search, email, verification, storage and each data source) sits behind an
adapter, so a provider can be replaced through configuration. A missing API key switches that
source off and shows it on the Sources page instead of crashing.

<details>
<summary><b>Tech stack</b></summary>

| Area | Tools |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, httpx |
| Workflows and jobs | LangGraph, Arq on Redis |
| Database | PostgreSQL 16 with `pg_trgm` |
| AI | Gemini (structured output, vision, SVG logos), Groq as text fallback |
| Crawling and audit | Playwright, Trafilatura, BeautifulSoup, Lighthouse, axe-core |
| Previews | Next.js, TypeScript, Tailwind CSS templates, Caddy |
| Email | Gmail over IMAP (drafts), React Email templates |
| Dashboard | Next.js 15, React 19, Tailwind CSS 4 |

</details>

## Quick start

**Requirements:** Docker Desktop (or Docker Engine with Compose) and Git. `make` is optional;
on Windows, `.\make.ps1 <target>` provides the same targets.

```bash
git clone https://github.com/clicksone87-ai/Automated-Lead-Outreach-.git
cd Automated-Lead-Outreach-
cp .env.example .env            # fill in the API keys you have; missing ones switch that source off

docker compose build
docker compose up -d postgres redis api dashboard caddy adminer worker worker-heavy scheduler
make migrate                    # database schema
make seed                       # settings, the 100 USD package and source rows
make check-providers            # one live call per configured provider (secrets are never printed)
```

> [!WARNING]
> Start services by name as shown. A bare `docker compose up` also starts the public
> preview tunnel.

| Service | Address |
|---|---|
| Dashboard | http://localhost:3000 |
| API and OpenAPI docs | http://localhost:8000/api/docs |
| Database browser (Adminer) | http://localhost:8081 |
| Website previews | `http://<preview_id>.preview.localhost:8080` |

All ports are bound to `127.0.0.1`. The scheduler then runs discovery, drafting, reply
checks, follow-ups, the weekly report and daily backups on its own.

### Common commands

| Command | What it does |
|---|---|
| `make run-cycle` | run every enabled source once, then every waiting lead |
| `docker compose exec api python -m app.cli run-lead <lead_id>` | run or resume one lead |
| `make logs` | follow the logs |
| `make backup` | database backup now |
| `make test` / `make lint` | tests / ruff, mypy and eslint |

## Dashboard

| Page | Purpose |
|---|---|
| **Overview** | pipeline counts, agent status, costs against caps, deliverability |
| **Leads** | filter by stage, source, country and service; full history per lead |
| **Business search** | find businesses with no or an outdated website by city and category |
| **Approvals** | approve, edit or reject each email |
| **Gmail drafts** | what is waiting in Gmail for a person to send |
| **Manual outreach** | copy-ready replies, DMs and contact-form messages, plus leads that need a contact |
| **Audits · Previews** | audit reports, logo concepts and website previews |
| **Inbox** | positive replies, the offer every email made and the quote → contract → payment → delivery path |
| **Completed · Trash · Not useful** | sent history, restorable deletions (15 days), filtered leads |
| **Sources · Suppressions** | enable or disable sources, health; the permanent do-not-contact list |
| **Reports · Settings** | weekly results; autonomy stage, limits, budgets, languages and industry |

## Testing

```bash
make test        # backend and dashboard tests inside the containers
make lint        # ruff, mypy and eslint/tsc
```

Tests are hermetic: they never read `.env`, never call live APIs, and use recorded fixtures and
mock adapters. Database tests run against a separate `leads_test` database. One end-to-end test
runs a lead through every agent.

## Project structure

```
backend/app/
├── agents/          discovery, requirements, contact_enrichment, audit,
│                    branding, website_builder, proposal, outreach
├── orchestrator/    LangGraph workflows, lanes, queues, scheduler, budgets, quotas
├── policy/          plain-code safety rules (country rules, limits, suppression)
├── adapters/        LLM, search, email, verification, storage and data sources
├── quality/         evidence and asset checks
├── learning/        weekly report and scoring adjustments
└── api/             routes for the dashboard
dashboard/           Next.js dashboard
site-templates/      website preview templates
email-templates/     React Email templates per language
caddy/               private preview server
```

## Documentation

- **[Runbook](docs/RUNBOOK.md)**: setup, daily operation, configuration, deployment and
  troubleshooting
- **[API and endpoints](docs/API_AND_ENDPOINTS.md)**: every endpoint and external service

---

<sub>Map data © OpenStreetMap contributors. Public content only: no logins, private groups,
CAPTCHA bypassing or scraping of Google results, Google Maps or LinkedIn.</sub>
