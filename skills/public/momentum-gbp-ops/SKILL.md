---
name: momentum-gbp-ops
description: Manage Google Business Profile weekly posts, photos, review replies, Q&A answers, and regular/holiday hours under Google's Oct 6 2026 Maps policy and MomoBot Approvals governance.
---

# Momentum Google Business Profile Ops

Use this skill for MomoBot Pro and Max GBP operations.

## Rules
1. Follow Google's Oct 6, 2026 Maps post policy: never put raw phone numbers, email addresses, raw URLs, or banned CTA phrases ("call now", "call today") inside GBP post copy — use structured CTA buttons (`BOOK`, `LEARN_MORE`, `CALL`).
2. Route every mutation through the typed Approvals action types:
   - `gbp_post` for weekly updates, events, and offers
   - `gbp_photo` for verified HTTPS business photos (`COVER`, `EXTERIOR`, `INTERIOR`, `TEAM`, `PRODUCT`)
   - `gbp_review_reply` for polite, specific owner review replies
   - `gbp_qa_answer` for public customer Q&A answers
   - `gbp_hours_update` for regular and holiday `special_hours` (e.g., Dec 24 early close, Dec 25 closed)
3. Respect the workspace's `kill_switch_active` and `execution_mode` (`approve_first` vs `full_approval_autopilot`).
