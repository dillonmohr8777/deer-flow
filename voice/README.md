# Talk to Momo: realtime voice agent

A LiveKit Agents worker that lets a client (or a staff member) talk to Momo by
voice from the client workspace. Momo opens with an AI and transcription
notice, walks through the kickoff questions, records answers as a draft note
for the account manager, can read the latest report summary and a weekly
update preview when the person may see them, and hands off with "I'll have
your account manager reach out." Nothing is ever sent to anyone automatically.

The feature is off by default. It needs all three parts:

| Part | Where | What it does |
| --- | --- | --- |
| Gateway endpoint | `backend/app/gateway/routers/voice.py` | `GET /api/voice/session` says only whether voice is on. `POST /api/voice/session`: 404 unless `voice.enabled`; mints a short-lived LiveKit join token for a fresh room, only for a client the caller can see in the portal roster |
| Worker | `voice/` (this folder) | Always registered with LiveKit; the token dispatches it into each new room, one `AgentSession` per conversation |
| Panel | `frontend/src/components/workspace/voice/`, `frontend/src/core/voice/` | "Talk to Momo" in the client inbox (client and staff views): connect, live transcript, mute, end; saves the transcript as a draft. When voice is off, clients see nothing and staff see one muted line. `livekit-client` loads only when the call starts |

## How a conversation works

1. The person presses **Talk to Momo**. The panel calls `POST /api/voice/session`
   with the client id. The gateway checks the person can see that client, then
   returns `{url, token, room, identity, consent}`. The token lets this one
   person join this one room (microphone only) and dispatches the agent named
   `voice.agent_name` with metadata `{conversation_id, client_id, client_name,
   audience, user_identity}`. No account id and no gateway credential are in it.
2. The panel shows the consent line, joins the room and turns the microphone on.
3. The worker starts an `AgentSession` with the configured realtime model,
   listening only to `user_identity`. Momo's first words are the consent line.
4. Tools run in the person's browser over LiveKit participant RPC (below), so
   the agent can never reach more than the person already can.
5. On **End** (or when Momo calls `end_call`, or the room closes), the browser
   saves the transcript once as a draft for the account manager. If the person
   declined the notice, nothing is saved.

Audio is not stored. The worker starts the session with `record=False`, which
turns off LiveKit's audio, transcript and trace recording regardless of the
server default.

## Tools (browser RPC)

The agent calls `perform_rpc` on the person's participant. The browser has a
fixed handler per method; it picks the endpoint and the client id itself and
uses the person's existing session cookie. The agent only supplies spoken
content. Each handler also checks that the caller is the agent participant.

| RPC method | Agent tool | Browser does | Who gets data today |
| --- | --- | --- | --- |
| `momo.get_engagement` | `get_engagement` | `GET /api/engagements/{client_id}` (engagement record, kickoff questions) | Staff with access to the client, once the engagements API is merged. Otherwise the agent uses its standard question list (`persona.py`) |
| `momo.record_kickoff_answer` | `record_kickoff_answer` | Adds the answer to the conversation's draft (kept in the tab, saved at the end) | Everyone |
| `momo.get_report_summary` | `get_report_summary` | `GET /api/client-reports/{client_id}/summary` | Once the client report summary API is merged |
| `momo.get_weekly_update_preview` | `get_weekly_update_preview` | `GET /api/weekly-updates/{client_id}/preview?week=N` | Staff, once the weekly update API is merged |
| `momo.request_human` | `request_human` | `POST /api/client-portal/threads` (a request in the account manager's inbox) | Everyone who can use the portal |
| `momo.end_call` | `end_call` | Saves the transcript draft, then leaves the room | Everyone |

A 403, 404 or 503 from any endpoint becomes "not available" for the model,
which is told to say so instead of guessing.

Transcript save target: staff conversations append a note with
`POST /api/engagements/{client_id}/kickoff/notes` (falls back to a portal
request when that API is absent); client conversations become a portal
request (`POST /api/client-portal/threads`, idempotent per conversation). Both
are drafts for the account manager. Neither sends anything.

## Providers

`VOICE_PROVIDER=gemini` (default) or `VOICE_PROVIDER=openai`.

| Variable | Default | Notes |
| --- | --- | --- |
| `VOICE_PROVIDER` | `gemini` | `gemini` or `openai` |
| `VOICE_AGENT_NAME` | `momo-voice` | Must equal `voice.agent_name` in the gateway's `config.yaml` |
| `VOICE_GEMINI_MODEL` | `gemini-3.8-live` | Any Live API model id your Vertex AI project can use |
| `GOOGLE_CLOUD_PROJECT` | none (required for Gemini) | Vertex AI project |
| `GOOGLE_CLOUD_LOCATION` | `us-central1` | Vertex AI region |
| `GOOGLE_APPLICATION_CREDENTIALS` | none | Service account file, or any other Google Cloud auth method |
| `VOICE_GEMINI_VOICE` | `Puck` | |
| `VOICE_OPENAI_MODEL` | `gpt-realtime-2.1-mini` | |
| `OPENAI_API_KEY` | none (required for OpenAI) | |
| `VOICE_OPENAI_VOICE` | `marin` | |
| `VOICE_RPC_TIMEOUT_SECONDS` | `8` | 1 to 30 |
| `VOICE_MAX_MINUTES` | `30` | Hard cap per conversation, 1 to 120 |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | none | Same LiveKit project as the gateway |

Gemini runs on Vertex AI only (never the consumer Gemini API) with session
resumption off: `livekit-plugins-google` 1.9.1 always asks for resumable
sessions, and `providers.py` removes that from the connect config
(`tests/test_config_and_providers.py` builds the real config to prove it). Data
caching and retention settings that live on the Google Cloud project itself are
not controlled from here; check them on the project before going live.
OpenAI Realtime keeps data per your OpenAI organization's retention settings.

## Run it locally

Needs Python 3.12, [uv](https://docs.astral.sh/uv/), and a LiveKit server.

```bash
# 1. LiveKit in dev mode (key "devkey", secret "secret", ws://localhost:7880)
livekit-server --dev

# 2. The worker
cd voice
uv sync
export LIVEKIT_URL=ws://localhost:7880 LIVEKIT_API_KEY=devkey LIVEKIT_API_SECRET=secret
export VOICE_PROVIDER=gemini GOOGLE_CLOUD_PROJECT=<your-project>   # or VOICE_PROVIDER=openai OPENAI_API_KEY=...
uv run python -m momo_voice dev

# 3. The gateway: in config.yaml set
#    voice: {enabled: true, livekit_url: ws://localhost:7880}
#    and export LIVEKIT_API_KEY / LIVEKIT_API_SECRET for the gateway process.
```

Open a client workspace inbox and press **Talk to Momo**.

Tests use fakes only (no LiveKit server, no model provider, no network):

```bash
cd voice && uv run pytest -q && uv run ruff check .
cd backend && uv run pytest tests/test_voice_session.py -q
cd frontend && pnpm test tests/unit/core/voice tests/unit/components/workspace/talk-to-momo-panel
```

## Hosting

**Self-hosted LiveKit beside MomoBot.** Run `livekit-server` (single binary or
the official container) on the same host or a small VM next to it, with its own
key and secret in its config file. It needs a TLS WebSocket address the browser
can reach (put it behind the existing reverse proxy) and UDP ports open for
media (LiveKit's docs list the ranges). Run the worker with the systemd unit in
`deploy/`. Nothing in this folder changes the existing MomoBot deploy files.

**LiveKit Cloud.** Create a project, use its WebSocket URL and an API key pair
for both the gateway and the worker. Run the worker anywhere with outbound
internet (the unit file works as is). Check the project's recording and
observability settings; the worker already passes `record=False`.

`deploy/momo-voice.service` and `deploy/momo-voice.env.example` are templates
with placeholders only. Keep real values in an environment file readable only by
the service user (mode 0600), never in Git.

## Before it goes live

- Turn on with `voice.enabled: true` in the gateway config (default off).
- Client-role accounts: the gateway's client route boundary is default deny, so
  `GET` and `POST /api/voice/session` need a one-line allow rule there before people
  with the `client` system role can start a call. Staff and portal contacts
  that are not `client` role work today.
- Decide which account holds the provider keys and pays for usage, and whether
  LiveKit is self-hosted or LiveKit Cloud.
- Phone calls are not part of this build (browser only). A phone number would
  need LiveKit SIP and a carrier trunk.
