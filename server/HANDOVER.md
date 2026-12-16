# Khadija AI | Engineering handover
15 December 2026 � Review build � Production approval outstanding

This package covers the contractor-specific lead workflow. The client diagram also describes a managed marketing service. That service still requires development, account connections and operating approval. Do not present this build as an unattended production service.

## Rehearse on Windows

From the extracted server directory in PowerShell with Python 3.13 installed, run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py --check
.\.venv\Scripts\python.exe demo.py
```

Open http://127.0.0.1:8055/login and use the temporary sign-in details in the console. Keep the console off screen. The demo resets when stopped. Use a fresh shell without live credentials, booking links or a public origin. Template generation works offline after installation. Local AI needs Ollama with llama2:7b.

1. Select Canyon Ridge Roofing in Landing Pages. Generate and preview a draft. Check the service descriptions and contact details before publishing.
2. Open its public URL with ?utm_medium=cpc. Use the coverage guide with ZIP 85004, select Roof Repair and submit fictional contact details with permission.
3. Review the request in Leads. Change New to Qualified and check the reservation. When the limit is exceeded, qualification becomes Budget hold. Increase the approved limit or wait for available funds and qualify again. Never bypass the hold.
4. Download the Jobber CSV only for an eligible qualified lead. Confirm that the destination is the assigned contractor's Jobber account. Check for duplicates, review the preview and map columns using Jobber's client import. Treat the CSV as personal data and dispose of it after authorized use. Downloading alone does not create a CRM record. No homeowner SMS consent is implied.
5. In Reports check the funnel and contractor budget. For a $500 budget and one $50 qualified lead, expect $450 remaining and $0 paid until a confirmed payment. Enter gross profit before lead fees and extra advertising costs to model ROI. These inputs are temporary.
6. End the rehearsal with Ctrl+C. For persistent setup review RELEASE.md before starting the application.

## Scope against the client diagram

| Workstream | Included in review build | Remaining for production |
|---|---|---|
| Dedicated pages and content | One page per contractor, local or optional hosted AI copy, template fallback, service and ZIP content, FAQs, version review and publication | Approve branding, claims and any real customer reviews. Opt-in local drafts are available for review. Geographic copy optimization remains open. |
| Search optimization | Configurable canonical URL, structured business data, sitemap, crawler policy | Verify ownership, crawlability and search performance. Automated ranking and keyword work remains open. |
| Authority and backlinks | Approved referral tags, quote counts and inactive listing checks | Link inventory, quality evaluation, outreach approval and monitoring remain open. |
| Google Ads | Optional Google Ads account-level spend, clicks, conversions and campaign review prompts | Campaign account access, attribution, bid management, creative testing and spend authorization remain open. No ads run here. |
| Conversion analytics | Form starts, views, submissions, click counts, optional CTA test, cost and ROI estimates | Reconcile with real acquisition costs. Expand tests to forms and offers. Event counts can include bots and repeat visits. |
| Site health | Optional hourly HTTPS and form checks, Operations dashboard and automated regression suite | Provision the worker, route alerts, review maintenance and rehearse restore. |
| Routing and billing | Single assigned contractor, consent, admin qualification, budget reservation, over-limit hold, reviewed delivery, SMS delivery checks and Stripe checkout controls | Verify Resend sender, Twilio number and opt-ins, Stripe test checkout and signed callbacks. Define refunds and reconciliation. No automatic delivery or recurring billing. |
| Jobber | Scoped CSV export and optional API client creation with a short-lived token | Verify sample import. Verify API client creation in a test account. OAuth, PKCE, account binding and encrypted token rotation are implemented. Verify OAuth and disconnect events with Jobber, check for existing remote contacts and synchronize project data. |
| Booking and calls | Native appointment requests, reviewed confirmation, external link fallback and optional Twilio inbound call totals | Verify routing and live call records. External calendar sync and call-to-sale attribution remain open. |
| Homeowner chat | Local conversational service suggestions and ZIP checks prefill the quote form | Add escalation if requested. Admin approval controls qualification. |

## Optional settings

Keep secrets in the service secret store. No credentials are distributed with this package.

- KHADIJA_PUBLIC_ORIGIN specifies the approved HTTPS origin with no path. Setting it opts active published pages into indexing and sets the Stripe return origin. Without it pages use noindex and checkout falls back to the existing Render origin. Check /robots.txt, /sitemap.xml, canonical links and unpublish behavior before enabling search.
- KHADIJA_HOSTED_AI=1 and OPENAI_API_KEY enable an optional metered gpt-4o-mini draft provider. Leave off until cost and data processing are approved. Only predefined service categories and voice go into the prompt. Test with a sample draft before use. Templates remain available on failure.
- KHADIJA_BOOKING_LINKS is a JSON object mapping contractor IDs to approved public HTTPS scheduling links. Never include tokens. Leave unset to hide links.
- KHADIJA_CTA_TEST_IDS is a comma-separated list of participating contractor IDs. Variants rotate randomly per page load. Monthly results are grouped by version. Do not add those counts to source totals.
- Use utm_medium values cpc, ppc, organic, social, referral or email. Untagged traffic is grouped separately. These are first-party event counts, not unique people. Review the event retention period and public request limits before launch.
- For email, SMS and payment variables follow RELEASE.md. A standalone Resend inbox test succeeded. No production provider workflow was certified.

## Growth review and provider pilot

Reports flags growth issues and supports optional local AI prioritization. See RELEASE.md for the pilot instructions. The optional worker in operations.py can run hourly monitoring, monthly campaign and call reporting, daily prioritization and unpublished content drafting. No recurring worker or live service is enabled by this package.

## Release gate

75 application tests passed on disposable PostgreSQL. SQLite discovery passed all 77 tests, including two additional database-independent sandbox checker tests. Provider behavior was simulated. Local Edge checks exercised service selection, appointment availability and admin navigation using fictional data. A real local model generated an unpublished second draft and the first version stayed public. No live contractor messages, ad purchases or payments were made during this release work.

The release branch is release/khadija-integrations-20261214. Production remains separate. Review the diff, verify the database plan and expiration, back up and restore to staging, and rehearse startup with live actions disabled. Confirm consent text, provider costs, permissions, monitoring and rollback with the owner. Test end to end with authorized recipients. Obtain approval before merging or changing Render. Never run database-reset tests on staging or production.

References: [Jobber client import](https://help.getjobber.com/en/articles/import-clients/), [Jobber token rotation](https://developer.getjobber.com/docs/building_your_app/refresh_token_rotation/), [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs/).
