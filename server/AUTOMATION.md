# Automatic contractor delivery

This release adds one PostgreSQL table, qualification_tasks. No additional hosting service is required. Automatic delivery is disabled without KHADIJA_AUTO_CHANNELS. Both published demo listings stay locked even when provider keys are configured. Use a separate, authorized pilot contractor with a controlled inbox, opted-in phone and test accounts.

## Rollout order

Store credentials in the service environment. Keep them out of source control, screenshots and chat. Configure one channel at a time and use a new fictional lead for each check. Only use approved test recipients. Provider usage can incur fees.

1. Email. Set KHADIJA_LIVE_EMAIL=1, RESEND_API_KEY and KHADIJA_FROM_EMAIL (plain sender address). Check every notification address on the contractor before enabling. The contractor email includes the homeowner's submitted contact information and message. Homeowner email remains manual.
2. SMS. Set KHADIJA_SMS=1, TWILIO_ACCOUNT_SID, TWILIO_API_KEY_SID, TWILIO_API_KEY_SECRET and TWILIO_FROM. Set KHADIJA_SMS_OPT_INS to a JSON object mapping contractor ID to the confirmed +1 number. Remove revoked entries. The alert includes only a lead reference. Use Check SMS delivery for final status.
3. Jobber. Configure KHADIJA_JOBBER=1, KHADIJA_JOBBER_OAUTH=1, JOBBER_VERSION, JOBBER_CLIENT_ID, JOBBER_CLIENT_SECRET, JOBBER_ENCRYPTION_KEY and JOBBER_ACCOUNTS. Connect the test company through the dashboard. Verify the account ID before enabling. The callback is /oauth/jobber/callback. Configure /jobber/webhook for disconnect. Automatic creation sends the name and email of a qualified homeowner. Review single-word names and duplicate contacts manually. Existing remote contacts are not synchronized.
4. Stripe. Set KHADIJA_CHECKOUT=1, STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET for the same sandbox. Configure /stripe/webhook for checkout.session.completed and checkout.session.expired. Test the private link in the assigned contractor's portal. Only the contractor initiates payment. Check the signed receipt, amount and unchanged reservation. No recurring charges are configured.

## Activation

Use the contractor ID from the administration API. The following example enables only contractor notifications for the specified pilot ID. Add jobber and checkout to the array only after provider verification.

    KHADIJA_AUTO_CHANNELS={"PILOT_CONTRACTOR_ID":["email","sms"]}

Test a new quote. Before approval, verify no provider action. Qualify the lead, then reopen Delivery & payments. Confirm each provider receipt independently. Test a budget hold and a repeated qualification. Each lead and channel has at most one automatic queue entry. No historical leads are scanned. Requalifying an old lead can create its first task if none exists.

## Operations

The web process runs a background thread after qualification. Later requests resume outstanding work. A sleeping or interrupted service can delay delivery. Tasks older than one hour are skipped. Processing interrupted for ten minutes requires review. Accepted means the provider acknowledged a request. It does not guarantee delivery. Check the channel record for subsequent payment or SMS status.

Not ready indicates missing configuration or an ineligible action. Skipped means the request expired or eligibility changed. For Needs review or a stuck Pending attempt, check the provider before taking further action. No automatic retries for uncertain outcomes.

To pause new automatic work, remove the pilot ID from KHADIJA_AUTO_CHANNELS and restart the service. Disable the individual provider flags to also disable manual actions. Check pending tasks and provider receipts before resuming. Keep the Stripe webhook available while outstanding payments are being reconciled.
