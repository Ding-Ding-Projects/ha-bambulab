# Adding printers without the UI

This fork adds two ways for another program on your network — a slicer, a
script, an automation — to hand printers to Home Assistant instead of making you
retype every serial, host and access code into the config-flow UI.

Both end at the same place: the config flow's `import` step, which verifies the
printer and writes a normal config entry. They differ in **who starts it** and
therefore **what credential is involved**.

| | **A. Discovery** (no token) | **B. Service call** (token) |
| --- | --- | --- |
| Who initiates | Home Assistant, after the slicer advertises itself | The slicer |
| HA credential needed | **None** | A long-lived access token |
| Authorisation | The user confirms the discovery card in the HA UI | Whoever holds the token |
| Good for | A person setting up their own machine | Scripts, automations, unattended runs |

Neither one skips verification, and neither can create a duplicate.

---

## A. Discovery — no Home Assistant token at all

Home Assistant does not need to be told anything. The slicer advertises
`_bambu-slicer._tcp.local.` over zeroconf **while the user has sharing switched
on**, Home Assistant notices it and raises a discovery card, and the user
confirms.

```
slicer advertises  ->  HA discovery card  ->  user confirms  ->  import step  ->  config entries
```

**The confirmation replaces the token.** It does not remove the question of
authorisation — it moves it to the person sitting in front of Home Assistant,
which is why nothing is ever imported behind their back.

### What the slicer must do

1. **Advertise** `_bambu-slicer._tcp.local.` on the LAN while sharing is on,
   with these TXT properties:

   | Property | Meaning |
   | --- | --- |
   | `pairing` | A random, short-lived token generated for this sharing window |
   | `name` | Friendly name for the card, e.g. `BambuStudio on studio-pc` |

2. **Serve** `GET /bambustudio/printers` on the advertised port, accepting
   `Authorization: Bearer <pairing>` and returning:

   ```json
   {
     "printers": [
       {
         "serial": "01P00A000000000",
         "host": "192.168.1.50",
         "access_code": "12345678",
         "name": "Workshop P1P"
       }
     ]
   }
   ```

   A bare JSON list works too. `name` is optional; the other three are required
   and a printer missing any of them is skipped rather than half-imported.

3. **Stop advertising and serving** when the sharing window closes.

### Why the pairing token exists

It is *not* a Home Assistant credential and grants nothing inside Home
Assistant. Its only job is that the printer list — which contains **LAN access
codes** — is not readable by anything that did not see the advertisement during
the user's sharing window. Generate a fresh one per window, keep the window
short, and stop serving when it closes.

### Treating the offer as untrusted

The payload comes from another program, so this fork bounds it: at most
32 printers, at most 256 characters per field, whitespace stripped, non-objects
skipped, and a printer missing any required field dropped. A malformed or
hostile offer results in a clear error on the confirmation form, not a pile of
broken entries.

---

## B. Service call — `bambu_lab.add_printer`

Use this when nobody is sitting in front of Home Assistant.

Home Assistant does **not** expose config-entry creation over the REST API.
Config flows run over the authenticated **WebSocket** API
(`config_entries/flow/*`), driven step by step, which is impractical to drive
from a desktop application. Services, however, *are* reachable over REST:

```
POST /api/services/bambu_lab/add_printer   ->   config flow "import" step   ->   config entry
```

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

```bash
curl -X POST "http://homeassistant.local:8123/api/services/bambu_lab/add_printer" \
  -H "Authorization: Bearer $HA_LONG_LIVED_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"serial":"01P00A000000000","host":"192.168.1.50","access_code":"12345678"}'
```

### Enabling the service before you have any printers

The upstream integration registers its services inside `async_setup_entry`, so
they only exist once a printer is configured — useless for adding your *first*
one. This fork registers `add_printer` at component level instead.

For the cold-start case (integration installed, zero printers configured), add
this to `configuration.yaml` so Home Assistant loads the component:

```yaml
bambu_lab:
```

Once any printer exists the component loads on its own and the line is no longer
needed. Path A does not need this — a discovery card loads the integration by
itself.

---

## What neither path does

- **Neither skips verification.** The printer connection is tested before
  anything is written. A printer that does not answer is not added — unattended
  must not mean unchecked.
- **Neither creates duplicates.** A serial that is already configured is left
  alone, including entries created before this fork existed (those predate
  unique IDs, so the serial in the entry data is checked as well).
- **Neither does cloud mode.** LAN mode only. Cloud sign-in is interactive by
  nature (e-mail codes, 2FA) and does not belong in an unattended path.
- **Neither logs the access code.**

## Security notes

- The printer **access code is a credential**. Both paths move it from the
  slicer into Home Assistant. Serve path A over the LAN only while sharing is
  on, use HTTPS for path B whenever Home Assistant is not on loopback, and keep
  both out of shell history and logs.
- The long-lived token in path B grants broad access to Home Assistant. Treat it
  like a password. Path A exists precisely so you do not have to create one.

## Verification

See [`verification.md`](verification.md) for what was actually run, against
which Home Assistant, and what it proved.
