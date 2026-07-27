"""Tests for the fork's unattended printer-add path.

These cover the behaviour that makes the feature safe to expose over REST, not just
the happy path: a printer that does not answer must not be written, an
already-configured serial must not be duplicated, and incomplete input must fail
loudly rather than create a half-configured entry.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bambu_lab.const import DOMAIN

from pytest_homeassistant_custom_component.common import MockConfigEntry

SERIAL = "01P00A000000000"
HOST = "192.168.1.50"
ACCESS_CODE = "12345678"


def _mock_bambu_client(result: int = 0, ip_address: str = HOST):
    """A BambuClient whose try_connection() returns `result`."""
    client = MagicMock()
    client.try_connection = AsyncMock(return_value=result)
    device = MagicMock()
    device.info.device_type = "P1P"
    device.info.ip_address = ip_address
    client.get_device = MagicMock(return_value=device)
    return client


def _import_data(**overrides):
    data = {"serial": SERIAL, "host": HOST, "access_code": ACCESS_CODE}
    data.update(overrides)
    return data


async def _run_import(hass: HomeAssistant, client, **overrides):
    """Run the import flow with the printer connection mocked.

    async_setup_entry is stubbed as well: creating an entry would otherwise start
    the real coordinator and its MQTT thread, which outlives the test. These tests
    are about the flow's decisions, not about bringing a printer online.
    """
    with (
        patch(
            "custom_components.bambu_lab.config_flow.BambuClient",
            return_value=client,
        ),
        patch(
            "custom_components.bambu_lab.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IMPORT},
            data=_import_data(**overrides),
        )
        await hass.async_block_till_done()
        return result


async def test_import_creates_entry(hass: HomeAssistant) -> None:
    """A reachable printer is written with the same shape as the UI LAN flow."""
    result = await _run_import(hass, _mock_bambu_client())

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == SERIAL
    assert result["data"] == {"device_type": "P1P", "serial": SERIAL}

    options = result["options"]
    assert options["host"] == HOST
    assert options["access_code"] == ACCESS_CODE
    assert options["local_mqtt"] is True
    assert options["name"] == f"P1P-{SERIAL}"
    # Defaults must match the UI flow so an imported printer is not subtly different.
    assert options["print_cache_count"] == 100
    assert options["timelapse_cache_count"] == 1
    assert options["usage_hours"] == 0
    assert options["force_ip"] is False


async def test_import_uppercases_serial(hass: HomeAssistant) -> None:
    """Serials must be upper case to work; callers should not have to know that."""
    result = await _run_import(hass, _mock_bambu_client(), serial=SERIAL.lower())

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["serial"] == SERIAL


async def test_import_sets_force_ip_when_host_differs(hass: HomeAssistant) -> None:
    """A host that is not the printer's own IP means the user pinned an address."""
    client = _mock_bambu_client(ip_address="192.168.1.99")
    result = await _run_import(hass, client)

    assert result["options"]["force_ip"] is True


async def test_import_honours_optional_fields(hass: HomeAssistant) -> None:
    """Optional tuning values are passed through rather than silently defaulted."""
    result = await _run_import(
        hass,
        _mock_bambu_client(),
        name="Workshop P1P",
        print_cache_count=5,
        timelapse_cache_count=2,
        usage_hours=12.5,
        disable_ssl_verify=True,
        enable_firmware_update=True,
    )

    options = result["options"]
    assert options["name"] == "Workshop P1P"
    assert options["print_cache_count"] == 5
    assert options["timelapse_cache_count"] == 2
    assert options["usage_hours"] == 12.5
    assert options["disable_ssl_verify"] is True
    assert options["enable_firmware_update"] is True


@pytest.mark.parametrize("missing", ["serial", "host", "access_code"])
async def test_import_requires_all_connection_fields(
    hass: HomeAssistant, missing: str
) -> None:
    """Incomplete input aborts instead of writing a half-configured entry."""
    result = await _run_import(hass, _mock_bambu_client(), **{missing: ""})

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "missing_import_data"


async def test_import_aborts_when_printer_unreachable(hass: HomeAssistant) -> None:
    """Unattended must not mean unchecked: a dead printer is not added."""
    result = await _run_import(hass, _mock_bambu_client(result=-1))

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_import_does_not_duplicate_existing_serial(hass: HomeAssistant) -> None:
    """Entries predating unique IDs are matched on the serial in entry data."""
    MockConfigEntry(
        domain=DOMAIN,
        data={"device_type": "P1P", "serial": SERIAL},
        options={"host": HOST},
    ).add_to_hass(hass)

    result = await _run_import(hass, _mock_bambu_client())

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_import_is_idempotent(hass: HomeAssistant) -> None:
    """Calling twice adds once -- an automation may safely re-run."""
    first = await _run_import(hass, _mock_bambu_client())
    assert first["type"] == FlowResultType.CREATE_ENTRY

    second = await _run_import(hass, _mock_bambu_client())
    assert second["type"] == FlowResultType.ABORT
    assert second["reason"] == "already_configured"
