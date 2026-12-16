# Khadija AI | Roofing lead generation

[Open the hosted dashboard](https://khadija-admin.onrender.com/login) · [Engineering handover](server/HANDOVER.md) · [Provider setup](server/RELEASE.md)

## Manager review · December 15, 2026

The application lives in **server/**. The static files at the repository root are the original design prototypes.

1. Sign in with an authorized account and review contractor settings and monthly budget.
2. Preview a dedicated landing page and review its copy before publishing.
3. Review incoming requests. Admin qualification counts against the budget. Over-budget delivery is held.
4. Review lead activity, appointments and contractor performance.

Use the isolated demo described in the handover for fictional leads and payment rehearsals. Keep real customer data out of demonstrations.

## Verification and launch limits

77 automated tests passed with temporary PostgreSQL. A Stripe sandbox payment recorded $50 paid with $450 remaining on a $500 example budget. Resend email and Twilio SMS were tested separately.

Live provider delivery, Jobber synchronization, Stripe webhook reconciliation and production billing need hosted configuration and end-to-end verification. AI drafts require review. Continuous advertising, backlink outreach and autonomous campaign management remain outside the verified workflow.

## Original static prototype documentation

## Contents

| Path | What it is |
|---|---|
| `prototypes/dashboard/` | Admin dashboard: contractors, leads, budget control, auto-pause when a budget is reached |
| `prototypes/landing/moran/` | Moran Roofing landing page |
| `prototypes/landing/abrc/` | A Better Roofing Company landing page |
| `assets/logos/` | Khadija logo (full, reversed, icon) as SVG |
| `docs/` | Notes: deployment options and pitch |

## Run locally

No build step. Open `index.html` in a browser, or run `python3 -m http.server` in this folder and visit http://localhost:8000.

## How the prototypes work

- **Budget rule:** a lead is assigned only if `spent + price <= budget`. When no contractor has budget left, marketing is OFF and new leads are unassigned.
- **Config-driven landing pages:** each page has one `CONFIG` object at the top of its script. A new contractor is a copy of a page plus a new `CONFIG`.
- **No real data:** forms store and send nothing. All pages carry `noindex`.

## Static prototype hosting only

Cloudflare Pages, Netlify or GitHub Pages: no build command, publish directory is the repo root.

## Status and open questions

Business questions for Br Nader (price per lead, lead handoff, billable definition, company name, third client Roofing & Beyond, service-area filtering, SMS consent storage) are tracked in `docs/`.

## Next phase

Real database (contractors, leads, budgets, consent), lead router, service-area and service matching, contractor notifications.
