"""Pairing with a slicer that offers its printers on the LAN.

This is the token-free half of the fork. The `add_printer` service requires the
caller to authenticate to Home Assistant with a long-lived token; this path does
not, because it reverses the direction: the slicer advertises itself over
zeroconf while the user has sharing switched on, Home Assistant raises a
discovery card, and the user confirms in the Home Assistant UI. That
confirmation is the authorisation -- it replaces the token rather than removing
the question.

Everything arriving here comes from another program on the network and is
treated as untrusted input: bounded in size and count, and every field validated
before it reaches the config flow.
"""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import LOGGER

# The zeroconf service type a sharing slicer advertises.
SLICER_SERVICE_TYPE = "_bambu-slicer._tcp.local."

SLICER_FETCH_TIMEOUT = 10
SLICER_MAX_PRINTERS = 32
SLICER_MAX_FIELD_LEN = 256


async def async_fetch_slicer_printers(
    hass: HomeAssistant, host: str, port: int, pairing: str
) -> tuple[list[dict[str, Any]], str]:
    """Ask a discovered slicer for the printers it is currently offering.

    Returns ``(printers, error_key)`` where ``error_key`` is "" on success.

    The pairing token is sent as a bearer header. It came from the slicer's own
    advertisement, so only something that saw the broadcast during the user's
    sharing window can retrieve printer details. It is not a Home Assistant
    credential and grants nothing inside Home Assistant.
    """
    url = f"http://{host}:{port}/bambustudio/printers"
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            url,
            headers={"Authorization": f"Bearer {pairing}"},
            timeout=aiohttp.ClientTimeout(total=SLICER_FETCH_TIMEOUT),
        ) as response:
            if response.status in (401, 403):
                return [], "slicer_rejected_pairing"
            if response.status != 200:
                return [], "cannot_connect_slicer"
            payload = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        # Never log the payload or the token: the payload carries access codes.
        LOGGER.debug(f"async_fetch_slicer_printers: {type(err).__name__} talking to {host}")
        return [], "cannot_connect_slicer"

    return _parse_printers(payload)


def _parse_printers(payload: Any) -> tuple[list[dict[str, Any]], str]:
    """Validate and bound an offer payload. Split out so it is testable alone."""
    raw = payload.get("printers") if isinstance(payload, dict) else payload
    if not isinstance(raw, list):
        return [], "slicer_bad_payload"

    printers: list[dict[str, Any]] = []
    for item in raw[:SLICER_MAX_PRINTERS]:
        if not isinstance(item, dict):
            continue
        serial = str(item.get("serial", ""))[:SLICER_MAX_FIELD_LEN].strip()
        host_value = str(item.get("host", ""))[:SLICER_MAX_FIELD_LEN].strip()
        access_code = str(item.get("access_code", ""))[:SLICER_MAX_FIELD_LEN].strip()
        # A printer missing any of the three cannot be added, and silently
        # importing a partial one would create an entry that never connects.
        if not serial or not host_value or not access_code:
            continue
        entry: dict[str, Any] = {
            "serial": serial,
            "host": host_value,
            "access_code": access_code,
        }
        name = str(item.get("name", ""))[:SLICER_MAX_FIELD_LEN].strip()
        if name:
            entry["name"] = name
        printers.append(entry)

    if not printers:
        return [], "slicer_bad_payload"
    return printers, ""
