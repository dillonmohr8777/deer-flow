# VHIN extension boundaries

- This independent package uses `deerflow_extension_api`, FastAPI, Pydantic, and
  the Python standard library. Production code must not import `app.*` or
  `deerflow.*`; the test-only host CSRF integration may import the actual Gateway.
- `vhin_placement/api.py` owns routes and business gates; `models.py` owns bounded
  input validation; `store.py` owns SQLite transactions, idempotency, and audit.
  `static/` is the API-backed dashboard. Keep its contract in sync with the API.
- Resolve identity using the public extension resolver. Require host-stamped
  session auth, the exact configured organization, and an explicit user allowlist.
  Only configured confirmer user IDs can confirm a move-in. Never trust a request
  name, header, checkbox, or storage-owner identity as Justin's authority.
- Grace and Justin share the configured organization/workspace database. Keep
  audit actors and retry keys actor-specific. Cross-organization and unlisted
  access fails closed. Preserve the host CSRF and membership checks.
- Persist source replay receipts, contact suppression, drafts, fee receipts,
  and audit in the private data directory. Case records never enter persona
  memory, the client registry, or the agency queue. No deletes or destructive
  migrations are in scope.
- Directory capacity is not vacancy. Availability expires. A proposed tour is
  not a calendar booking. The application performs no external side effect;
  do not add sender, calendar, billing, model, or provider calls under a misleading
  manual-record endpoint.
- Invoice and collection receipts remain distinct from a signed contract.
  Use integer cents and the Florida business date. Do not silently apply a
  discount, fee percentage, refund, or walkthrough-value option.
- Tests use synthetic data and the existing backend environment. Verify the
  affected HTTP flows, restart persistence, and auth/CSRF gates after changes.
  Run Ruff check and format before handing the package to the parent reviewer.
- Dashboard recommendation results are a snapshot. Clear them at the start of
  every record refresh, and discard older in-flight lookup responses. Exercise
  refresh success, failure, and response races with the offline Node tests.
- `build_test_app` is a test fixture only, never a deployable authentication route.
  Installing/activating this extension and granting actual user membership are
  separate deployment actions; this package does not provision them.
- `roster.py` is the one view of every resident (stage, care needs, next step). The
  dashboard, the tour sheets and the chat tools read it; do not compute a second list.
- `tour_sheet.py` renders the community-facing page and its PDF (`pdf.py`, standard
  library only). A sheet carries age, timeline, budget, payer, preferred area, the
  seven daily-care facts and the tour focus. It never carries contact details, the
  private `care_needs` summary, earlier tours or other communities, and a field holding
  a phone number or email prints as "To confirm". Initials unless the advisor asks
  for the first name. Keep `test_roster_tour_sheet.py` asserting both lists.
- `tools.py` gives the workspace assistant the same reads and writes as the dashboard.
  Each call needs the host-stamped organization and an allowlisted person; stars,
  contracts and community records need the placement owner. Expected problems return a
  plain sentence. The host only offers these tools inside this workspace
  (`PluginContribution.authorize`); the checks in the handler stay anyway.
- Stars are the owner's visit rating on any community. No contract or agreement
  reference gates a rating, and a contract change never clears one.
- Brand name, site, advisor contact, territory and logo come from deployment config
  (`brand_name`, `brand_site`, `advisor_name`, `advisor_contact`, `territory`,
  `brand_logo_file`). No client name, contact or artwork belongs in this public source.
  Another operator or territory is another organization and workspace entry with its
  own database file.
