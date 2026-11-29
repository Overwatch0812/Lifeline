# LifeLine

**Emergency messaging when the mobile network is down.** Phones running the LifeLine app form a
Bluetooth / Wi-Fi Direct mesh and relay field reports, hop by hop, to a command-post laptop. There a
fine-tuned AI model reads every report offline, the coordinator triages them on a live map, sends
signed warnings back into the mesh and, when the laptop has internet, texts each report to the rescue
team through Vonage.

No mobile network, no internet and no cloud are needed for the core loop.

```
 [phone] ~~ [phone] ~~ [phone] ~~ [gateway phone] ──USB or Wi-Fi (HTTPS)──> [command-post laptop]
   Bluetooth / Wi-Fi Direct mesh (Google Nearby)                             FastAPI backend
   reports (M), "I heard it" (A), heartbeats (H)  ───────────────────────>   SQLite live state
   signed warnings (W)                            <───────────────────────   AI model (Gemma 4 E2B + LoRA)
                                                                             dashboard  http://127.0.0.1:8000
                                                                             Vonage SMS ──> rescue team phone
```

---

## Contents

1. [What it does](#1-what-it-does)
2. [Repository layout](#2-repository-layout)
3. [Setup and installation](#3-setup-and-installation)
4. [Running a demo](#4-running-a-demo)
5. [Architecture](#5-architecture)
6. [Mesh protocol](#6-mesh-protocol)
7. [Backend API](#7-backend-api)
8. [The AI model](#8-the-ai-model)
9. [Security](#9-security)
10. [Data storage](#10-data-storage)
11. [Configuration reference](#11-configuration-reference)
12. [Frameworks, libraries, APIs and tools](#12-frameworks-libraries-apis-and-tools)
13. [Testing](#13-testing)
14. [Limitations and roadmap](#14-limitations-and-roadmap)

---

## 1. What it does

| Feature | How |
|---|---|
| **Offline phone mesh** | Every phone advertises and discovers at the same time (Google Nearby Connections, `P2P_CLUSTER`). Connections are accepted automatically. Messages are flooded to all neighbours with a hop counter (start 5) and a seen-set that drops duplicates. Phones that join later get recent messages on connect (catch-up). |
| **Field reports in any language** | A person types a message; the app adds the phone's GPS position and a signature. |
| **Gateway phone** | One phone in the mesh forwards everything to the laptop over USB (`adb reverse`) or Wi-Fi (the laptop's hotspot), always over HTTPS pinned to the laptop's own certificate, with a token. |
| **AI triage, offline** | Our fine-tuned model (Gemma 4 E2B + LifeLine LoRA, trained with distil labs) turns each message into urgency, category, people, injuries, needs and hazard, on the laptop's CPU. A keyword fallback, clearly labelled "not AI", takes over if the model is down. |
| **Command-post dashboard** | KPIs, live street map (Leaflet + OpenStreetMap, cached for offline use) with reports, phones and warning areas at their real GPS positions, triage list (original text next to the AI reading), status workflow, Trace view per report. |
| **Signed warnings** | The coordinator sends a warning (hazard, action, severity, area). The laptop signs it with Ed25519; phones drop any warning whose signature fails. People tap **"I heard it"**; the dashboard counts confirmations. |
| **Situation briefing** | Gemma writes a short, streamed summary of open reports, phones and warnings; every point names its report id. |
| **Rescue-team SMS (Vonage)** | Each new report is texted to the rescue team: urgency, AI reading, original message, Google Maps link. |
| **Phone health** | Heartbeats carry battery, neighbour count and GPS position; the dashboard shows every phone and how fresh its data is. |

---

## 2. Repository layout

```
LifeLine/
├── app/                         Android app (Kotlin, Jetpack Compose)
│   └── src/main/java/org/lifeline/app/
│       ├── MainActivity.kt      UI: send reports, messages, "I heard it", gateway settings
│       ├── MeshService.kt       foreground service: keeps the mesh alive with the screen off
│       ├── MeshManager.kt       Nearby Connections mesh: flooding, seen-set, catch-up
│       ├── GatewayClient.kt     gateway: HTTPS (pinned) to the laptop, ingest + outbox polling
│       ├── Protocol.kt          the M/W/A/H line format (same as backend/protocol.py)
│       ├── PhoneAuth.kt         the phone's own Ed25519 key; signs M/A/H
│       ├── WarningAuth.kt       checks the laptop's signature on W
│       ├── LocationTracker.kt   GPS position for reports and heartbeats
│       └── MeshLog.kt, Prefs.kt
├── backend/                     command-post backend (Python, FastAPI)
│   ├── server.py                API, gateway endpoints, middleware, startup
│   ├── protocol.py              mesh line parser / builder
│   ├── phone_auth.py            checks phone signatures (trust on first use)
│   ├── signing.py               Ed25519 signing of warnings
│   ├── tls.py                   self-signed HTTPS certificate for the gateway
│   ├── ai.py                    client for the model service + keyword fallback
│   ├── briefing.py              Gemma situation briefing (streamed)
│   ├── sms.py                   Vonage SMS to the rescue team
│   ├── db.py                    SQLite live state
│   ├── history.py               append-only event log (Trace)
│   ├── env.py                   reads backend/.env
│   ├── static/                  dashboard (HTML/CSS/JS, Leaflet, service worker)
│   ├── tests/                   pytest suite
│   ├── .env.example             settings template (the real .env is never committed)
│   └── requirements.txt         pinned Python packages
├── model_service/               the AI model service
│   ├── serve.py                 HTTP API the backend calls (/analyze)
│   ├── lifeline_model.py        prompt, JSON parsing, safety rule
│   ├── eval.py, eval_results.md evaluation against the base model
│   └── make_model_mac.sh        converts the distil labs export to lifeline-lora.gguf
├── models/lifeline-lora.gguf    the fine-tuned LoRA adapter
└── start.ps1                    one command to start everything (Windows)
```

---

## 3. Setup and installation

### Requirements

| What | Version / notes |
|---|---|
| Command-post laptop | Windows 10/11 (for `start.ps1`; macOS/Linux: see [manual start](#manual-start-macos--linux)). 8 GB RAM works; the AI model uses about 3 GB. |
| Python | 3.10 or newer |
| Android phones | Android 10 (API 29) or newer, with Google Play services, **2 or more** for a mesh |
| Android Studio | to build the app (AGP 9.5, Kotlin 2.2, compile/target SDK 37) |
| Android platform-tools | `adb`, for the USB gateway link |
| llama.cpp | `llama-server`, for the AI model (optional: without it the keyword fallback runs) |
| Gemma 4 E2B base model | GGUF, via Ollama (`ollama pull gemma4:e2b`) or Hugging Face (`ggml-org/gemma-4-E2B-it-GGUF`) |

### Step 1: the laptop (backend)

```powershell
git clone https://github.com/Overwatch0812/Lifeline.git
cd Lifeline
.\start.ps1
```

On the first run `start.ps1`:
1. creates `backend\.venv` and installs the pinned packages from `backend\requirements.txt`;
2. creates `backend\.env` from `.env.example` with a **random gateway token** (printed once);
3. on the backend's first start, creates the **warning signing key** (in `.env`), its public half
   (`backend\keys\warning_public.key`) and the gateway's **HTTPS certificate** (`backend\keys\`).

Every run it then links USB phones (`adb reverse tcp:8443 tcp:8443`, re-applied every 5 s), prints the
laptop's Wi-Fi address for the gateway, starts the AI model if it is installed, starts the backend
and opens the dashboard at **http://127.0.0.1:8000**.

Options: `.\start.ps1 -NoAI` (no model, less memory), `-NoBrowser`, `-Test` (run the tests).
`npm run dev` / `npm test` do the same.

### Step 2: the AI model (optional, recommended)

```powershell
winget install ggml.llamacpp       # llama-server
ollama pull gemma4:e2b             # base model (or set LIFELINE_BASE_MODEL to a .gguf path)
```

`models\lifeline-lora.gguf` (our adapter) must be present. `start.ps1` finds everything by itself,
starts `llama-server` (port 8081) and `model_service\serve.py` (port 11500), and warms the model up.

### Step 3: the Android app

> Build the app **after** the backend's first start: the build reads `backend/keys/warning_public.key`
> and `backend/keys/gateway_tls_cert.pem` and bakes the public key and the certificate fingerprint into
> the app. A build without them rejects every warning and cannot reach the laptop (Gradle warns).

1. Open the project in Android Studio and run the `app` configuration on each phone
   (or `.\gradlew assembleDebug` and install `app/build/outputs/apk/debug/app-debug.apk`).
2. On each phone allow the permissions (Bluetooth, nearby devices, location, notifications) and turn
   **Bluetooth and location on**. Accept the battery-optimisation exemption so the mesh keeps running
   with the screen off.
3. Tap **Connect to mesh**. Phones in range show up under "connected phones".

### Step 4: the gateway phone

On **one** phone open **Gateway mode** and enter:

| Field | USB cable | Wi-Fi |
|---|---|---|
| Gateway token | `LIFELINE_GATEWAY_TOKEN` from `backend/.env` | same |
| Laptop address | `127.0.0.1:8443` (via `adb reverse`) | the address `start.ps1` prints, e.g. `10.6.67.3` or `192.168.137.1` (Windows Mobile Hotspot) |

For Wi-Fi, allow port 8443 once in an **admin** PowerShell:
```powershell
New-NetFirewallRule -DisplayName 'LifeLine gateway HTTPS (port 8443)' -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow -Profile Any
```
The dashboard's **Gateway** dot turns green when the gateway polls.

### Step 5: rescue SMS (optional, needs internet on the laptop)

In `backend/.env` set `VONAGE_API_KEY`, `VONAGE_API_SECRET` (from the Vonage API dashboard, *API
Settings*) and `RESCUE_SMS_TO` (international format, comma separated). On a Vonage trial account the
rescue number must also be added under *Test numbers*. Restart, then check:
```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/sms/test
```

### Manual start (macOS / Linux)

```bash
python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements.txt
cp backend/.env.example backend/.env       # then set LIFELINE_GATEWAY_TOKEN to a long random value
# AI (optional), each in its own terminal:
llama-server -hf ggml-org/gemma-4-E2B-it-GGUF:Q8_0 --lora models/lifeline-lora.gguf --host 127.0.0.1 --port 8081 --jinja -c 4096
backend/.venv/bin/python model_service/serve.py
# backend:
DISTILL_URL=http://127.0.0.1:11500/analyze backend/.venv/bin/python backend/server.py
adb reverse tcp:8443 tcp:8443              # USB gateway; repeat after replugging
```

---

## 4. Running a demo

1. `.\start.ps1` about two minutes early (the model loads in about a minute).
2. Two or more phones: **Connect to mesh**; one is the gateway (green dot on the dashboard).
3. On a phone, send *"Fire in building 4, two people trapped"*. It appears on the dashboard with its
   AI reading, on the map at its GPS position; **Trace report** shows each event.
4. Send a warning from the **Warnings** view; phones show it, tap **I heard it**; the count rises.
5. **Briefing** → *Write briefing*: Gemma summarises the situation.
6. Multi-hop: in the app's debug field, tell a phone never to connect to the gateway directly, so its
   report must travel through a relay ("1 relay" on the dashboard).

---

## 5. Architecture

### Components

| Component | Runs on | Port | Role |
|---|---|---|---|
| LifeLine app | every phone | - | mesh node; one phone is also the gateway |
| Gateway endpoints | laptop | **8443** HTTPS, on the network | the only part other devices may reach; token + pinned certificate |
| Dashboard + `/api` | laptop | **8000** HTTP, `127.0.0.1` only | coordinator's UI; refused for any non-local client |
| Model service | laptop | 11500, localhost | `/analyze`: message → structured report |
| llama-server | laptop | 8081, localhost | Gemma 4 E2B + LoRA (OpenAI-compatible API) |
| Vonage SMS API | internet | 443 | rescue-team SMS (only outbound call that needs internet) |

### A report's journey

1. **Phone:** message + GPS + time → `M|B313-165|5|<time>|<lat,lon>|<text>|<pubkey>|<sig>`.
2. **Mesh:** each phone that has not seen `M|B313-165` shows it, forwards it with `hops-1`.
3. **Gateway phone:** `POST /gateway/ingest` over HTTPS with `X-Gateway-Token`; queued on the phone
   until the laptop answers.
4. **Backend:** parse → verify the phone's signature and key → insert into SQLite (a duplicate is
   logged and ignored) → event log → AI rating on a worker thread (the gateway never waits).
5. **AI:** model service → urgency 0–3, category, summary; stored next to the original text.
6. **SMS:** queued to the rescue team via Vonage.
7. **Dashboard:** polls `/api/state` every 2 s; the report appears on the map and in triage.

### A warning's journey

Dashboard → `POST /api/warnings` → the laptop builds and **signs** the `W` line → stored in the outbox
(60 s) → gateway picks it up with `GET /gateway/outbox` (every 3 s) → injected into the mesh → every
phone checks the signature, shows it, offers **I heard it** → `A` line back to the laptop.

---

## 6. Mesh protocol

Plain text lines, `|`-separated, identical in `app/.../Protocol.kt` and `backend/protocol.py`.

| Type | Format | Direction |
|---|---|---|
| `M` report | `M\|id\|hops\|time\|lat,lon\|text\|pubkey\|sig` | phone → laptop |
| `H` heartbeat | `H\|id\|hops\|deviceId\|time\|battery\|peers\|lat,lon,accuracy\|pubkey\|sig` | phone → laptop |
| `A` "I heard it" | `A\|id\|hops\|warningId\|deviceId\|time\|pubkey\|sig` | phone → laptop |
| `W` warning | `W\|id\|hops\|issued\|expires\|speakAt\|lat,lon,radius\|hazard\|action\|severity\|signature` | laptop → phones |

- **Ids:** `<phoneId>-<counter>` from phones (e.g. `B313-165`), `CP-<n>` from the command post.
- **hops:** starts at 5, minus 1 per relay; 0 = handled but not forwarded. Relays shown on the
  dashboard = `5 - hops_left`.
- **Times:** epoch seconds. An empty `lat,lon` means no GPS fix yet.
- **Signatures** cover the whole line **except hops** (relays change it), so they survive relaying and
  break on any other change. Ed25519, base64url without padding.
- The backend never accepts `W` from the mesh.

---

## 7. Backend API

Interactive docs (OpenAPI/Swagger): **http://127.0.0.1:8000/docs** while the backend runs.

### Gateway (phones; port 8443 HTTPS; header `X-Gateway-Token` required)

| Method | Path | Body / answer |
|---|---|---|
| `POST` | `/gateway/ingest` | `{"message": "M\|..."}` or the raw line. → `{"ok": true, "new": true}`. `400` bad line, `401` bad token, `403` bad/unknown phone signature, `413` too large, `429` rate limited. |
| `GET` | `/gateway/outbox` | → `{"warnings": ["W\|CP-1\|5\|..."]}` (signed warnings of the last 60 s; phones drop repeats). Also marks the gateway online. |

### Dashboard (this laptop only; port 8000)

| Method | Path | What |
|---|---|---|
| `GET` | `/api/state` | Everything the dashboard shows: incidents, warnings (with confirmation counts), phones, gateway/AI/SMS status. |
| `PATCH` | `/api/incidents/{id}` | `{"status": "new\|acknowledged\|dispatched\|resolved"}` |
| `POST` | `/api/warnings` | `{"hazard", "action", "severity": "low\|medium\|high\|critical", "lat", "lon", "radius_m"}` → signed warning queued for the mesh. |
| `GET` | `/api/briefing` | Situation briefing (Gemma, or the template). |
| `GET` | `/api/briefing/stream` | Same, streamed as plain text; header `X-Briefing-Source`. |
| `GET` | `/api/trace/{id}` | Every recorded event about one report or warning (received, relays, delivery time, duplicates, status changes, SMS). |
| `POST` | `/api/phones/{phone}/forget-key` | Accept a reinstalled phone's new key. |
| `POST` | `/api/clear-data` | `{"confirm": "CLEAR"}`: empty reports/warnings/acks; the event log is archived, not deleted. |
| `POST` | `/api/sms/test` | Test SMS to the rescue number(s); `503` if not configured. |
| `GET` | `/api/public-key` | The warning public key and its fingerprint (the app shows the same). |
| `GET` | `/api/recordings` | Announcement audio files in `backend/recordings/`. |

### Model service (localhost:11500)

| Method | Path | What |
|---|---|---|
| `POST` | `/analyze` | `{"id", "text", "lat", "lon"}` → `{"urgency": 0-3, "category", "summary", "report": {...}, "model_ms"}` |
| `GET` | `/health` | `{"ok": true, "llama": "..."}` |

### External: Vonage SMS API

`POST https://rest.nexmo.com/sms/json` (form: `api_key`, `api_secret`, `from`, `to`, `text`,
`type=text|unicode`). Called only by `backend/sms.py`, on background threads, max
`RESCUE_SMS_PER_MIN` per minute, retried after 5 s and 30 s on network errors, never retried on a
Vonage refusal. Example SMS:

```
LifeLine CRITICAL report B313-165
AI reading: fire, 2 people, trapped, at building 4
Message: "Fire in building 4, two people trapped"
Map: https://www.google.com/maps/search/?api=1&query=52.52000,13.40500
```

---

## 8. The AI model

| | |
|---|---|
| Base model | Google **Gemma 4 E2B** (instruction tuned), GGUF, Q8_0 |
| Fine-tuning | **distil labs** (LoRA), exported and converted with llama.cpp's `convert_lora_to_gguf.py` (`make_model_mac.sh`) |
| Runtime | **llama.cpp `llama-server`**, CPU only, OpenAI-compatible API, temperature 0 |
| Input | one field message, any language (English, Hindi/Hinglish, German tested) |
| Output | JSON: urgency (CRITICAL/HIGH/MEDIUM/LOW), people, injured, trapped, needs, hazard, place, note |
| Safety rule | clear life-threat words can only **raise** urgency to CRITICAL, never lower it |
| Fallback | keyword rating, labelled "keyword guess" everywhere (dashboard, SMS) |
| Briefing | the same llama-server with the LoRA switched off (scale 0): plain Gemma writes the summary |

### Evaluation (`model_service/eval_results.md`)

30 hand-written test messages the model never saw, same system prompt for every model.

| Model | Valid JSON | Urgency accuracy | CRITICAL recall | Under-triage | Counts accuracy | Hazard accuracy | Invented numbers | Median latency |
|---|---|---|---|---|---|---|---|---|
| Gemma 4 E2B base | 100% | 73% | 10/14 | 23% | 73% | 83% | 20% | 8.4 s |
| **LifeLine fine-tune** | 100% | **80%** | **11/14** | **13%** | **87%** | **97%** | **7%** | **4.7 s** |

The human always decides: the dashboard shows the original message next to the AI reading.

---

## 9. Security

| Threat | Protection |
|---|---|
| Fake or altered **warning** | Ed25519 signature by the laptop; the private key lives only in `backend/.env`; the public key is built into the app; phones drop bad signatures before the seen-set (a fake `CP-5` cannot block the real one). |
| Someone pretending to be a **phone** | Each phone has its own Ed25519 key pair (private part never leaves the phone) and signs M/A/H. The backend pins the first key per phone id (trust on first use); a different key is rejected and logged. |
| Rogue server posing as the **laptop** | The gateway talks HTTPS only, pinned to the SHA-256 of the laptop's own certificate (built into the app). |
| Unauthorised device on the **Wi-Fi** | Only `/gateway/*` answers other devices, and only with the token (constant-time compare). The dashboard, its API and `/docs` answer `127.0.0.1` only. Host-header and Origin checks. |
| **Flooding** the laptop | Body size limits (16 KB per mesh line), token-bucket rate limit per client, bounded AI queue (keyword guess when full), bounded event log, SMS per-minute cap. |
| Malicious text in a report (**XSS**) | Field text is only inserted with `textContent`; strict Content-Security-Policy (`script-src 'self'`, no inline code), `X-Frame-Options: DENY`, `nosniff`. |
| **Secrets in git** | `backend/.env` and `backend/keys/` are git-ignored; tests use throwaway keys derived at run time; exact pinned dependency versions (scanned with Aikido). |
| SSRF via settings | The Vonage URL is a constant; the secret only ever goes to Vonage. |

---

## 10. Data storage

| Where | What |
|---|---|
| `backend/data/lifeline.db` (SQLite, WAL) | Live state: `incidents` (original text never changed, AI fields, status), `phones` (battery, peers, last position), `warnings` (signed line, outbox), `acks`, `phone_keys`, `meta`. |
| `backend/data/events.jsonl` | Append-only event history (report received with delivery time and relays, heartbeats, acks, duplicates, status changes, warnings, SMS results, rejected messages). Powers Trace. Archived, never deleted, on "Clear test data". |
| `backend/keys/` | Gateway TLS key + certificate, warning public key. **Secret: the TLS key.** |
| `backend/.env` | Settings and secrets (gateway token, signing key, Vonage credentials). |

---

## 11. Configuration reference

All in `backend/.env` (template: `backend/.env.example`). Shell variables override the file.

| Variable | Default | Meaning |
|---|---|---|
| `LIFELINE_GATEWAY_TOKEN` | random (start.ps1) | token the gateway phone must send. **Secret.** |
| `LIFELINE_SIGNING_KEY` | created on first start | Ed25519 private key for warnings (base64). **Secret; back it up.** A new key means rebuilding the app. |
| `LIFELINE_DATA_DIR` | `backend/data` | database and event log |
| `LIFELINE_HOST` / `LIFELINE_GATEWAY_PORT` | `0.0.0.0` / `8443` | where the HTTPS gateway listens |
| `DISTILL_URL` | set by start.ps1 | model service; empty = keyword fallback |
| `LIFELINE_BASE_MODEL`, `LLAMA_SERVER` | auto-detected | Gemma .gguf path, llama-server.exe path |
| `VONAGE_API_KEY`, `VONAGE_API_SECRET` | empty = SMS off | Vonage credentials. **Secret.** |
| `VONAGE_FROM` | `LifeLine` | SMS sender (some countries need a number) |
| `RESCUE_SMS_TO` | empty | rescue number(s), international format, comma separated |
| `RESCUE_SMS_MIN_URGENCY` | `0` | only send reports at least this urgent (0–3) |
| `RESCUE_SMS_PER_MIN` | `10` | SMS cost guard |

---

## 12. Frameworks, libraries, APIs and tools

### Android app
| Name | Version | Used for |
|---|---|---|
| Kotlin | 2.2.10 | language |
| Jetpack Compose (BOM) + Material 3 | 2026.02.01 | UI |
| Android Gradle Plugin | 9.5.3 | build; compile/target SDK 37, min SDK 29 |
| Google Play services **Nearby Connections** | 19.3.0 | the phone-to-phone mesh (Bluetooth, BLE, Wi-Fi Direct) |
| Bouncy Castle (`bcprov-jdk18on`) | 1.87 | Ed25519 on Android 10–12 |
| Android location services, foreground service | platform | GPS, keeping the mesh alive |
| `HttpsURLConnection` + custom `X509TrustManager` | platform | pinned HTTPS gateway |

### Backend
| Name | Version | Used for |
|---|---|---|
| Python | 3.10+ | language |
| FastAPI | 0.165.0 | REST API, OpenAPI docs |
| Starlette | 1.10.0 | ASGI, static files, middleware |
| Uvicorn | 0.55.0 | ASGI server (HTTP 8000 + HTTPS 8443) |
| Pydantic | 2.14.4 | request validation |
| cryptography | 50.0.2 | Ed25519 signatures, TLS certificate |
| SQLite (stdlib `sqlite3`) | - | live state |
| pytest, httpx | dev only | tests |

### Dashboard
| Name | Version | Used for |
|---|---|---|
| Plain HTML/CSS/JavaScript | - | no framework, no build step |
| Leaflet | 1.9.4 (vendored) | street map |
| OpenStreetMap tiles | - | map tiles, cached by a service worker for offline use |
| Instrument Sans, DM Mono | local files | typography |

### AI
| Name | Used for |
|---|---|
| Google Gemma 4 E2B | base language model |
| distil labs | fine-tuning (LoRA) on emergency messages |
| llama.cpp (`llama-server`, `convert_lora_to_gguf.py`) | offline CPU inference, adapter conversion |
| Ollama | optional source of the base model file |

### External APIs and tools
| Name | Used for |
|---|---|
| **Vonage SMS API** | rescue-team SMS |
| Google Maps URLs | map link in the SMS |
| adb (Android platform-tools) | USB gateway link (`adb reverse`) |
| Aikido | dependency and code security scanning |
| PowerShell (`start.ps1`) | one-command start on Windows |

---

## 13. Testing

```powershell
.\start.ps1 -Test          # or: backend\.venv\Scripts\python -m pytest backend\tests -q
```

The backend suite (108 tests) covers the protocol, gateway token and signatures, phone
trust-on-first-use, warning signing, the AI adapter and fallback, the briefing, map data, Wi-Fi access
rules, security headers, settings and the Vonage SMS flow. It runs against a throwaway data folder and
keys, never the real model, and a fake Vonage server: **tests never send a real SMS.**

Android unit tests (`app/src/test`): protocol and location parsing, gateway address, phone signatures,
warning signature checks (shared test vector with the backend). Run with `.\gradlew test`.

AI evaluation: `python model_service/eval.py` → `model_service/eval_results.md`.

---

## 14. Limitations and roadmap

- **Range:** each link is Bluetooth/Wi-Fi Direct range (tens of metres); coverage grows with every
  phone, up to 5 hops per message.
- **Android only;** an iPhone cannot join the Nearby mesh.
- **SMS needs internet** on the laptop (e.g. tethering); without it, failures are logged in Trace and
  the report is on the dashboard as always.
- **Start script is Windows only;** macOS/Linux use the manual steps.
- **Next:** move the event history to ClickHouse for fast statistics (delivery times, relay hops),
  an SMS reply channel for the rescue team, and a `start.sh` for macOS/Linux.
