# HANDOFF — read this first

You are taking over a **fork** of `greghesp/ha-bambulab`, a Home Assistant
integration for Bambu Lab printers. This file assumes you know nothing about
previous sessions. Everything below was verified on **2026-07-27**.

---

## 1. The 60-second summary

- This fork exists for **one reason**: let another program hand printers to Home
  Assistant instead of a human retyping serials, hosts and access codes.
- Two ways to do it, both landing at the same config-flow import step:
  **A. discovery** (no Home Assistant token) and **B. `bambu_lab.add_printer`**
  (REST service, token required). See `docs/unattended-printer-add.md`.
- Everything else in the tree is **upstream's work**. Keep the fork thin.
- The slicer half does not exist yet — see §4.

## 2. The problem this solves, and why the shape is what it is

Home Assistant **does not expose config-entry creation over the REST API**. Config
flows run over the authenticated **WebSocket** API (`config_entries/flow/*`),
driven step by step, which is impractical to drive from a desktop app. That is
the wall.

Two ways around it, and this fork implements both:

- **Services *are* REST-callable.** So a service can start a config flow:
  `POST /api/services/bambu_lab/add_printer` → `async_step_import` → entry.
  Needs a long-lived token.
- **Discovery is initiated by Home Assistant.** So if the slicer advertises
  itself, HA comes to it and the user confirms in the HA UI — **no token
  anywhere**. The confirmation is the authorisation; it replaces the token
  rather than removing the question.

## 3. Things that will waste your time if you rediscover them

| Trap | Reality |
| --- | --- |
| Registering the service in `async_setup_entry` | Every other service here does that, so they only exist **once a printer is configured** — useless for adding the *first* one. `add_printer` is registered in `async_setup`. |
| Expecting `bambu_lab:` in YAML to be optional | With zero printers and no discovery, HA never loads the component, so the service does not exist. The YAML line is the cold-start path. Discovery does not need it. |
| Running the tests without the component requirements | The manifest's `dependencies` are HA components, each needing a Python package a real HA install fetches at runtime: `ha-ffmpeg`, `home-assistant-frontend`, `paho-mqtt`, `zeroconf`. The config flow cannot start until they set up. Three CI runs died on this. |
| Undeclared imports | `aiofiles` (`__init__.py`) and `async_upnp_client` (via `homeassistant.components.ssdp`) are imported but not in the manifest's `requirements`. Upstream issue, inherited. |
| Trusting the offer payload | It arrives from another program on the LAN. `slicer_pairing.py` bounds it: 32 printers, 256 chars per field, partial printers dropped. Do not relax this. |

## 4. What is NOT done

- **Nothing advertises `_bambu-slicer._tcp.local.` yet.** The discovery path is
  wired and unit-tested but has never run against a real broadcast. The slicer
  side is tracked in
  [Ding-Ding-Projects/BambuStudio#16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16).
- **No real printer has ever been added by either path.** No Bambu Lab hardware
  is available here, so the success path is proven with `BambuClient` mocked.
  Everything up to and including the connection attempt is verified live.
- See `docs/verification.md` for exactly what was run and what it proved.

## 5. Where things live

```
custom_components/bambu_lab/
  config_flow.py        async_step_import (B), async_step_zeroconf +
                        async_step_slicer_confirm (A)
  __init__.py           async_setup registers add_printer; ADD_PRINTER_SCHEMA
  slicer_pairing.py     offer fetching + untrusted-payload parsing (A)
  services.yaml         add_printer service manifest
  translations/         en.json (fork strings added), yue.json (Cantonese)
tests/                  25 tests
docs/unattended-printer-add.md   both paths, what the slicer must implement
docs/verification.md             what was actually run
ROADMAP.md                       scope, next steps, what is deliberately not planned
```

## 6. Rules this fork is run by

- **Stay thin.** Anything not about unattended printer addition belongs
  upstream. The intended end state is upstream taking the idea.
- **Never claim a run passed before it reports.** CI went red three times here;
  the recipe is now rebuilt and run in a clean container before pushing.
- **Access codes are credentials.** Never log them, never put them in a URL, and
  say plainly in the UI when they are being copied somewhere.
- Commit messages are bilingual: concise English subject, playful Hong Kong
  Cantonese in the body.
