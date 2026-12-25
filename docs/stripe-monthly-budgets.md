# Contractor prepayments

Default mode is sandbox. No scheduled debits. The contractor uses a private invitation or portal link to make one hosted USD card payment per UTC calendar month. Existing individual-lead plans remain unchanged. The monthly funding list is separate from per-lead receipts.

## Sandbox
Keep STRIPE_SECRET_KEY set to a test key. The existing /stripe/webhook accepts signed sandbox sessions with STRIPE_WEBHOOK_SECRET. Alternatively use /stripe/budget-webhook with STRIPE_BUDGET_TEST_WEBHOOK_SECRET. Subscribe to checkout.session.completed and checkout.session.expired. For development set KHADIJA_PREPAID_SANDBOX=1. Neither secret belongs in source control.

## Future production change, only after written approval
1. Finance activates the client-owned Stripe account, verifies payout banking and confirms charges and payouts are enabled. Agree on pricing, cancellation, refund and unused balance terms first.
2. In live Workbench add https://khadija-admin.onrender.com/stripe/budget-webhook for checkout.session.completed and checkout.session.expired. Put the live signing secret in STRIPE_BUDGET_LIVE_WEBHOOK_SECRET and a live key with Checkout Session creation and retrieval permissions in STRIPE_BUDGET_LIVE_KEY in Render. Do not change the shared per-lead credentials.
3. Back up records. Resolve pending sandbox sessions. Existing sandbox invitations are intentionally inactive in live mode. Do not convert paid demo records into cash receipts. Enroll new production profiles separately with verified contact and pricing. Existing contractors on other billing plans require separate enrollment and reconciliation.
4. With approval only, set KHADIJA_BUDGET_MODE=live and KHADIJA_BUDGET_LIVE_APPROVED=1. Redeploy. Confirm the admin label and contractor link both show live. No automatic renewal. Checkout closes during the last 32 minutes of the UTC month.
5. Review the first authorized charge, webhook delivery, receipt, activation and payout. Handle disputes and refunds manually in Stripe and pause affected listings pending reconciliation. Never use test cards in live mode.
6. To stop new live checkouts unset KHADIJA_BUDGET_LIVE_APPROVED, stop new invitations and expire open links in Stripe. Reconcile in-flight payments with Stripe before changing mode. Do not switch to sandbox as a substitute for reconciling live payments.
