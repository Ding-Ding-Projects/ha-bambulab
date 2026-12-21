[![Static Badge](https://img.shields.io/badge/HACS-Custom-41BDF5?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=white)](https://github.com/hacs/integration) 
![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/greghesp/ha-bambulab/total?style=for-the-badge)
![GitHub Issues or Pull Requests](https://img.shields.io/github/issues/greghesp/ha-bambulab?style=for-the-badge) [![Discord](https://img.shields.io/discord/1337028866643857429?style=for-the-badge&logo=discord&logoColor=white&label=Discord&color=7289da)](https://discord.gg/rsUHAW3DKz)



![GitHub Release Date](https://img.shields.io/github/release-date-pre/greghesp/ha-bambulab?style=for-the-badge&label=Latest%20Beta%20Release) [![GitHub Release](https://img.shields.io/github/v/release/greghesp/ha-bambulab?include_prereleases&style=for-the-badge)](https://github.com/greghesp/ha-bambulab/releases)

![GitHub Release Date](https://img.shields.io/github/release-date/greghesp/ha-bambulab?style=for-the-badge&label=Latest%20Release) [![GitHub Release](https://img.shields.io/github/v/release/greghesp/ha-bambulab?style=for-the-badge)](https://github.com/greghesp/ha-bambulab/releases)





# Bambu Lab

A Home Assistant Integration for Bambu Lab printers.

> [!NOTE]
> **This is a fork.** It tracks [greghesp/ha-bambulab](https://github.com/greghesp/ha-bambulab)
> and adds one capability: **another program on your network can hand printers to Home Assistant**,
> instead of a human retyping every serial, host and access code into the UI.
>
> Home Assistant does not expose config-entry creation over the REST API — only over the
> authenticated WebSocket API — so a plain HTTP call cannot add a printer. There are two ways
> around that, and this fork implements **both**:
>
> | | **A. Discovery — no token** | **B. Service call — token** |
> | --- | --- | --- |
> | Who starts it | Home Assistant, after the slicer advertises `_bambu-slicer._tcp.local.` | The slicer |
> | HA credential | **None at all** | A long-lived access token |
> | Authorisation | The user confirms the discovery card in the HA UI | Whoever holds the token |
> | Good for | Setting up your own machine | Scripts, automations, unattended runs |
>
> ```
> A:  slicer advertises  ->  discovery card  ->  user confirms  ->  import step  ->  entries
> B:  POST /api/services/bambu_lab/add_printer               ->  import step  ->  entry
> ```
>
> Both end at the same import step, so a printer added either way is identical to a hand-added one.
> Neither skips verification, neither creates duplicates, neither does cloud mode, and neither logs
> the access code. Full detail — including what the slicer must implement — is in
> [docs/unattended-printer-add.md](docs/unattended-printer-add.md); what was actually tested is in
> [docs/verification.md](docs/verification.md).
>
> **Current companion status (2026-07-28):** the full Bambu Studio Release GUI
> build for [BambuStudio#16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16)
> passes, with final corrected DLL SHA-256
> `41BB1BFC754E3184C5908E2145A93E3640D3866E59380F32EEFF7A76F418E972`.
> Real Lowlevel headless English captures were reviewed at 720×760 and 520×480;
> a text-action shrink/clipping defect found in that pass was fixed, rebuilt,
> and recaptured. Static checks pass 21/21 and the browser responsive matrix
> passes 156/156. The focused native suite now passes 30 cases with 267
> assertions, including four-wide Path B latency bounds and cancellation scene
> cleanup. The production cross-host service probe remains green. The earlier
> 89/89 Home Assistant result is retained as historical snapshot evidence; the
> current clean functional suite pins Home Assistant 2025.1.4 and its matching
> `pytest-homeassistant-custom-component==0.13.205` fixture package and passes
> 93/93, including the targeted oversized-integer regression at 1/1 and the
> three new serial/MQTT rejection regressions at 3/3. The normal
> parser and REST import step now also reject serials that could escape cache
> paths or act as MQTT topic wildcards, and a rejected MQTT CONNACK returns
> immediately instead of idling through the ten-second timeout. The normal
> Windows invocation is blocked before test execution by the plugin's
> `pytest-socket` AF_INET socketpair incompatibility; an in-memory Selector-loop
> harness with a no-op plugin socket-disable hook, and no repository edits,
> produced the local 93/93 result. The canonical unmodified Ubuntu workflow
> [passed 93/93 in 3.36 seconds](https://github.com/Ding-Ding-Projects/ha-bambulab/actions/runs/30359258358)
> and published the tested root-content
> [`v3.0.7` HACS package](https://github.com/Ding-Ding-Projects/ha-bambulab/releases/tag/v3.0.7).
> Hassfest is green. The separate HACS repository validator remains red because
> neither this fork nor upstream declares a license; that owner/legal decision is
> tracked in [fork issue #1](https://github.com/Ding-Ding-Projects/ha-bambulab/issues/1)
> rather than guessed here. Native bilingual capture, a
> real Home Assistant discovery/confirmation run, a current-executor live REST
> run, and physical-printer verification are tracked in
> [Bambu Studio issue #16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16);
> this summary does not infer those remaining live results.
>
> Everything else here is upstream's work. Bugs in the integration itself belong
> [upstream](https://github.com/greghesp/ha-bambulab/issues), not on this fork.

Join us on [Discord](https://discord.gg/rsUHAW3DKz)

## Docs

Full documentation for the integration can [be found here](https://docs.page/greghesp/ha-bambulab)

## Contribution

[Want to contribute to ha-bambulab?](https://docs.page/greghesp/ha-bambulab/misc/contributing)

If you feel this integration was valuable and want to support it in other ways, you can [buy Adrian a coffee](https://Ko-fi.com/adriangarside).

## Setup

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=greghesp&repository=ha-bambulab&category=Integration)

For more information on setting up and configuring ha-bambulab, [please read our full documentation](https://docs.page/greghesp/ha-bambulab/installation)

## Dim Sum condition

The dim sum code (the dim sum surprise, its switch and the dim sum release code
names) can never be turned off and may not be modified, removed or bypassed
without written permission. See `LICENSE`.

## Feature conditions

Each feature the software ships is protected by its own condition in `LICENSE`. No one may modify,
remove, disable or bypass a protected feature without written permission.
