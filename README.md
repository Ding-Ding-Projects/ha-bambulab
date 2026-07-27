[![Static Badge](https://img.shields.io/badge/HACS-Custom-41BDF5?style=for-the-badge&logo=homeassistantcommunitystore&logoColor=white)](https://github.com/hacs/integration) 
![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/greghesp/ha-bambulab/total?style=for-the-badge)
![GitHub Issues or Pull Requests](https://img.shields.io/github/issues/greghesp/ha-bambulab?style=for-the-badge) [![Discord](https://img.shields.io/discord/1337028866643857429?style=for-the-badge&logo=discord&logoColor=white&label=Discord&color=7289da)](https://discord.gg/rsUHAW3DKz)



![GitHub Release Date](https://img.shields.io/github/release-date-pre/greghesp/ha-bambulab?style=for-the-badge&label=Latest%20Beta%20Release) [![GitHub Release](https://img.shields.io/github/v/release/greghesp/ha-bambulab?include_prereleases&style=for-the-badge)](https://github.com/greghesp/ha-bambulab/releases)

![GitHub Release Date](https://img.shields.io/github/release-date/greghesp/ha-bambulab?style=for-the-badge&label=Latest%20Release) [![GitHub Release](https://img.shields.io/github/v/release/greghesp/ha-bambulab?style=for-the-badge)](https://github.com/greghesp/ha-bambulab/releases)





# Bambu Lab

A Home Assistant Integration for Bambu Lab printers.

> [!NOTE]
> **This is a fork.** It tracks [greghesp/ha-bambulab](https://github.com/greghesp/ha-bambulab)
> and adds exactly one thing: the **`bambu_lab.add_printer` service**, so another program on your
> network can add a printer without anyone retyping its serial, host and access code into the UI.
>
> Home Assistant does not expose config-entry creation over the REST API — only over the
> authenticated WebSocket API — so a plain HTTP call cannot add a printer. Services *are*
> REST-callable, which is what makes this possible:
>
> ```
> POST /api/services/bambu_lab/add_printer  ->  config flow "import" step  ->  config entry
> ```
>
> See [docs/unattended-printer-add.md](docs/unattended-printer-add.md). The connection is still
> verified before anything is written, already-configured serials are left alone, and it is LAN
> mode only — interactive cloud sign-in does not belong in an unattended path.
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

