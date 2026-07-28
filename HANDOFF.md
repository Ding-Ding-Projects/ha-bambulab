# HANDOFF — read this first

You are taking over a **fork** of `greghesp/ha-bambulab`, a Home Assistant
integration for Bambu Lab printers. This file assumes you know nothing about
previous sessions. Everything below was reviewed through **2026-07-28**.

---

## 1. The 60-second summary

- This fork exists for **one reason**: let another program hand printers to Home
  Assistant instead of a human retyping serials, hosts and access codes.
- Two ways to do it, both landing at the same config-flow import step:
  **A. discovery** (no Home Assistant token) and **B. `bambu_lab.add_printer`**
  (REST service, token required). See `docs/unattended-printer-add.md`.
- Everything else in the tree is **upstream's work**. Keep the fork thin.
- The Bambu Studio half is implemented for issue #16. Its focused sharing
  service targets compile, the focused CTest set passes 5/5, and the native
  suite passes 30 cases with 267 assertions. Path B is capped at four
  simultaneous imports, so a full 32-printer handover has at most eight
  30-second waves. Separately, cancelling a light-alert transaction cleans up
  its temporary recovery scene. A production-service cross-host probe verified
  PTR/SRV/TXT/A advertisement, the authenticated bounded fetch, and the
  zero-TTL goodbye. The full Release GUI build also passes, with final
  corrected DLL SHA-256
  `41BB1BFC754E3184C5908E2145A93E3640D3866E59380F32EEFF7A76F418E972`.
  Real Lowlevel headless English captures at 720×760 and 520×480 exposed a
  text-action shrink/clipping defect; it was fixed, rebuilt, and recaptured.
  Static checks pass 21/21 and the browser responsive matrix passes 156/156.
  Native bilingual capture remains pending — see §4.
- The historical Home Assistant unit snapshot collected **89 tests** and
  passed all 89 in both the official Home Assistant 2025.1.4 image and a clean
  Python 3.12 runner on 2026-07-28.
  Snapshot SHA-256
  `10e2a876d0d7123f5c52450b12963b226ff1054f791db0d157fbe3321d0b2809`
  includes rejected-record accounting plus the real flow-manager and nested
  fake-MQTT regressions. The current clean recipe instead pins the matching
  `pytest-homeassistant-custom-component==0.13.205` with Home Assistant 2025.1.4.
  Its clean functional suite passes 93/93. The targeted oversized-integer
  bad-payload regression passes 1/1, and the new serial/MQTT rejection group
  passes 3/3. That result came from an in-memory Windows
  harness using a Selector loop and a no-op plugin socket-disable hook, with no
  repository edits: the plugin's `pytest-socket` AF_INET socketpair
  incompatibility blocks a normal Windows invocation before test execution.
  The canonical unmodified Ubuntu workflow then passed 93/93 in 3.36 seconds at
  [run 30359258358](https://github.com/Ding-Ding-Projects/ha-bambulab/actions/runs/30359258358).
  Do not carry the historical 89/89 count forward as
  current-tree proof or treat unit evidence as a substitute for the pending
  real Home Assistant confirmation flow, current-executor live REST run, or
  physical-printer verification.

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
  itself, HA comes to it and the user confirms in the HA UI — **no Home
  Assistant access token**. A fresh, ephemeral pairing credential protects the
  bounded offer fetch. The confirmation is the authorisation; it replaces the
  Home Assistant token rather than removing the question.

## 3. Things that will waste your time if you rediscover them

| Trap | Reality |
| --- | --- |
| Registering the service in `async_setup_entry` | Every other service here does that, so they only exist **once a printer is configured** — useless for adding the *first* one. `add_printer` is registered in `async_setup`. |
| Expecting `bambu_lab:` in YAML to be optional | With zero printers and no discovery, HA never loads the component, so the service does not exist. The YAML line is the cold-start path. Discovery does not need it. |
| Running the tests without the component requirements | The manifest's `dependencies` are HA components, each needing a Python package a real HA install fetches at runtime: `ha-ffmpeg`, `home-assistant-frontend`, `paho-mqtt`, `zeroconf`. The config flow cannot start until they set up. Three CI runs died on this. |
| Installing the wrong fixture build | Use `pytest-homeassistant-custom-component==0.13.205`, whose package metadata targets Home Assistant 2025.1.4. The historical 0.13.196 run used fixtures generated from 2025.1.0b2 and is retained only as historical evidence. The current reproduction needs one `pip install -r requirements-test.txt`; do not reinstall the fixture plugin with `--no-deps`. The plugin's `pytest-socket` hook is incompatible with its AF_INET socketpair on Windows, so hosted Ubuntu/Linux CI is the canonical normal invocation; the recorded local 93/93 used a no-edit in-memory Selector-loop/no-op-hook harness. |
| Undeclared imports | `aiofiles` (`__init__.py`) and `async_upnp_client` (via `homeassistant.components.ssdp`) are imported but not in the manifest's `requirements`. Upstream issue, inherited. |
| Trusting the offer endpoint or payload | Both arrive from another program on the LAN. `slicer_pairing.py` requires a numeric private/shared/ULA address and unprivileged port, disables redirects and decompression, streams at most 64 KiB before parsing, caps at 32 printers and rejects non-string, oversized, partial, or unsafe-target entries. Do not relax this. |
| Letting a serial become a path or MQTT pattern | Both discovery and REST imports accept only 1–64 letters, numbers, underscores, or hyphens. A slash, dot, `+`, `#`, control character, or traversal fragment is rejected before logging, connecting, or persistence. |
| Treating MQTT rejection as a timeout | A nonzero CONNACK is queued immediately and never subscribes. Preserve that distinction so a bad access code does not waste the full ten-second connection budget. |
| Using the pairing token in a flow unique ID | The token is a credential. Discovery identity is derived only from normalized host and port; never copy the token, a prefix, or a digest of it into flow identity, storage, or diagnostics. |
| Treating dropped offer records as invisible | Invalid, duplicate, and over-limit records are counted as rejected. Preserve valid siblings and carry the rejected count into the user-facing aggregate without logging record contents. |

## 4. What is verified, and what remains unverified

- **The focused companion service is compiled and tested.** Bambu Studio issue
  [#16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16) has compiled
  `home_assistant_tests` and `home_assistant_sharing_probe` targets. The focused
  CTest set passes 5/5, and the native suite passes all 30 cases with 267
  assertions. The suite covers the four-wide Path B limit—at most eight
  30-second waves for 32 printers—and cleanup of the temporary recovery scene
  when a light-alert transaction is cancelled.
- **The companion service works across hosts at its protocol boundary.** A
  production-service probe from a second same-LAN host observed the PTR, SRV,
  TXT and A records, completed the authenticated bounded offer fetch, and
  observed the zero-TTL goodbye.
- **The release workflow is test-gated and order-safe.** A default-branch push
  or manual dispatch runs the pinned suite, builds one root-content
  `bambu_lab.zip`, publishes one immutable comparable `v3.0.N` release above
  the inherited `v2.x` HACS history, and
  reconciles **Latest** to the highest workflow number so an older overlapping
  run cannot win by finishing last. Pull requests do not publish. The verified
  hosted run published
  [`v3.0.7`](https://github.com/Ding-Ding-Projects/ha-bambulab/releases/tag/v3.0.7);
  its 4,174,680-byte root-content zip, SHA-256
  `8110BE3DA2330F3BF192F308BC1F763261859771AD8F96748418E2338F4B77F9`,
  contains 133 entries and a `3.0.7` manifest.
- **One repository-metadata blocker remains external to the code.** Hassfest
  passes, but HACS validation fails because both fork and upstream have no
  declared license. The license check is not ignorable, and choosing terms
  requires owner authority; the evidence and next action are in
  [fork issue #1](https://github.com/Ding-Ding-Projects/ha-bambulab/issues/1).
- **The full Release GUI build and English native capture are verified.** The
  final corrected DLL SHA-256 is
  `41BB1BFC754E3184C5908E2145A93E3640D3866E59380F32EEFF7A76F418E972`.
  Real Lowlevel headless captures at 720×760 and 520×480 were reviewed. The
  first pass found a text-action shrink/clipping defect; the corrected build was
  recaptured after the fix. Static checks pass 21/21 and the browser responsive
  matrix passes 156/156.
- **Native bilingual capture remains pending.** The English native captures and
  browser language/width matrix are strong evidence, but the longest bilingual
  strings still need a real native capture before that exact surface is claimed.
- **No real Home Assistant 2025.1.4 discovery/confirmation run has completed.**
  The cross-host probe proves the companion advertisement and offer boundary,
  but reception by Home Assistant, the real confirmation card, and the
  integration's resulting child flows remain pending.
- **No real printer has ever been added by either path.** No Bambu Lab hardware
  is available here, so the success path is proven with `BambuClient` mocked.
  The historical live REST exercise reached the old connection attempt, but
  the current executor-backed probe and global import limiter still need a new
  live run; do not carry the earlier result forward as proof of this revision.
- **Hosted and remote evidence is a separate record.** Exact pushed revisions,
  CI verdicts, and release evidence belong in
  [Bambu Studio issue #16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16)
  and must not be inferred from the local verification below.
- **The companion Wiki is enabled but has never been initialized.** GitHub
  reports `hasWikiEnabled=true`, while cloning
  `https://github.com/Ding-Ding-Projects/ha-bambulab.wiki.git` returns
  `Repository not found`. GitHub requires the first Wiki page to be created in
  the signed-in web UI before the Wiki Git repository exists, and this session's
  `gh`/REST interfaces expose no Wiki-page creation endpoint. Wiki sync remains
  blocked on that one-time external initialization; do not claim it completed.
- See `docs/verification.md` for exactly what was run and what it proved.

## 5. Where things live

```
custom_components/bambu_lab/
  config_flow.py        async_step_import (B), async_step_zeroconf +
                        async_step_slicer_confirm (A)
  __init__.py           async_setup registers add_printer; ADD_PRINTER_SCHEMA
  slicer_pairing.py     offer fetching, endpoint-only discovery identity +
                        untrusted-payload parsing (A)
  services.yaml         add_printer service manifest
  translations/         en.json (fork strings added), yue.json (Cantonese)
tests/                  regression coverage for service + discovery paths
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
- **Pairing tokens are credentials too.** They are fresh per sharing window and
  may exist only in the transient zeroconf offer, request header, and in-memory
  flow state. They do not belong in unique IDs, persistent entry data, or this
  integration's logs. Home Assistant Core's zeroconf logger renders raw TXT
  properties at explicit debug level before the flow runs; do not enable or
  share that upstream diagnostic during a sharing window.
- Commit messages are bilingual: concise English subject, playful Hong Kong
  Cantonese in the body.
