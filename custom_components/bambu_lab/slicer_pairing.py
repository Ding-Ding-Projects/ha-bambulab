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
import ipaddress
import json
import re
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
SLICER_MAX_SERIAL_LEN = 64
SLICER_MAX_RESPONSE_BYTES = 64 * 1024
SLICER_MIN_PORT = 1024

_PAIRING_TOKEN_RE = re.compile(r"[A-Za-z0-9._~-]{32,128}\Z")
_PRINTER_SERIAL_RE = re.compile(
    rf"[A-Za-z0-9][A-Za-z0-9_-]{{0,{SLICER_MAX_SERIAL_LEN - 1}}}\Z"
)
_ALLOWED_IPV4_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
_ALLOWED_IPV6_NETWORKS = (
    ipaddress.ip_network("fc00::/7"),
)


def _lan_address(host: Any) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Return a canonical LAN address, or ``None`` for an unsafe target."""
    if not isinstance(host, (str, ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return None

    raw_host = str(host).strip()
    # Scoped IPv6 URLs need interface-specific handling. Zeroconf supplies the
    # resolved address here, so reject user-controlled scope syntax instead of
    # risking URL parsing differences around a percent sign.
    if not raw_host or "%" in raw_host:
        return None
    try:
        address = ipaddress.ip_address(raw_host)
    except ValueError:
        return None

    networks = (
        _ALLOWED_IPV4_NETWORKS
        if isinstance(address, ipaddress.IPv4Address)
        else _ALLOWED_IPV6_NETWORKS
    )
    return address if any(address in network for network in networks) else None


def slicer_endpoint_url(host: Any, port: Any) -> str | None:
    """Build the one permitted slicer URL after LAN and port validation.

    Accepting only numeric LAN addresses prevents hostname rebinding and URL
    delimiter tricks. Requiring an unprivileged port also blocks the usual
    loopback/cloud-metadata service targets while matching Bambu Studio's
    ephemeral listener.
    """
    if isinstance(port, bool) or not isinstance(port, int):
        return None
    if not SLICER_MIN_PORT <= port <= 65535:
        return None

    address = _lan_address(host)
    if address is None:
        return None
    url_host = (
        f"[{address.compressed}]"
        if isinstance(address, ipaddress.IPv6Address)
        else address.compressed
    )
    return f"http://{url_host}:{port}/bambustudio/printers"


def is_slicer_pairing_token_valid(pairing: Any) -> bool:
    """Return whether a TXT value is safe to place in a bearer header."""
    return (
        isinstance(pairing, str)
        and _PAIRING_TOKEN_RE.fullmatch(pairing) is not None
    )


def is_printer_serial_valid(serial: Any) -> bool:
    """Return whether a printer ID is safe in MQTT topics and cache paths."""
    return (
        isinstance(serial, str)
        and _PRINTER_SERIAL_RE.fullmatch(serial) is not None
    )


def slicer_discovery_unique_id(host: str, port: int) -> str:
    """Return a stable, non-secret identity for one advertised endpoint.

    Pairing values are credentials for the temporary offer and must never be
    copied into Home Assistant flow identity or storage, even partially.
    """
    return f"slicer-{host.strip().casefold()}-{int(port)}"


def slicer_display_name(name: Any) -> str:
    """Return one bounded, printable line for UI and diagnostics."""
    if not isinstance(name, str):
        return "BambuStudio"
    printable = "".join(
        character if character.isprintable() else " " for character in name
    )
    normalized = " ".join(printable.split())
    return normalized[:64] or "BambuStudio"


async def async_fetch_slicer_printers(
    hass: HomeAssistant, host: str, port: int, pairing: str
) -> tuple[list[dict[str, Any]], str, int]:
    """Ask a discovered slicer for the printers it is currently offering.

    Returns ``(printers, error_key, rejected_count)``. ``error_key`` is empty
    when at least one valid printer remains (or the offer is an empty list);
    ``rejected_count`` accounts for malformed, duplicate, and over-limit
    records without exposing any record contents.

    The pairing token is sent as a bearer header. It came from the slicer's own
    advertisement, so only something that saw the broadcast during the user's
    sharing window can retrieve printer details. It is not a Home Assistant
    credential and grants nothing inside Home Assistant.
    """
    if not is_slicer_pairing_token_valid(pairing):
        return [], "slicer_rejected_pairing", 0

    url = slicer_endpoint_url(host, port)
    if url is None:
        LOGGER.debug("async_fetch_slicer_printers: rejected an unsafe discovery endpoint")
        return [], "cannot_connect_slicer", 0

    session = async_get_clientsession(hass)
    try:
        async with session.get(
            url,
            headers={
                "Authorization": f"Bearer {pairing}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            timeout=aiohttp.ClientTimeout(total=SLICER_FETCH_TIMEOUT),
            # Never replay the pairing credential to a redirect target. Even a
            # same-origin redirect could move it to an unintended handler.
            allow_redirects=False,
            # Inspect 401/403 ourselves so the UI can distinguish a stale
            # pairing window from an ordinary connection failure.
            raise_for_status=False,
            # The production probe emits plain JSON. Refusing transparent
            # decompression avoids allocating a compression bomb before our
            # streaming byte limit gets a chance to run.
            auto_decompress=False,
        ) as response:
            if response.status in (401, 403):
                return [], "slicer_rejected_pairing", 0
            if response.status != 200:
                return [], "cannot_connect_slicer", 0

            content_encoding = response.headers.get("Content-Encoding", "")
            if content_encoding.strip().casefold() not in ("", "identity"):
                return [], "slicer_bad_payload", 0

            declared_length = response.content_length
            if declared_length is not None and (
                declared_length < 0 or declared_length > SLICER_MAX_RESPONSE_BYTES
            ):
                return [], "slicer_bad_payload", 0

            # Content-Length can be absent or false. Bound the identity-encoded
            # body while it is read, before JSON parsing can allocate from it.
            body = bytearray()
            async for chunk in response.content.iter_chunked(8192):
                if len(body) + len(chunk) > SLICER_MAX_RESPONSE_BYTES:
                    return [], "slicer_bad_payload", 0
                body.extend(chunk)

            try:
                payload = json.loads(body)
            except (
                json.JSONDecodeError,
                UnicodeDecodeError,
                RecursionError,
                ValueError,
            ):
                return [], "slicer_bad_payload", 0
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        # Never log the payload or the token: the payload carries access codes.
        LOGGER.debug(
            "async_fetch_slicer_printers: %s talking to %s",
            type(err).__name__,
            host,
        )
        return [], "cannot_connect_slicer", 0

    return _parse_printers(payload)


def _bounded_text(value: Any) -> str | None:
    """Return a bounded JSON string without coercing hostile structured data."""
    if (
        not isinstance(value, str)
        or len(value) > SLICER_MAX_FIELD_LEN
        or any(not character.isprintable() for character in value)
    ):
        return None
    text = value.strip()
    return text or None


def _parse_printers(payload: Any) -> tuple[list[dict[str, Any]], str, int]:
    """Validate and bound an offer payload. Split out so it is testable alone."""
    raw = payload.get("printers") if isinstance(payload, dict) else payload
    if not isinstance(raw, list):
        return [], "slicer_bad_payload", 0
    if not raw:
        return [], "", 0

    printers: list[dict[str, Any]] = []
    # Count every offered record that cannot become a child flow. Records past
    # the hard cap are never inspected, but they still belong in the final
    # user-facing total instead of disappearing behind an "all imported" result.
    rejected = max(0, len(raw) - SLICER_MAX_PRINTERS)
    seen_serials: set[str] = set()
    for item in raw[:SLICER_MAX_PRINTERS]:
        if not isinstance(item, dict):
            rejected += 1
            continue
        serial = _bounded_text(item.get("serial"))
        host_value = _bounded_text(item.get("host"))
        access_code = _bounded_text(item.get("access_code"))
        # A printer missing any of the three cannot be added, and silently
        # importing a partial one would create an entry that never connects.
        # The host is also a request target after confirmation, so accepting
        # loopback, public, or URL-like values here would turn the offer into an
        # SSRF primitive.
        if (
            serial is None
            or not is_printer_serial_valid(serial)
            or host_value is None
            or access_code is None
            or _lan_address(host_value) is None
        ):
            rejected += 1
            continue
        entry: dict[str, Any] = {
            "serial": serial,
            "host": host_value,
            "access_code": access_code,
        }
        raw_name = item.get("name")
        name = _bounded_text(raw_name) if raw_name is not None else None
        if raw_name is not None and name is None:
            rejected += 1
            continue
        if name is not None:
            entry["name"] = name
        serial_key = serial.upper()
        if serial_key in seen_serials:
            rejected += 1
            continue
        seen_serials.add(serial_key)
        printers.append(entry)

    if not printers:
        return [], "slicer_bad_payload", rejected
    return printers, "", rejected
