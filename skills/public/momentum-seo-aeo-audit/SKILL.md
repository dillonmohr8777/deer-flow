---
name: momentum-seo-aeo-audit
description: Run a Momentum Pro/Max 24-hour SEO + AEO visibility audit covering Google rankings, site speed, Schema.org JSON-LD, FAQ coverage, and AI answer checks (ChatGPT, Gemini, Claude, Perplexity).
---

# Momentum SEO + AEO Visibility Audit

Use this skill for MomoBot Pro and Max clients to inspect both search engines: **Google (SEO)** and **AI Assistants (AEO)**.

## Procedure
1. Check workspace scope (`GET /api/autonomy/policy`) to verify `seo` and/or `aeo` are enabled.
2. Run a read-only AEO readiness audit via `POST /api/publishing/aeo-audit` (checks `<title>`, meta description, single `<h1>`, `LocalBusiness`/`Organization` JSON-LD, `FAQPage` schema, FAQ headings, and produces the 4-engine probe matrix for ChatGPT, Gemini, Claude, and Perplexity).
3. Run PageSpeed / Safe Browsing via Maya (`run_google_pagespeed_audit`) or Google Search Console read-only queries.
4. Draft concrete, answer-first page fixes, JSON-LD blocks, and local service-area page drafts.
5. File all WordPress or site preview updates through the Approvals inbox (`wordpress_draft` / `site_preview_deploy`) — never push live changes outside policy.
