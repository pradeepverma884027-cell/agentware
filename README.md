# Life Admin Agent

A local-first bill and paperwork assistant built from the supplied PRD. Bills are classified into a human review queue; payment preparation requires explicit approval and a PIN. The app never sends money. After the undo window, it shows bank bill-pay instructions and records a user's confirmation separately from verified bank settlement.

## Run locally

1. Configure the backend: copy `backend/.env.example` to `backend/.env` and add your Clerk keys. Plaid Sandbox, Google OAuth, and OpenAI credentials are optional; their respective features stay unavailable until configured.
2. Install the backend dependencies in PowerShell:

   ```powershell
   cd backend
   py -3.13 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. In another terminal, create `frontend/.env` with `VITE_CLERK_PUBLISHABLE_KEY=pk_test_demo` for local demo mode, then run:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

   `npm run dev` starts the API on port 8001 and Vite together. Vite uses port 5173 when available, automatically selects the next free port if needed, and proxies `/api/*` to the API. Open the exact `Local` URL printed by Vite; do not append `--port` or `--strictPort`.

SQLite is initialized and seeded on API startup. Demo sample bills, accounts, and the medical form are synthetic. The demo user's seeded bills have review approvals available. Creating a payment intent for a payee with fewer than three completed, user-confirmed payments starts a 48-hour safety hold, as required by the PRD.

## Optional integrations

- **Gmail:** set `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, and `GMAIL_REDIRECT_URI`. Register the redirect URI in the Google OAuth client and enable Gmail API. The app requests read-only access and only imports recent messages.
- **Plaid Sandbox:** set `PLAID_CLIENT_ID` and `PLAID_SECRET`. The Settings page connects accounts through Plaid Link and can request incremental transaction syncs. Access tokens are stored in the local SQLite database so cursors can continue across syncs; do not use production bank credentials with this demo app.
- **Form vision:** set `OPENAI_API_KEY` to enable optional PDF field extraction. Without it, profile autofill and manual field editing remain available.
- **Daily digest email:** set `SENDGRID_API_KEY` and a verified `SENDGRID_FROM_EMAIL` to send the digest automatically each day at midnight UTC. The Dashboard also previews the digest and offers a send-now action.

Provider OAuth tokens and Plaid access tokens are held in local SQLite for this local demo. Keep `backend/.env` and the SQLite database private; use test credentials only.

## Safety and evaluation

The application enforces a $500 per-transaction cap, a rolling $2,000 24-hour cap, a $10,000 calendar-month cap, duplicate idempotency checks, Tier 3 human approval, a 30-second undo window, new-payee holds, and injection review. Dashboard metrics come from recorded evaluation data; metrics without enough measured samples remain blank. `backend/data/eval/ground_truth.json` is the 20-email classifier baseline. `dataset/prd_v6/` contains a separate synthetic, mixed-source PRD reference corpus (PDFs, email/link messages, and a photo) with expected labels; it is not yet an evaluated multimodal benchmark and does not represent real-world accuracy.

Tier 3 approval supports a platform passkey (WebAuthn user verification) or the salted 6-digit PIN fallback. Register passkeys from `localhost` or HTTPS; browser LAN IP addresses are not secure origins. Push alerts use a live SSE connection while the app is open, with browser notification popups when permitted. Appointment drafts can be entered or extracted from a pasted email, then confirmed or skipped; confirmation downloads an `.ics` calendar event. Payment instructions include a bank bill-pay landing-page link when the selected account name identifies a supported bank; the app still does not submit payments.

The GitHub Actions workflow builds the frontend and checks the required prompt-injection corpus. To enable Gmail or Plaid, use their Sandbox/test credentials and complete their provider-side OAuth setup.
