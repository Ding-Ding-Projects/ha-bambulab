# Roadmap

Scope of this fork: **let another program hand printers to Home Assistant.**
Everything else here is upstream's work and upstream's roadmap.

## Done

- **`bambu_lab.add_printer` service** — REST-callable, so a slicer or script can
  add a printer with a long-lived token. Registered at component level so it
  exists before the first printer does.
- **Token-free discovery** — the integration listens for
  `_bambu-slicer._tcp.local.`, raises a discovery card, and imports on the
  user's confirmation. No Home Assistant credential anywhere.
- **Credential-free flow identity** — discovery deduplication uses only the
  normalized advertised host and port. The sharing-window pairing token, even
  partially, never enters the flow unique ID or persistent entry data.
- **Shared import step** — both paths end at the same `async_step_import`, so a
  printer added either way is identical to a hand-added one.
- **Path- and topic-safe serials** — discovery and service imports reject
  traversal, separators, dots, MQTT wildcards, control characters, and serials
  longer than 64 characters before logging or connecting.
- **Immediate MQTT rejection** — a nonzero CONNACK returns its real result
  without subscribing or waiting through the ten-second connection timeout.
- **Cantonese translation resource** (`yue.json`) for every string this fork
  adds. Home Assistant 2025.1 does not expose `yue` in its language selector,
  so selector-level reachability remains an upstream limitation rather than a
  verified UI claim.
- **Historical unit baseline** — 89 tests passed on 2026-07-28 in the official
  Home Assistant 2025.1.4 image, including endpoint-only identity, bounded
  concurrency, duplicate-flow, aggregate-result, translation-key and
  first-result-only helper regressions, rejected-record accounting, a real
  flow-manager zeroconf regression, and a fake-MQTT nested-callback regression.
  A clean Python 3.12 runner independently passed the same 89 tests.
  The verified snapshot SHA-256 is
  `10e2a876d0d7123f5c52450b12963b226ff1054f791db0d157fbe3321d0b2809`.
  The current clean recipe pins
  `pytest-homeassistant-custom-component==0.13.205`, which matches Home
  Assistant 2025.1.4 exactly. Its clean functional suite passes 93/93. The
  targeted oversized-integer bad-payload regression independently passes 1/1,
  and the new serial/MQTT rejection group passes 3/3.
  On Windows, the plugin's `pytest-socket` AF_INET socketpair incompatibility
  blocks a normal invocation before test execution; an in-memory Selector-loop
  harness with a no-op plugin socket-disable hook and no repository edits
  produced the local 93/93 result. The canonical unmodified Ubuntu workflow
  subsequently passed 93/93 in 3.36 seconds at
  [run 30359258358](https://github.com/Ding-Ding-Projects/ha-bambulab/actions/runs/30359258358).
- **Focused companion verification** — the Bambu Studio
  `home_assistant_tests` and `home_assistant_sharing_probe` targets compiled;
  the focused CTest set passed 5/5 and the native suite passed 30 cases with
  267 assertions. Path B admits four imports at a time, bounding a full
  32-printer handover to at most eight 30-second waves. Separately, cancelling a
  light-alert transaction cleans up its temporary recovery scene. A
  production-service cross-host probe observed PTR, SRV, TXT and A records,
  completed the authenticated bounded printer-offer fetch, and observed the
  zero-TTL goodbye.
- **Full GUI and clipping verification** — the Bambu Studio Release GUI build
  passed with corrected DLL SHA-256
  `41BB1BFC754E3184C5908E2145A93E3640D3866E59380F32EEFF7A76F418E972`.
  Real Lowlevel headless English captures were reviewed at 720×760 and 520×480.
  That review exposed a text-action shrink/clipping defect; it was fixed,
  rebuilt, and recaptured. Static checks passed 21/21, and the browser
  responsive matrix passed 156/156.
- **Test-gated HACS releases** — every default-branch push or manual dispatch
  runs the pinned suite, builds one root-content `bambu_lab.zip`, publishes one
  immutable comparable `v3.0.N` release above the inherited `v2.x` HACS
  history, and reconciles **Latest** to the
  highest monotonic workflow number so an older overlapping run cannot win by
  finishing last. Pull requests test without releasing. The verified workflow
  published [`v3.0.7`](https://github.com/Ding-Ding-Projects/ha-bambulab/releases/tag/v3.0.7)
  with a root-content zip and checksum. Hassfest passes; the separate HACS
  repository validator is blocked on the fork/upstream's missing license and
  the owner decision in
  [issue #1](https://github.com/Ding-Ding-Projects/ha-bambulab/issues/1).

## Next

1. **Capture the native bilingual layout.** The matching Bambu Studio sharing
   implementation for
   [Ding-Ding-Projects/BambuStudio#16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16)
   has passed its full Release build and real English headless capture at both
   tested sizes. A native capture with the longer bilingual strings is still
   needed; the 156/156 browser matrix is supporting evidence, not a substitute
   for that native run.
2. **A live Home Assistant 2025.1.4 discovery run**, using a genuine zeroconf
   broadcast and the real confirmation flow. The cross-host companion probe
   already proves the advertisement and authenticated bounded fetch at the
   service boundary; this run must prove Home Assistant raises and completes
   the real confirmation card. A controlled, unused RFC 1918 or IPv6 ULA target
   is sufficient to prove a real connection refusal without pretending physical
   hardware was available. TEST-NET addresses prove the payload-policy refusal
   instead, because the integration rejects them before opening a printer
   connection.
3. **A physical-printer end-to-end success run**, replacing the mocked success
   path in `docs/verification.md` when hardware is available.
4. **A current-executor live REST run.** Repeat the historical service exercise
   against the current executor-backed transaction and global import limiter.
5. **Sharing-window expiry ergonomics.** Confirm what Home Assistant shows if
   the Bambu Studio window closes between discovery and confirmation, and keep
   the failure actionable without retaining the expired credential.
6. **Keep hosted evidence current.** Record exact pushed revisions, CI verdicts
   and release links in Bambu Studio issue #16 without treating a queued run as
   a pass or inferring hosted success from local evidence.

## Not planned

- **Cloud-mode unattended add.** Cloud sign-in is interactive by design (e-mail
  codes, 2FA). Automating around that would mean handling account credentials,
  which this fork deliberately does not do.
- **Diverging from upstream.** This fork stays a thin addition so it can track
  `greghesp/ha-bambulab`. Features that are not about unattended printer
  addition belong upstream, not here.
- **Republishing to HACS as a competing integration.** The fork exists to make a
  capability possible, not to fragment the ecosystem. The intended end state is
  upstream taking the idea.
