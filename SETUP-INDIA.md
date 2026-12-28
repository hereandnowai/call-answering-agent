# Wiring this to your actual mobile numbers

You cannot point an Indian mobile number at a cloud service directly. What you
*can* do — and what every Indian business running a call bot does — is
**conditional call forwarding**: your phone rings first, and only the calls you
don't pick up roll over to a virtual number that this agent answers.

```
Caller dials your Indian mobile number
        │
        ├── you answer within 20s ───────────► normal call, agent never involved
        │
        └── busy / no answer / unreachable
                    │
                    ▼
            Exophone (Exotel virtual number)
                    │
                    ▼
            Exotel App Bazaar flow ──► Voicebot applet
                    │
                    ▼   websocket, 8kHz PCM
            this server  ──►  Claude  ──►  CRM + your phone
```

Your own number never changes, you keep answering calls normally, and nothing
is intercepted while you're free. This is the important property: **the agent
is a safety net, not a gatekeeper.**

---

## Step 1 — Get Exophones from Exotel

[Exotel](https://exotel.com) is the practical choice in India. Twilio does not
sell Indian local numbers for this without a heavy regulatory bundle; Exotel,
Ozonetel, Knowlarity and Servetel all do. Exotel additionally ships the
bidirectional voice-streaming applet this project is built against.

1. Sign up and complete KYC (business PAN + address proof). Budget a few days.
2. Buy **one Exophone per mobile number** you want covered. Three numbers →
   three Exophones. One Exophone can technically front all three, but then you
   lose track of *which* line the caller originally dialled.
3. Note your **SID**, **API Key** and **API Token** from the Exotel dashboard.

> Ask Exotel support to enable **AgentStream / Voicebot applet** on your
> account. It is not on by default on every plan.

## Step 2 — Build the App Bazaar flow

In the Exotel dashboard, **App Bazaar → Create App**, and add a single
**Voicebot** applet pointed at:

```
wss://YOUR-DOMAIN/exotel/stream?token=YOUR_STREAM_AUTH_TOKEN
```

Set the applet's `custom_parameters` to record which line this flow fronts:

```json
{ "owner": "+919700000001" }
```

Then assign the app to that Exophone. Repeat per number.

The `token` must match `STREAM_AUTH_TOKEN` in your `.env`; without it anyone
who guesses the URL can open a call session against your Claude key.

## Step 3 — Turn on conditional forwarding

Dial these from **each** handset. They are GSM standard codes and work on
Airtel, Vi and BSNL. Replace `EXOPHONE` with the Exotel number for that line,
written with the leading `0` or in full `+91` form.

**Forward busy, unanswered and unreachable calls in one go:**

```
**004*EXOPHONE#
```

Or set each condition separately, which lets you control the ring delay:

| Condition | Code |
|---|---|
| No answer after 20s | `**61*EXOPHONE*11*20#` |
| Busy | `**67*EXOPHONE#` |
| Unreachable / phone off | `**62*EXOPHONE#` |
| Check what's active | `*#61#`, `*#67#`, `*#62#` |
| Turn everything off | `##004#` |

The ring delay accepts 5–30 seconds in steps of 5. **20 seconds is the sweet
spot** — long enough that you can reach your phone in a meeting, short enough
that the caller doesn't give up.

**Do not set `*21*` (unconditional forwarding).** That sends *every* call to
the agent, including the ones you'd have happily answered.

### Jio

Jio blocks USSD forwarding codes in several circles. Set it in **MyJio →
Settings → Call Forwarding**, or call 199. Ask specifically for *conditional*
forwarding, not unconditional.

### What it costs you

The forwarded leg is billed to *you* as an outgoing call from your number to
the Exophone, at your normal plan rate. On most business plans this is free or
negligible, but check before you route all three lines.

## Step 4 — Point the agent at a public HTTPS host

Exotel needs to reach `wss://` from the public internet. For a first test:

```bash
ngrok http 8080          # then use the https host it prints, as wss://
```

For production put it behind Caddy or nginx with a real certificate. The
websocket must survive the length of a call, so set proxy read timeouts to at
least `MAX_CALL_SECONDS`.

---

## Verifying it works

1. `curl https://YOUR-DOMAIN/health` → `{"status":"ok"}`
2. From a different phone, call one of your numbers and **let it ring out**.
3. You should hear the greeting after the forwarding kicks in.
4. Hang up. Within a few seconds the call appears at `https://YOUR-DOMAIN/`
   and your Telegram/WhatsApp fires if it was scored urgent enough.

If the call connects but you hear silence, it is almost always one of:

- the Voicebot applet is not enabled on your Exotel account
- `STREAM_AUTH_TOKEN` doesn't match, and the server closed the socket
- your reverse proxy is not passing websocket upgrade headers
- `CARTESIA_API_KEY` or `DEEPGRAM_API_KEY` is wrong — check the server log

## The legal bit

You are recording and transcribing calls from third parties. Two things worth
doing:

- The greeting already says the caller has reached an assistant. Keep that.
  Don't reconfigure it to pretend to be human.
- Under the DPDP Act 2023 the transcripts are personal data. Keep the database
  on infrastructure you control, and delete old calls you don't need. There is
  no retention limit built into this project by default — that's a decision you
  should make deliberately.
