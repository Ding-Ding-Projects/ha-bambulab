# Verification

What was actually run for this fork's changes, against what, and what it proved.
Nothing here is predicted or inferred — every line was executed.

## Environment

A **throwaway Ubuntu 24.04 WSL container**, created and destroyed for the
purpose. Home Assistant **2025.1.4** (the floor declared in `hacs.json`) in a
clean virtualenv, with the fork's `custom_components/bambu_lab` copied into a
fresh config directory.

## 1. Live REST against a running Home Assistant

The service path (B) driven end to end through HTTP, against a real running
instance rather than a test harness:

```
[1] bambu_lab services visible over REST: ['add_printer']
    add_printer present with ZERO printers configured: True
[2] missing required fields -> http 400
[3] unreachable printer (192.0.2.1) -> http 500, failed loudly
[4] bambu entities created by the failed add: 0
[5] log shows the flow verified the printer and aborted: True
=> ALL PASS
```

`192.0.2.1` is TEST-NET-1, guaranteed unroutable, so the failure is real rather
than simulated. The log confirms the reason instead of it being inferred from a
status code:

```
add_printer: requested for serial '01P00A000000000'
async_step_import: importing serial '01P00A000000000' at '192.0.2.1'
async_step_import: could not connect to '01P00A000000000' at '192.0.2.1'
HomeAssistantError: Could not add printer '01P00A000000000': cannot_connect
```

**What this proves:** a plain REST call reaches the config flow, which REST
cannot otherwise do; the service exists before any printer does; and a printer
that does not answer is verified and refused rather than written.

## 2. Unit tests

`25 passed`, run in the same container.

**`tests/test_add_printer.py` (10)** — the import step with the printer mocked,
so the *success* path is covered too: entry creation and its exact data/options
shape, serial upper-casing, `force_ip` when the host differs from the printer's
own IP, optional-field passthrough, every missing-field case, unreachable
printers, duplicate serials, and idempotency.

**`tests/test_slicer_pairing.py` (15)** — the discovery path's offer parsing,
treated as untrusted input: wrapped and bare lists, optional names, dropped
partial printers, good printers surviving alongside malformed ones, non-list
payloads, the 32-printer cap, field truncation at 256 characters, and
whitespace stripping.

## 3. What is NOT verified

Stated plainly rather than left to assumption:

- **No real printer was involved.** No Bambu Lab hardware is available here, so
  the success path is proven with `BambuClient` mocked. What is verified live is
  everything up to and including the connection attempt.
- **The discovery path was not exercised over a real zeroconf broadcast.** Its
  parsing and bounds are unit-tested and the flow steps are wired, but no slicer
  yet advertises `_bambu-slicer._tcp.local.` — the BambuStudio side is not
  built. The first end-to-end discovery run should be treated as unproven until
  someone does it.
- **CI ran red three times before this suite passed**, each time on a missing
  test-environment package rather than a code fault (`async_upnp_client`,
  `hass_frontend`, `haffmpeg`, `zeroconf` — component requirements a real Home
  Assistant fetches at runtime). The recipe is now rebuilt and run locally in a
  clean container before pushing.

## Reproducing

```bash
pip install -r requirements-test.txt
pytest tests -q
```
