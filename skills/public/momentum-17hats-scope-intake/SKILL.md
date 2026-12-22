---
name: momentum-17hats-scope-intake
description: Turn a signed 17hats quote and Fireflies sales call notes into a pre-loaded MomoBot workspace with exact Pro/Max tier, enabled/excluded channels, deliverables, and Day-1 starter drafts.
---

# Momentum 17hats Scope & Sales Notes Intake

Use this skill immediately after a client signs their 17hats quote.

## Procedure
1. Collect the 17hats quote/contract text and the Fireflies sales call notes.
2. Call `POST /api/engagements/{client_id}/intake` (or Maya's `ingest_client_scope` tool) so MomoBot deterministically extracts:
   - Tier (`pro` or `max`)
   - Enabled and explicitly excluded channels (for example, "I hate Google Ads" disables `google_ads` and logs it as out-of-scope)
   - Clause-backed `SignedScope` deliverables and `Kickoff` record
   - Day-1 starter prompts tailored to the paid channels
3. Run Maya's `connect_all_profiles` once to queue 1-click official OAuth sign-in cards for every in-scope channel before the kickoff call begins.
