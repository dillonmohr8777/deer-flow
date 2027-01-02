---
name: momentum-ads-waste-mining
description: "Run MomoBot Max weekly Google Ads and Meta Ads optimization: search-term mining, negative keywords, ad copy tests, audience/retargeting drafts, and budget moves within hard workspace spend caps."
---

# Momentum Ads Waste Mining & Budget-Capped Optimization

Use this skill for MomoBot Max workspaces with `google_ads` and/or `meta_ads` enabled.

## Procedure
1. Read `GET /api/autonomy/policy` first to confirm tier `max`, channel enabled, `kill_switch_active == false`, and exact `daily_ad_spend_cap_usd`, `monthly_ad_spend_cap_usd`, and `max_budget_delta_pct`.
2. Pull read-only performance via `google_ads_report` and/or `meta_ads_insights`.
3. Propose strictly validated PAUSED drafts through Approvals:
   - Google Ads (`ad_change`): `add_negative_keywords`, `draft_rsa` (headlines <= 30 chars, descriptions <= 90 chars), `adjust_budget`, `pause_campaign`.
   - Meta Ads (`meta_ad_change`): `update_audience`, `draft_creative`, `retargeting_rule`, `adjust_budget`, `pause_campaign`.
4. Never exceed workspace daily/monthly caps or budget-delta limits. Ad spend is always paid direct to Google or Meta, never marked up.
