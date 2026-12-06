# PROGRESS: momo voice before-enable fixes (branch claude/momo-voice-before-enable-20261206)

All four items implemented, tested and committed. Not merged, not deployed.

1. Client allowlist: GET/POST ^/api/voice/session$ in client_boundary.py; test in tests/test_client_route_boundary.py.
2. Consent: idle-state notice (Start / Not now), End without saving, discard on pagehide/unmount/disconnect unless consented; frontend panel tests.
3. Rate limit: 6 per 600s per actor, 429 + Retry-After, in-memory; tests in tests/test_voice_session.py.
4. voice.allow_openai_for_clients (default false) travels in signed token metadata; worker refuses openai for client audience; tests in voice/tests; README + config.example.yaml updated.

Verified (this session): backend 198 passed (route boundary, voice session, vhin boundary), voice 47 passed, frontend pnpm test 2847 passed, pnpm check clean, ruff clean on changed Python.
Not run: live LiveKit call, real browser mic, deploy.
Known limits: a refused openai dispatch leaves no agent in the room; momo.request_human requests made mid-call are not undone by End without saving.
