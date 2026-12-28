# Call Answering Agent

An AI receptionist for the calls you can't pick up. It answers, finds out who
is calling and what they want, files the call into a CRM, and pings you only
when it's worth interrupting you for.

Built for Indian mobile numbers, where you can't point a SIM at a cloud service
directly. Your phone rings first; only the calls you miss roll over to the
agent. See **[SETUP-INDIA.md](SETUP-INDIA.md)** for that wiring — it's the part
that isn't obvious.

## What happens on a call

1. You don't answer. Conditional forwarding sends the caller to an Exotel
   Exophone, which streams the audio here over a websocket.
2. Deepgram transcribes, **Claude Opus 5** runs the conversation at low effort
   for latency, Cartesia speaks. The agent gets the caller's name, their
   company, what they actually want, how urgent it is, and a callback number.
3. It hangs up when it has what it needs — or immediately, politely, if it's a
   cold sales pitch.
4. After the call, Claude re-reads the transcript at full effort and produces a
   structured record: category, urgency 1–5, summary, intent, extracted
   details.
5. Business calls notify you. Spam and sales calls do not — they just show up
   in the evening digest so you can confirm nothing was missed.

The agent never quotes prices, never commits you to anything, never gives out
your details, and admits it's an AI if asked directly.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env      # then fill it in
python -m callagent.digest --help 2>/dev/null || true
uvicorn callagent.server:app --host 0.0.0.0 --port 8080
```

You need API keys for **Anthropic**, **Deepgram**, **Cartesia** and **Exotel**.
Everything else in `.env` is optional — any notification channel you leave
blank is simply skipped.

### Notifications

Configure as many as you want; they fire in parallel and one failing never
blocks the others.

| Channel | Setup cost | Notes |
|---|---|---|
| **Telegram** | Minutes | No verification. Start here. Sends a tappable call button. |
| **Slack** | Minutes | Incoming webhook URL. |
| **Email** | Minutes | Per-call alerts plus the daily digest. |
| **WhatsApp** | Days | Meta Cloud API, needs a verified WABA and an approved template. |
| **SMS** | Days | Via Exotel. Needs DLT template registration. |

`NOTIFY_URGENCY_THRESHOLD` (default 3) controls how loud it is. Raise it to 4
to only be interrupted for same-day matters.

Daily digest, from cron:

```
0 20 * * *  cd /srv/call-agent && .venv/bin/python -m callagent.digest
```

## The CRM

A dashboard at `/` (HTTP basic auth) showing what's waiting on you, and a JSON
API underneath:

| Endpoint | Does |
|---|---|
| `GET /api/calls?min_urgency=4&days=7` | Filter calls |
| `GET /api/calls/{id}` | One call with its full transcript |
| `POST /api/calls/{id}/status?new_status=called_back` | Mark handled |
| `POST /api/contacts/{phone}/block` | Hang up on this number in future |
| `POST /api/contacts/{phone}/vip` | Greet by name, treat as urgent |

Marking someone VIP feeds back into the *next* call — the agent greets them by
name and stops asking who they are.

### Using your own CRM instead

Set `CRM_WEBHOOK_URL` and every triaged call is POSTed to you as JSON, signed
with `X-Webhook-Secret`:

```json
{
  "from_number": "+919876543210",
  "caller_name": "Suresh", "caller_company": "Zenith Motors",
  "category": "business_lead", "urgency": 5,
  "summary": "Wants 200 units by Friday. Asked for pricing on bulk.",
  "intent": "Place a bulk order",
  "callback_required": true, "callback_number": "+919000000001",
  "callback_window": "before 6pm",
  "key_details": {"quantity": "200 units", "deadline": "Friday"},
  "transcript": [{"role": "assistant", "text": "..."}]
}
```

The built-in CRM keeps working alongside it, so the webhook failing never loses
a call.

## Layout

```
src/callagent/
  pipeline.py     realtime leg — Pipecat pipeline, one per call
  server.py       Exotel websocket, CRM API, dashboard
  prompts.py      the receptionist's instructions, and the triage rubric
  triage.py       transcript -> structured CRM record
  transcript.py   pulling spoken turns out of the LLM context
  models.py       Contact and Call
  notify/         Telegram, Slack, WhatsApp, SMS, email + digest
```

The two Claude legs are tuned differently on purpose: the live call runs at
`effort: low` because a caller notices a two-second pause, while triage runs at
full effort because that's the output you actually act on.

## Tests

```bash
pytest
```

Covers phone normalisation, transcript extraction, triage application, alert
and digest formatting, env parsing, and dashboard rendering — everything that
doesn't need a phone line. Nothing here calls a paid API.

## Cost

**This is not free to run.** Two separate buckets:

**Fixed, every month, before a single call is answered:**

| Item | Rough |
|---|---|
| Exotel plan + 3 Exophone rentals | ₹2,000–5,000 |
| A small VPS with a real domain and TLS | ₹500–1,500 |

Confirm the Exotel figure with their sales team — it varies a lot by plan and
by how many Exophones you rent.

**Per answered call**, for a ~90 second business call:

| Item | Rough |
|---|---|
| Claude — conversation leg + triage | ₹8–12 |
| Deepgram (speech to text) | ₹1 |
| Cartesia (text to speech) | ₹1–2 |
| Exotel inbound minutes | ₹1–2 |
| Your forwarding leg | your plan's outgoing rate |
| **Total** | **≈ ₹12–17** |

A spam call the agent kills in fifteen seconds costs about ₹3.

So at 20 answered calls a day you are looking at roughly **₹8,000–12,000 a
month all in**. That is the honest number. Whether it is worth it depends
entirely on what one missed business call is worth to you — if it is one real
lead a month, it pays for itself several times over.

**What moves the number most:** prompt caching is on, which is why the
conversation leg isn't worse. Dropping `CONVERSATION_MODEL` to
`claude-sonnet-5` roughly halves the Claude cost at some quality loss; keep
Opus 5 for `TRIAGE_MODEL` either way, since triage is what you act on and it
runs once per call rather than once per turn.

## Limitations worth knowing

- **English only.** A Tamil-speaking caller will be transcribed badly. Swapping
  Deepgram and Cartesia for a multilingual stack (Sarvam AI, ElevenLabs) is the
  fix; the pipeline is otherwise unchanged.
- **No call recording.** Only transcripts are stored. Exotel can record
  separately if you need the audio.
- **One agent, three lines.** The Exophone map tells you which number was
  dialled, but the agent's persona is the same on all of them.
- **Triage is a judgement call.** A well-disguised sales pitch can read as a
  lead. The digest exists so you can catch that.
