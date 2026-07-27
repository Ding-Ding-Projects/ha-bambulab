# Adding a printer without the UI

This fork adds one thing to the upstream integration: a way for another program on
your network — a slicer, a script, an automation — to hand a printer over to Home
Assistant instead of making you retype its serial, host and access code into the
config-flow UI.

## Why this needs a service

Home Assistant does **not** expose config-entry creation over the REST API. Config
flows run over the authenticated **WebSocket** API (`config_entries/flow/*`), driven
step by step, which is impractical to drive from a desktop application.

Services, however, *are* reachable over REST. So the path is:

```
POST /api/services/bambu_lab/add_printer   ->   config flow "import" step   ->   config entry
```

That is the whole idea: a service call is the REST-reachable front door to a config
entry that REST otherwise cannot create.

## The service

`bambu_lab.add_printer` — adds a printer in **LAN mode**.

| Field | Required | Notes |
| --- | --- | --- |
| `serial` | yes | Printer serial. Case-insensitive; normalised to upper case. |
| `host` | yes | LAN IP or hostname of the printer. |
| `access_code` | yes | LAN access code from the printer's screen. |
| `name` | no | Friendly name. Defaults to `<device_type>-<serial>`. |
| `print_cache_count` | no | Default `100`. |
| `timelapse_cache_count` | no | Default `1`. |
| `usage_hours` | no | Default `0`. |
| `disable_ssl_verify` | no | Default `false`. |
| `enable_firmware_update` | no | Default `false`. |

### Example

```bash
curl -X POST "http://homeassistant.local:8123/api/services/bambu_lab/add_printer" \
  -H "Authorization: Bearer $HA_LONG_LIVED_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"serial":"01P00A000000000","host":"192.168.1.50","access_code":"12345678"}'
```

## What it does not do

- **It does not skip verification.** The printer connection is tested before anything
  is written. A printer that does not answer is not added — unattended must not mean
  unchecked.
- **It does not create duplicates.** A serial that is already configured is rejected,
  including entries created before this fork existed (those predate unique IDs, so the
  serial in the entry data is checked as well).
- **It does not do cloud mode.** LAN mode only. Cloud sign-in is interactive by nature
  (e-mail codes, 2FA) and does not belong in an unattended path.

## Enabling the service before you have any printers

The upstream integration registers its services inside `async_setup_entry`, so they
only exist once at least one printer is configured — which is useless for adding your
*first* printer. This fork registers `add_printer` at component level instead.

For the cold-start case (integration installed, zero printers configured), add this to
`configuration.yaml` so Home Assistant loads the component:

```yaml
bambu_lab:
```

Once any printer exists, the component loads on its own and the line is no longer
needed.

## Security notes

- The printer **access code is a credential**. Send it over HTTPS whenever Home
  Assistant is not on loopback, and keep it out of shell history and logs — this
  integration never logs it.
- The long-lived token in the example above grants broad access to Home Assistant.
  Treat it like a password.
