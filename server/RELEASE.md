# Khadija AI | Release candidate, December 14, 2026

This is a server-only snapshot of the feature branch for internal review. The GitHub main branch and hosted service are separate. No application databases or live keys are included.

## Rehearsal

Use Python 3.13 on Windows. From this directory install requirements with python -m pip install -r requirements.txt in a virtual environment. Run python demo.py --check, then python demo.py. The console prints temporary credentials for http://127.0.0.1:8055/login. Keep the console off screen. Ctrl+C resets all rehearsal records. The launcher uses local Ollama with llama2:7b if present and retains template fallback. No live email can be enabled through the demo launcher.

## Test scope

Run python -m unittest discover in a fresh process with TEST_DATABASE_URL unset for SQLite. PostgreSQL tests erase fixtures. Use only a new disposable loopback database called khadija_automated_test with TEST_DATABASE_URL and KHADIJA_ALLOW_TEST_RESET=yes. Never supply production credentials or database URLs to the tests. The provider boundary is mocked.

## Deployment checklist for the operator

1. Confirm the correct Render service and deployment branch. Verify current plan limits, backups, retention and costs before making any changes. Check that the intended service is not set to deploy an unreviewed branch automatically.
2. Back up production PostgreSQL and verify a restore in staging. Compare existing schemas and confirm the admin account works there. Startup creates tables and indexes and runs the existing contractor migration. Rehearse startup before production. Use a single worker while checking startup DDL.
3. Configure DATABASE_URL for PostgreSQL, KHADIJA_SECURE_COOKIES=1, plus TRUST_PROXY=1 only behind the expected trusted proxy. Keep live integrations disabled during staging and first boot. Make sure the server starts from the server directory and /healthz succeeds. Check dashboard sign-in, draft visibility, publication, public quote, contact permission capture and status updates. A health response alone does not validate the database.
4. The local model runs on loopback only. Use template mode on a hosted service unless the optional metered provider in HANDOVER.md is approved. Do not point a hosted app at a personal computer. The existing 30-second server timeout cannot support a slow 90-second model request. Select a hosting arrangement before promising hosted generation.
5. Optional email adapter uses Resend HTTPS. Confirm the provider, data handling, sender domain, recipient and send authorization first. Configure RESEND_API_KEY and KHADIJA_FROM_EMAIL (plain verified address) in secret settings. KHADIJA_LIVE_EMAIL=1 activates manual live sending on PostgreSQL and disables simulated delivery. Test only with authorized synthetic recipients. Check both provider acceptance and actual inbox delivery. A Pending or Needs review attempt must be reconciled with the provider before any retry. There is no background retry or delivery webhook. Disable the flag and restart to stop new sends. Live email requires an active contractor, recorded consent, Qualified status and a reservation. It never collects payment.
6. Billing, payment collection and SMS are not enabled. On qualification the app reserves one lead price per lead ID, using the current contractor limit and UTC month. Over-budget leads go on Budget hold. Select Qualified again once budget becomes available. Changing status does not release a reservation. Review refund rules, duplicates, historical reservations and contact consent before launch. Legacy qualified leads must be reviewed and requalified to reserve budget before dispatch. Review access controls, logging, abuse handling and retention with the operator.
7. If smoke tests fail, disable external delivery, roll back to the prior tested application revision and verify sign-in and existing data. Preserve newly captured requests. Restore a database only after a reviewed recovery decision.

Provider reference [Send email](https://resend.com/docs/api-reference/emails/send-email) and [Idempotency keys](https://resend.com/docs/dashboard/emails/idempotency-keys).


## External integrations (disabled by default)

Only enable a provider on PostgreSQL with operator approval. Never put credentials in Git. The demo uses SQLite. New integrations are manual. A held request cannot be sent or invoiced. Configure each flag only after staging and disable it to stop new actions. Switching off checkout also disables its webhook, so reconcile open sessions first.

- Resend. Follow step 5 above. Email acceptance is distinct from inbox delivery.
- Twilio. Configure TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM and KHADIJA_SMS_OPT_INS. The latter is a JSON object keyed by contractor UUID with an opted-in US phone number in E.164 format as the value. It must match the saved contractor contact phone. Verify sender registration, explicit opt-in and opt-out handling. Remove revoked numbers from the mapping. Set KHADIJA_SMS=1 to allow a reviewed contractor alert containing only a short lead reference. Customer texts are disabled. An accepted API request does not establish handset delivery.
- Stripe. Use test credentials first. Configure STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET and subscribe to checkout.session.completed at /stripe/webhook on the selected service. Set KHADIJA_CHECKOUT=1. The admin creates one USD card checkout per qualified lead, at the reserved price. Share the link privately with the contractor. This does not auto-send it or charge a saved card. Verify KHADIJA_PUBLIC_ORIGIN and the checkout return destination before staging. The return page never marks a charge paid. Verify the signed event, amount, session, currency, mode and contractor. Confirm the received amount under Reports for the qualification month. Expired, disputed or refunded sessions and uncertain responses require provider reconciliation. Do not use real payments until these processes, pricing and provider costs are approved.
- Test the entire flow with synthetic records and authorized recipients before live activation. Do not mix demo records with real data. No automatic email, SMS or payment retries.

References: [Twilio Messages](https://www.twilio.com/docs/messaging/api/message-resource), [Stripe Checkout](https://docs.stripe.com/api/checkout/sessions/create), [Webhook signatures](https://docs.stripe.com/webhooks/signature).

## Twilio and Jobber pilot

Live actions require PostgreSQL, a signed-in admin, an active contractor, recorded contact permission, a qualified lead with reserved budget, and a matching draft. All actions are off by default. Review the destination, personal data, and provider charges before activating. Do not put tokens in chat, screenshots, Git or public URLs.

### Twilio

1. Use https://www.twilio.com/try-twilio to register and verify the account. Verify the test recipient, sender registration and trial restrictions for that country. Trial rules may block custom messages.
2. In an isolated test service configure the four SMS variables above, including the contractor ID to opted-in number mapping. Check the saved number and sender. Enable KHADIJA_SMS only for the controlled test.
3. Use Leads, then Email drafts, then Send contractor SMS. Click Check SMS delivery to query the existing Twilio message. Sent is distinct from Delivered. The refresh button makes a GET request only. For Failed, Undelivered or Needs review, check Twilio before any further action. Keep the opt-in list synchronized with opt-outs.

### Jobber

1. Follow https://developer.getjobber.com/docs/getting_started/ to register the developer app and connect an isolated test account. Grant only the access needed to read the connected account and create clients. In GraphiQL verify the account ID with query { account { id name } }. Select a supported version from Jobber.
2. Set JOBBER_VERSION to the API version and JOBBER_GRANTS to a secret JSON mapping in the isolated service. Use the form {"contractor-uuid":{"account":"expected-jobber-account-id","access_token":"short-lived-test-token"}}. Enable KHADIJA_JOBBER=1. Do not use a real contractor for the pilot.
3. Qualify a fictional lead with a two-part name. Check for an existing contact in the assigned Jobber account. Verify the name split, email and account ID in the draft. Choose Create Jobber client only if all are correct. Check Jobber for one resulting client. No phone, project description, job or appointment is sent. Do not also import the CSV.
4. One attempt is recorded per lead. A timeout, expired token or mismatch requires provider and database reconciliation. Do not assume an unsuccessful response means nothing was created. A previous local attempt for the same contractor and email blocks another transfer. For renewable credentials use the OAuth deployment instructions below.

## Growth review

Reports evaluates six categories using current monthly counts and published content. Recommendations are checks, not diagnoses. No campaigns or customer records are changed. For optional local prioritization, run python growth_review.py with the intended KHADIJA_DB or DATABASE_URL set, after migrations, on a host with local Ollama and llama2:7b. Application startup can initialize tables. Only aggregate counts and fixed recommendations enter the model. A valid selection is cached for the UTC day. Without the model the checks remain available. No scheduler is installed. Schedule the command only on an approved always-on host with access to both the database and local model.

### Restricted Twilio credentials

For US1 use TWILIO_API_KEY_SID and TWILIO_API_KEY_SECRET with message create and read permissions in place of TWILIO_AUTH_TOKEN. Keep TWILIO_ACCOUNT_SID, TWILIO_FROM and KHADIJA_SMS_OPT_INS. A partial key pair disables the channel. Remove the account token when migrating. Leave KHADIJA_SMS off during the trial. Verify a preset message in Twilio first. The app sends custom alerts and requires an eligible sender and account.

## December 15 release branch additions

### Jobber OAuth

For an approved HTTPS deployment use the exact redirect /oauth/jobber/callback under KHADIJA_PUBLIC_ORIGIN. For the existing Render hostname this is https://khadija-admin.onrender.com/oauth/jobber/callback. The route is unavailable until this release is deployed. Set JOBBER_CLIENT_ID, JOBBER_CLIENT_SECRET, JOBBER_VERSION, KHADIJA_JOBBER=1 and KHADIJA_JOBBER_OAUTH=1 in the intended service. Use a supported Jobber version. Enable account access and only required client creation scopes. Keep refresh rotation enabled. The provider reference is https://developer.getjobber.com/docs/building_your_app/app_authorization/ .

Set JOBBER_ACCOUNTS to a JSON object mapping contractor UUIDs to independently verified Jobber account IDs. A repeated account ID is rejected. Set JOBBER_ENCRYPTION_KEY to a new Fernet key in the secret manager. Generate one per environment in a trusted terminal with Python using cryptography.fernet.Fernet.generate_key(). Back it up separately from PostgreSQL. Replacing it requires reconnecting accounts. Remove legacy JOBBER_GRANTS from OAuth deployments. Do not disable OAuth mode while leaving pilot credentials active.

Only in a test environment, activate the test contractor and use Dashboard > Connect Jobber. Authorize the mapped test account in the same browser session within ten minutes. The app checks the one-use state and PKCE verifier and confirms the Jobber account before storing encrypted credentials. Refresh happens on demand before an approved client transfer. The dashboard link indicates a stored connection, not proof of an unexpired grant. Validate a synthetic contact and a refresh cycle. Review the name split, check for duplicates in Jobber, and avoid the CSV if creation succeeded. For an uncertain result check Jobber before retrying. To disconnect use Unlink Jobber while the contractor is active. If provider revocation fails, revoke inside Jobber. Remove the account mapping when finished. Keep callback query strings out of log exports.

### Operations and scheduled checks

Operations lists provider configuration without displaying keys or contacts. For monitoring, use an approved worker connected to the same intended database. Set KHADIJA_PUBLIC_ORIGIN only when public indexing is approved. Run python operations.py for a single check or python operations.py --watch for hourly checks and a daily growth review. Only use one worker. The process probes the configured HTTPS origin and published contractor paths, saves latest response time and status, and checks for the expected form. No redirects are followed. Browser rendering, full uptime history and external alerting are not covered. Without the local AI model, rule-based checks remain available. No service or schedule has been provisioned on Render.

### Homeowner assistance

The in-browser assistant compares words with example topics, suggests available services, validates coverage and lets the visitor fill the quote form. It never submits a quote, changes a budget, or confirms an appointment. Questions stay in the current page. Qualification remains an admin decision.

## December 15 automation and appointment settings

### Appointment workflow

In Appointments select an active contractor. Open a future 30-minute slot on the hour or half hour. The public page displays up to 60 future openings in the visitor’s time zone. Each request reserves its slot atomically with the quote. The calendar shows requested, confirmed and canceled times. Confirm only after qualifying the lead. Inform the homeowner directly of changes. Email previews include the current appointment state in UTC but are never sent automatically. For an abandoned request cancel the slot and reopen it as needed. While native openings are available the public page hides the external scheduling link. This does not write to an external calendar. Choose a single scheduling system to avoid conflicts.

### Optional growth worker

Run python operations.py once for a controlled test. Use --watch only after provider and operating costs are approved. The worker reads the deployment environment. Use the application environment as well for contractor mappings so dashboards can verify the mapping before showing results. Settings are opt-in. Verify these in a private staging service first.

- KHADIJA_AUTO_DRAFT_IDS is a comma-separated list of contractor IDs. Daily review may generate an unpublished draft for SEO, content or conversion findings. It requires a published page, local Ollama, and no newer version. Unchanged, invalid and fallback copy is skipped. At most one automated draft per contractor per UTC month is stored. Review the full draft and contractor details before publication. Automatic copy generation never uses the paid hosted provider.
- KHADIJA_REFERRAL_SITES is a JSON mapping from contractor ID to a list of up to 50 approved lowercase partner domains. Use links ending in ?utm_medium=referral&partner=directory.example for an enrolled domain. Reports show counts by tag. Growth review flags listings with no tracked visits. Tags are self-reported attribution, not proof of backlink existence, domain authority or lead source.
- KHADIJA_AD_ACCOUNTS maps contractor IDs to unique ten-digit Google Ads customer IDs without separators. Set GOOGLE_ADS_VERSION to an active version such as v26 if supported, plus GOOGLE_ADS_CLIENT_ID, GOOGLE_ADS_CLIENT_SECRET, GOOGLE_ADS_REFRESH_TOKEN and GOOGLE_ADS_DEVELOPER_TOKEN. GOOGLE_ADS_MANAGER_ID is optional. The worker uses a read query only. It reports current Google Ads account-month totals in account currency, including conversions as defined in Ads. It suggests reviewing campaigns with at least ten clicks, positive cost and no conversions. Use a dedicated customer account for each contractor. Review Ads account time zone differences near UTC month boundaries. Ad spend is not automatically added to contractor lead reservations.
- KHADIJA_CALL_NUMBERS maps contractor IDs to unique E.164 numbers. Only enable after testing inbound routing to the correct contractor. This setting immediately replaces the published phone and click-to-call destination. Use a Twilio credential with permission to list calls on TWILIO_ACCOUNT_SID. SMS read permission alone is insufficient. The worker counts inbound records to that number for the UTC month and stores totals only. Completed calls may include voicemail. No call recording or forwarding is provisioned. Exceeding the 20-page limit reports a sync failure instead of a partial count.
- Reports displays the latest provider sync attempt and aggregate totals. Wrong credentials or a mapping change require a new successful worker run. Remove a mapping to stop new API reads for that account. Historical monthly totals remain in provider_metrics. Review data retention and access before deployment.
- Jobber contact creation now checks prior attempts for the same contractor and email across leads. Check the existing client and reconcile uncertain attempts manually. This cannot detect contacts created separately in Jobber.
- Subscribe Stripe to checkout.session.expired as well as checkout.session.completed. An expired link is hidden. Reconcile the session with Stripe before further collection. Refunds, disputes and replacement links still require operator review.

Provider references: [Google Ads reporting](https://developers.google.com/google-ads/api/rest/common/search), [Twilio calls](https://www.twilio.com/docs/voice/api/call-resource).

## Jobber and Stripe acceptance checks

Run python sandbox_check.py on a trusted desktop with Python and Tk. The helper makes read-only HTTPS requests, clears the token field on submission and writes no files. Use a dedicated test account. Do not paste keys in chat or put them in Git. Keep production accounts out of the rehearsal.

### Jobber

1. Follow https://developer.getjobber.com/docs/getting_started/ to create a developer test account and draft app. Enable the minimum permissions needed for client creation. Use GraphiQL on the isolated test account to obtain the expected ID with query { account { id } }. Enter the temporary test token, active version and expected ID in the local checker. This verifies read access only. Avoid opening a new GraphiQL test session after connecting the app through OAuth because this can invalidate the prior refresh token.
2. For authorized staging use the same HTTPS origin as the callback. Subscribe to APP_DISCONNECT at /jobber/webhook. This endpoint verifies the signature over the original request with JOBBER_CLIENT_SECRET and clears the matching grant. Keep clocks synchronized. A notification predating the recorded connection is ignored.
3. Connect the mapped test contractor. Verify one synthetic client in Jobber, try a second transfer for the same contact, and confirm the duplicate guard. Test refresh and unlink. Reconnect and disconnect from Jobber itself. Check that local access disappears. Inspect provider logs for rejected events. No real customer information should be used.

### Stripe

1. Create a sandbox at https://dashboard.stripe.com/ and use an rk_test_ key with Checkout Sessions read permission for the desktop check. The checker lists at most one session without displaying its data. It rejects live key prefixes.
2. Use a separate sandbox key with Checkout Sessions read and write access for the server. Configure the matching webhook signing secret. Subscribe /stripe/webhook to checkout.session.completed and checkout.session.expired on the authorized test host. Use only fictional contractor data.
3. Qualify a lead and create one checkout. Compare its amount and recipient to the reservation. Pay with Stripe test data in sandbox mode only. Verify the signed event and exactly one receipt under Reports. Replaying the event must leave the paid total unchanged.
4. To verify a delayed notification use Leads > Email drafts > Check Stripe payment. It retrieves the existing session and validates identifiers, payment mode, amount and currency before recording a payment. It never creates another payment. A success-page visit alone cannot mark a lead paid. If no session ID was saved after a timeout, inspect Stripe before retrying.
5. Expire a separate unpaid test checkout. Verify the link disappears and the reservation remains unchanged. Review replacement links, disputes and refunds manually before production.

The local checker works without a deployed app. OAuth redirects and incoming webhooks require a reachable authorized test host. A branch push alone does not change a hosted endpoint.
