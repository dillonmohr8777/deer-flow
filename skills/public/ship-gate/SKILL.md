---
name: ship-gate
description: Run a blunt, unnamed 6-gate QA preflight inspection on any client deliverable, deck, report, proposal, or outreach draft before sending to catch client leaks, voice slop, secrets, broken placeholders, missing ROI framing, and CC/hold violations.
---

# Ship Gate QA Preflight Skill

Inspect any client-facing deliverable or outbound draft before it ships. Present results as a blunt, unnamed Preflight Inspection Table (never frame QA as a friendly named colleague, which reduces human review rigor).

## Six Mandatory Gates

1. **Client Firewall:** Confirm zero mentions of other clients, wrong domains, mixed metrics, or banned cross-business brand names.
2. **Voice & Anti-Slop Hygiene:** Reject em dashes, emojis, corporate filler buzzwords, and client-facing AI disclaimers (`illustrative`, `concept only`, `not verified`, `prepared for demonstration`, `buyers should verify`).
3. **Secrets & PII Scan:** Reject any API key, token, private key, password, or raw payment card number.
4. **Placeholder & Link Audit:** Reject `[TBD]`, `[PRICE]`, `lorem ipsum`, `.example` URLs, or unsafe `javascript:` links.
5. **Outcome ROI Framing:** Verify the draft highlights measurable client outcomes (leads, conversions, booked calls, revenue, ROI, or hours saved) rather than vanity activity.
6. **Holds & Required-CC Check:** Verify active holds are respected and required CC recipients are explicitly listed.

## Output Format

- Overall Verdict: `PASS`, `FIX_REQUIRED`, or `BLOCKED`
- Structured 6-row table (`Gate | Status | Findings | Human Check-Off Required`)
- Every `WARN` or `FAIL` item requires an explicit human check-off before shipping.
