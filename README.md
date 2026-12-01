# Khadija Lead Generation Corp. – Platform

Lead generation and management platform for roofing contractors. This repo holds the **Day 1 prototypes** (static HTML, sample data, no backend, no cost).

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

## Deploy (free)

Cloudflare Pages, Netlify or GitHub Pages: no build command, publish directory is the repo root.

## Status and open questions

Business questions for Br Nader (price per lead, lead handoff, billable definition, company name, third client Roofing & Beyond, service-area filtering, SMS consent storage) are tracked in `docs/`.

## Next phase

Real database (contractors, leads, budgets, consent), lead router, service-area and service matching, contractor notifications.
