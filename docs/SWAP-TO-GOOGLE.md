# Swapping the fakes for Google Sheets and a real mailbox (not run)

Not run: this repo has no Google account and no mail account. The steps below were written from the n8n node
list and the public Sheets API reference as the builder remembers them; nothing here was tried.

## Google Sheets
1. In n8n, create a Google Sheets OAuth2 credential (Google Cloud project with the Sheets API enabled, an OAuth
   client of type "Web application", the n8n OAuth callback URL as redirect URI).
2. Make a spreadsheet with a sheet named `Leads` and the eight columns the workflow writes: short `lead_hash`,
   e-mail, company, status, score, segment, source, reason.
3. Replace the three HTTP Request nodes "Row: qualified", "Row: not qualified" and "Row: needs review" by Google
   Sheets nodes (operation "Append Row"), with the same eight values mapped to the columns; or keep the HTTP
   Request nodes, point `SHEETS_API_URL` at `https://sheets.googleapis.com`, set `SHEET_ID` to the spreadsheet id
   and add the Google credential to those nodes (the request shape of `fakes/sheets_api.py` is the
   `spreadsheets.values.append` shape).
4. The Respond to Webhook node answers with the append reply; the real reply has the same top-level keys as the
   fake (`spreadsheetId`, `tableRange`, `updates`), as far as the builder remembers the reference.

## Mail
1. Replace the SMTP credential "SMTP sink (local fake)" by a credential for a real SMTP server (host, port, TLS,
   user and password), or by a Gmail credential with a Gmail node that creates a draft instead of sending.
2. The draft text has an internal note at the end (score, segment, reason); remove it before anything is sent.

## What changes in the checks
`scripts/check_run.py` reads the fake's CSV files and the sink's `.eml` files; with real services those checks do
not apply. The service, the rules and the workflow branches stay the same.
