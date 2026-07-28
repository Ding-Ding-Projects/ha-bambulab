"""Tests for the token-free discovery path.

The offer payload arrives from another program on the LAN, so these focus on
what happens when it is malformed, oversized or hostile -- not just when it is
well behaved.
"""

import asyncio
from ipaddress import IPv4Address
import json
import queue
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.components.zeroconf import ZeroconfServiceInfo
from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, UnknownFlow

from custom_components.bambu_lab import slicer_pairing
from custom_components.bambu_lab.const import DOMAIN
from custom_components.bambu_lab.config_flow import (
    SLICER_IMPORT_CONCURRENCY,
    SlicerImportSummary,
    _async_import_slicer_printers,
    _import_connection_semaphore,
    _slicer_import_abort_details,
)
from custom_components.bambu_lab.pybambu import BambuClient, bambu_client
from custom_components.bambu_lab.pybambu.bambu_client import (
    _put_first_connection_result,
)
from custom_components.bambu_lab.slicer_pairing import (
    SLICER_MAX_PRINTERS,
    SLICER_MAX_RESPONSE_BYTES,
    SLICER_SERVICE_TYPE,
    _parse_printers,
    async_fetch_slicer_printers,
    is_printer_serial_valid,
    is_slicer_pairing_token_valid,
    slicer_display_name,
    slicer_discovery_unique_id,
    slicer_endpoint_url,
)

GOOD = {"serial": "01P00A000000000", "host": "192.168.1.50", "access_code": "12345678"}
PAIRING = "pairing-window-credential-0123456789abcdef"


class _FakeContent:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.was_read = False

    async def iter_chunked(self, _size: int):
        self.was_read = True
        for chunk in self._chunks:
            yield chunk


class _FakeResponse:
    def __init__(
        self,
        status: int,
        chunks: list[bytes] | None = None,
        content_length: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.content = _FakeContent(chunks or [])
        self.content_length = content_length
        self.headers = headers or {}


class _FakeResponseContext:
    def __init__(self, response: _FakeResponse) -> None:
        self._response = response

    async def __aenter__(self) -> _FakeResponse:
        return self._response

    async def __aexit__(self, *_args) -> None:
        return None


def _install_fake_session(monkeypatch, response: _FakeResponse) -> MagicMock:
    session = MagicMock()
    session.get.return_value = _FakeResponseContext(response)
    monkeypatch.setattr(
        slicer_pairing,
        "async_get_clientsession",
        lambda _hass: session,
    )
    return session


def _zeroconf_service_info(
    pairing: str,
    *,
    host: str = "192.168.50.10",
    port: int = 42123,
) -> ZeroconfServiceInfo:
    """Build the real HA service-info type used to start a discovery flow."""
    address = IPv4Address(host)
    return ZeroconfServiceInfo(
        ip_address=address,
        ip_addresses=[address],
        port=port,
        hostname="studio-pc.local.",
        type=SLICER_SERVICE_TYPE,
        name=f"Studio PC.{SLICER_SERVICE_TYPE}",
        properties={"pairing": pairing, "name": "Studio PC"},
    )


def test_service_type_is_slicer_specific() -> None:
    """Must not collide with the printers' own advertisements."""
    assert SLICER_SERVICE_TYPE == "_bambu-slicer._tcp.local."


def test_discovery_identity_is_endpoint_only_and_pairing_independent() -> None:
    """Flow identity must stay stable without retaining any credential fragment."""
    identity = slicer_discovery_unique_id("Studio-PC.local.", 42123)

    assert identity == "slicer-studio-pc.local.-42123"
    assert identity == slicer_discovery_unique_id("  STUDIO-PC.LOCAL.  ", 42123)
    assert identity != slicer_discovery_unique_id("Studio-PC.local.", 42124)

    for pairing in (
        "credential-that-must-not-enter-flow-identity",
        "another-fresh-sharing-window-credential",
    ):
        assert pairing not in identity
        assert pairing[:8] not in identity


async def test_zeroconf_flow_uses_endpoint_only_credential_free_unique_id(
    hass: HomeAssistant,
) -> None:
    """The actual discovery flow must never derive identity from its credential."""
    first = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf_service_info(PAIRING),
    )

    try:
        assert first["type"] == FlowResultType.FORM
        assert first["step_id"] == "slicer_confirm"

        progress = hass.config_entries.flow.async_get(first["flow_id"])
        unique_id = progress["context"]["unique_id"]
        assert unique_id == "slicer-192.168.50.10-42123"
        assert PAIRING not in unique_id
        assert PAIRING[:8] not in unique_id

        replacement_pairing = "replacement-window-credential-0123456789abcdef"
        second = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_ZEROCONF},
            data=_zeroconf_service_info(replacement_pairing),
        )

        assert second["type"] == FlowResultType.ABORT
        assert second["reason"] == "already_in_progress"
        assert replacement_pairing not in unique_id
        assert replacement_pairing[:8] not in unique_id
    finally:
        hass.config_entries.flow.async_abort(first["flow_id"])


@pytest.mark.parametrize(
    ("host", "port", "expected"),
    [
        (
            "192.168.50.10",
            49152,
            "http://192.168.50.10:49152/bambustudio/printers",
        ),
        ("10.0.0.8", 1024, "http://10.0.0.8:1024/bambustudio/printers"),
        (
            "fd12:3456::8",
            65535,
            "http://[fd12:3456::8]:65535/bambustudio/printers",
        ),
    ],
)
def test_builds_only_canonical_lan_endpoint_urls(host, port, expected) -> None:
    assert slicer_endpoint_url(host, port) == expected


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("127.0.0.1", 49152),
        ("169.254.169.254", 80),
        ("169.254.1.20", 49152),
        ("fe80::1", 49152),
        ("8.8.8.8", 49152),
        ("192.168.50.10@example.com", 49152),
        ("studio-pc.local", 49152),
        ("192.168.50.10", 80),
        ("192.168.50.10", 0),
        ("192.168.50.10", 65536),
        ("192.168.50.10", "49152"),
    ],
)
def test_rejects_ssrf_and_ambiguous_slicer_endpoints(host, port) -> None:
    assert slicer_endpoint_url(host, port) is None


@pytest.mark.parametrize(
    "pairing",
    [
        "",
        "too-short",
        "credential-with-a-newline\n0123456789abcdef",
        "credential with spaces 0123456789abcdef",
        "x" * 129,
        42,
    ],
)
def test_rejects_unsafe_pairing_header_values(pairing) -> None:
    assert is_slicer_pairing_token_valid(pairing) is False


def test_accepts_production_pairing_shape() -> None:
    assert is_slicer_pairing_token_valid(PAIRING) is True


def test_sanitizes_untrusted_slicer_name_for_ui_and_logs() -> None:
    assert slicer_display_name("  Studio\nPC\x00  ") == "Studio PC"
    assert slicer_display_name(42) == "BambuStudio"
    assert len(slicer_display_name("N" * 500)) == 64


async def test_mqtt_connection_transaction_runs_off_event_loop(monkeypatch) -> None:
    event_loop_thread = threading.get_ident()
    worker_threads: list[int] = []
    client = object.__new__(BambuClient)

    def blocking_probe() -> int:
        worker_threads.append(threading.get_ident())
        return 23

    monkeypatch.setattr(client, "_try_connection_blocking", blocking_probe)

    assert await client.try_connection() == 23
    assert len(worker_threads) == 1
    assert worker_threads[0] != event_loop_thread


def test_duplicate_connection_results_preserve_first_without_blocking() -> None:
    results: queue.Queue[int] = queue.Queue(maxsize=1)

    assert _put_first_connection_result(results, 0) is True
    assert _put_first_connection_result(results, 23) is False
    assert results.get_nowait() == 0


def test_nested_mqtt_callbacks_preserve_first_result_without_blocking(
    monkeypatch,
) -> None:
    """Exercise the real nested Paho callbacks, including duplicate terminals."""

    class FakeMQTTClient:
        def __init__(self) -> None:
            self.on_connect = None
            self.on_disconnect = None
            self.on_message = None
            self.connected_to: tuple[str, int] | None = None
            self.credentials: tuple[str, str] | None = None
            self.loop_stop_calls = 0
            self.disconnect_calls = 0

        def username_pw_set(self, username: str, *, password: str) -> None:
            self.credentials = (username, password)

        def connect(self, host: str, port: int) -> None:
            self.connected_to = (host, port)

        def loop_start(self) -> None:
            assert self.on_connect is not None
            assert self.on_message is not None
            assert self.on_disconnect is not None
            self.on_connect(self, None, {}, 0)
            self.on_message(
                self,
                None,
                SimpleNamespace(payload=b'{"info":{"command":"get_version"}}'),
            )
            successful_push = SimpleNamespace(
                payload=b'{"print":{"command":"push_status","msg":0}}'
            )
            self.on_message(self, None, successful_push)
            self.on_message(self, None, successful_push)
            self.on_disconnect(self, None, 23)

        def loop_stop(self) -> None:
            self.loop_stop_calls += 1

        def disconnect(self) -> None:
            self.disconnect_calls += 1

    fake_mqtt = FakeMQTTClient()
    monkeypatch.setattr(bambu_client.mqtt, "Client", lambda: fake_mqtt)

    client = object.__new__(BambuClient)
    client._mock = False
    client._local_mqtt = True
    client._access_code = "12345678"
    client._port = 8883
    client.host = "192.168.1.50"
    client.client = None
    client._device = SimpleNamespace(
        info_update=MagicMock(),
        print_update=MagicMock(),
    )
    client.setup_tls = MagicMock()
    client.subscribe_and_request_info = MagicMock()

    results: list[int] = []
    failures: list[BaseException] = []

    def run_transaction() -> None:
        try:
            results.append(client._try_connection_blocking())
        except BaseException as err:
            failures.append(err)

    worker = threading.Thread(target=run_transaction, daemon=True)
    worker.start()
    worker.join(timeout=2)

    assert not worker.is_alive(), "a duplicate terminal callback blocked Paho"
    assert failures == []
    assert results == [0]
    assert fake_mqtt.connected_to == ("192.168.1.50", 8883)
    assert fake_mqtt.credentials == ("bblp", "12345678")
    assert fake_mqtt.loop_stop_calls == 1
    assert fake_mqtt.disconnect_calls == 1
    client.subscribe_and_request_info.assert_called_once_with()
    client._device.info_update.assert_called_once_with(
        data={"command": "get_version"}
    )
    assert client._device.print_update.call_count == 2


def test_rejected_mqtt_connection_returns_without_timeout_or_subscribe(
    monkeypatch,
) -> None:
    """A nonzero CONNACK is the result, not a reason to wait ten seconds."""

    class RejectingMQTTClient:
        def __init__(self) -> None:
            self.on_connect = None
            self.on_disconnect = None
            self.on_message = None
            self.loop_stop_calls = 0
            self.disconnect_calls = 0

        def username_pw_set(self, _username: str, *, password: str) -> None:
            assert password == "12345678"

        def connect(self, host: str, port: int) -> None:
            assert (host, port) == ("192.168.1.50", 8883)

        def loop_start(self) -> None:
            assert self.on_connect is not None
            self.on_connect(self, None, {}, 5)

        def loop_stop(self) -> None:
            self.loop_stop_calls += 1

        def disconnect(self) -> None:
            self.disconnect_calls += 1

    fake_mqtt = RejectingMQTTClient()
    monkeypatch.setattr(bambu_client.mqtt, "Client", lambda: fake_mqtt)

    client = object.__new__(BambuClient)
    client._mock = False
    client._local_mqtt = True
    client._access_code = "12345678"
    client._port = 8883
    client.host = "192.168.1.50"
    client.client = None
    client.setup_tls = MagicMock()
    client.subscribe_and_request_info = MagicMock()

    assert client._try_connection_blocking() == 5
    client.subscribe_and_request_info.assert_not_called()
    assert fake_mqtt.loop_stop_calls == 1
    assert fake_mqtt.disconnect_calls == 1


async def test_import_connection_limiter_is_instance_wide_and_bounded() -> None:
    hass = SimpleNamespace(data={})
    active = 0
    peak = 0
    started = 0
    first_wave = asyncio.Event()
    release = asyncio.Event()

    async def contender() -> None:
        nonlocal active, peak, started
        async with _import_connection_semaphore(hass):
            active += 1
            started += 1
            peak = max(peak, active)
            if started == SLICER_IMPORT_CONCURRENCY:
                first_wave.set()
            try:
                await release.wait()
            finally:
                active -= 1

    tasks = [
        asyncio.create_task(contender())
        for _ in range(SLICER_IMPORT_CONCURRENCY * 2)
    ]
    await asyncio.wait_for(first_wave.wait(), timeout=1)
    await asyncio.sleep(0)

    assert started == SLICER_IMPORT_CONCURRENCY
    assert peak == SLICER_IMPORT_CONCURRENCY
    assert _import_connection_semaphore(hass) is _import_connection_semaphore(hass)

    release.set()
    await asyncio.gather(*tasks)
    assert started == SLICER_IMPORT_CONCURRENCY * 2
    assert active == 0


async def test_slicer_imports_run_in_bounded_batches() -> None:
    active = 0
    peak = 0
    started = 0
    first_wave = asyncio.Event()
    release = asyncio.Event()

    class FakeFlowManager:
        async def async_init(self, _domain, *, context, data):
            nonlocal active, peak, started
            assert context["source"] == "import"
            assert data["serial"].startswith("SERIAL-")
            active += 1
            started += 1
            peak = max(peak, active)
            if started == SLICER_IMPORT_CONCURRENCY:
                first_wave.set()
            try:
                await release.wait()
                return {"type": FlowResultType.CREATE_ENTRY}
            finally:
                active -= 1

    hass = SimpleNamespace(
        config_entries=SimpleNamespace(flow=FakeFlowManager()),
    )
    printers = [
        {
            "serial": f"SERIAL-{index}",
            "host": "192.168.1.50",
            "access_code": "test-value",
        }
        for index in range(SLICER_IMPORT_CONCURRENCY * 2 + 1)
    ]

    importing = asyncio.create_task(_async_import_slicer_printers(hass, printers))
    await asyncio.wait_for(first_wave.wait(), timeout=1)
    await asyncio.sleep(0)

    assert started == SLICER_IMPORT_CONCURRENCY
    assert peak == SLICER_IMPORT_CONCURRENCY

    release.set()
    summary = await importing
    assert type(summary).__name__ == "SlicerImportSummary"
    assert summary.added == len(printers)
    assert summary.already_configured == 0
    assert summary.in_progress == 0
    assert summary.failed == 0
    assert summary.rejected == 0
    assert summary.total == len(printers)
    assert started == len(printers)
    assert active == 0


async def test_slicer_import_summary_preserves_mixed_outcomes() -> None:
    class FakeFlowManager:
        async def async_init(self, _domain, *, context, data):
            assert context["source"] == "import"
            serial = data["serial"]
            if serial == "CREATE":
                return {"type": FlowResultType.CREATE_ENTRY}
            if serial == "EXISTS":
                return {
                    "type": FlowResultType.ABORT,
                    "reason": "already_configured",
                }
            if serial == "PROGRESS":
                return {
                    "type": FlowResultType.ABORT,
                    "reason": "already_in_progress",
                }
            if serial == "BROKEN":
                return {
                    "type": FlowResultType.ABORT,
                    "reason": "cannot_connect",
                }
            raise UnknownFlow("synthetic child-flow failure")

    hass = SimpleNamespace(
        config_entries=SimpleNamespace(flow=FakeFlowManager()),
    )
    printers = [
        {
            "serial": serial,
            "host": "192.168.1.50",
            "access_code": "test-value",
        }
        for serial in ("CREATE", "EXISTS", "PROGRESS", "BROKEN", "EXCEPTION")
    ]

    summary = await _async_import_slicer_printers(hass, printers, rejected=3)

    assert type(summary).__name__ == "SlicerImportSummary"
    assert summary.added == 1
    assert summary.already_configured == 1
    assert summary.in_progress == 1
    assert summary.failed == 2
    assert summary.rejected == 3
    assert summary.total == len(printers) + 3


def test_slicer_import_summary_maps_to_truthful_abort_copy() -> None:
    reason, placeholders = _slicer_import_abort_details(
        SlicerImportSummary(
            added=1,
            already_configured=1,
            failed=1,
            rejected=2,
        )
    )
    assert reason == "import_partial"
    assert placeholders == {
        "added": "1",
        "total": "5",
        "skipped": "1",
        "failed": "1",
        "rejected": "2",
    }

    reason, placeholders = _slicer_import_abort_details(
        SlicerImportSummary(failed=2)
    )
    assert reason == "import_failed"
    assert placeholders == {
        "added": "0",
        "total": "2",
        "skipped": "0",
        "failed": "2",
        "rejected": "0",
    }

    reason, placeholders = _slicer_import_abort_details(
        SlicerImportSummary(rejected=2)
    )
    assert reason == "import_failed"
    assert placeholders == {
        "added": "0",
        "total": "2",
        "skipped": "0",
        "failed": "0",
        "rejected": "2",
    }

    assert _slicer_import_abort_details(
        SlicerImportSummary(added=2)
    )[0] == "import_complete"
    assert _slicer_import_abort_details(
        SlicerImportSummary()
    ) == ("no_slicer_printers", None)


async def test_fetch_is_authenticated_bounded_and_does_not_follow_redirects(
    monkeypatch,
) -> None:
    body = json.dumps({"printers": [GOOD]}).encode()
    response = _FakeResponse(200, [body[:8], body[8:]], len(body))
    session = _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert error == ""
    assert printers == [GOOD]
    assert rejected == 0
    session.get.assert_called_once()
    url, = session.get.call_args.args
    kwargs = session.get.call_args.kwargs
    assert url == "http://192.168.50.10:49152/bambustudio/printers"
    assert kwargs["headers"] == {
        "Authorization": f"Bearer {PAIRING}",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    assert kwargs["allow_redirects"] is False
    assert kwargs["raise_for_status"] is False
    assert kwargs["auto_decompress"] is False


@pytest.mark.parametrize("status", [301, 302, 307, 308])
async def test_fetch_rejects_redirect_without_reading_a_body(
    monkeypatch, status: int
) -> None:
    response = _FakeResponse(status, [b'{"printers": []}'])
    session = _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == "cannot_connect_slicer"
    assert rejected == 0
    assert response.content.was_read is False
    assert session.get.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    ("status", "expected_error"),
    [
        (401, "slicer_rejected_pairing"),
        (403, "slicer_rejected_pairing"),
        (404, "cannot_connect_slicer"),
        (500, "cannot_connect_slicer"),
    ],
)
async def test_fetch_maps_http_failures_without_reading_a_body(
    monkeypatch, status: int, expected_error: str
) -> None:
    response = _FakeResponse(status, [b"sensitive response body"])
    _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == expected_error
    assert rejected == 0
    assert response.content.was_read is False


async def test_fetch_rejects_declared_oversize_before_reading(
    monkeypatch,
) -> None:
    response = _FakeResponse(
        200,
        [b'{"printers": []}'],
        SLICER_MAX_RESPONSE_BYTES + 1,
    )
    _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 0
    assert response.content.was_read is False


async def test_fetch_rejects_compressed_response_before_reading(
    monkeypatch,
) -> None:
    response = _FakeResponse(
        200,
        [b"compressed bytes"],
        headers={"Content-Encoding": "gzip"},
    )
    _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 0
    assert response.content.was_read is False


async def test_fetch_stops_streaming_before_an_oversize_body_is_parsed(
    monkeypatch,
) -> None:
    response = _FakeResponse(
        200,
        [
            b"{" * (SLICER_MAX_RESPONSE_BYTES // 2),
            b"{" * (SLICER_MAX_RESPONSE_BYTES // 2 + 1),
        ],
    )
    _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 0
    assert response.content.was_read is True


async def test_fetch_maps_invalid_json_to_bad_payload(monkeypatch) -> None:
    response = _FakeResponse(200, [b'{"printers": ['])
    _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 0


async def test_fetch_maps_oversized_json_integer_to_bad_payload(monkeypatch) -> None:
    # Python 3.12 raises plain ValueError, rather than JSONDecodeError, when an
    # integer exceeds its bounded digit-conversion limit. Keep the body below
    # the transport cap so this specifically exercises JSON classification.
    body = b'{"printers": [' + (b"9" * 5000) + b"]}"
    assert len(body) < SLICER_MAX_RESPONSE_BYTES
    response = _FakeResponse(200, [body])
    _install_fake_session(monkeypatch, response)

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "192.168.50.10", 49152, PAIRING
    )

    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 0


async def test_fetch_rejects_unsafe_endpoint_without_opening_a_session(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        slicer_pairing,
        "async_get_clientsession",
        lambda _hass: pytest.fail("an unsafe endpoint must not create a session"),
    )

    printers, error, rejected = await async_fetch_slicer_printers(
        object(), "127.0.0.1", 49152, PAIRING
    )

    assert printers == []
    assert error == "cannot_connect_slicer"
    assert rejected == 0


async def test_fetch_failure_log_omits_token_and_exception_message(
    monkeypatch, caplog
) -> None:
    access_code = "do-not-log-this-access-code"
    session = MagicMock()
    session.get.side_effect = slicer_pairing.aiohttp.ClientConnectionError(
        f"{PAIRING} {access_code}"
    )
    monkeypatch.setattr(
        slicer_pairing,
        "async_get_clientsession",
        lambda _hass: session,
    )

    with caplog.at_level("DEBUG", logger=slicer_pairing.LOGGER.name):
        printers, error, rejected = await async_fetch_slicer_printers(
            object(), "192.168.50.10", 49152, PAIRING
        )

    assert printers == []
    assert error == "cannot_connect_slicer"
    assert rejected == 0
    assert PAIRING not in caplog.text
    assert access_code not in caplog.text


def test_parses_a_wrapped_list() -> None:
    printers, error, rejected = _parse_printers({"printers": [GOOD]})
    assert error == ""
    assert printers == [GOOD]
    assert rejected == 0


def test_parses_a_bare_list() -> None:
    printers, error, rejected = _parse_printers([GOOD])
    assert error == ""
    assert printers == [GOOD]
    assert rejected == 0


def test_rejects_serials_unsafe_for_cache_paths_and_mqtt_topics() -> None:
    unsafe_serials = (
        "../escape",
        "ABC/DEF",
        "ABC+DEF",
        "ABC#DEF",
        "ABC.DEF",
        "A" * 65,
    )

    assert is_printer_serial_valid(GOOD["serial"])
    assert is_printer_serial_valid("SERIAL-1_TEST")
    for serial in unsafe_serials:
        assert not is_printer_serial_valid(serial)
        printers, error, rejected = _parse_printers(
            [{**GOOD, "serial": serial}]
        )
        assert printers == []
        assert error == "slicer_bad_payload"
        assert rejected == 1


def test_empty_printer_list_is_valid_and_reaches_no_printers_flow() -> None:
    printers, error, rejected = _parse_printers({"printers": []})

    assert printers == []
    assert error == ""
    assert rejected == 0


async def test_parser_deduplicates_serials_before_import_flow_spawns() -> None:
    duplicate = {
        **GOOD,
        "serial": f"  {GOOD['serial'].lower()}  ",
        "host": "192.168.1.51",
        "access_code": "different-but-must-not-win",
    }
    printers, error, rejected = _parse_printers(
        {"printers": [GOOD, duplicate]}
    )
    active_serials: set[str] = set()
    spawned_serials: list[str] = []

    class DuplicateSensitiveFlowManager:
        async def async_init(self, _domain, *, context, data):
            assert context["source"] == "import"
            normalized_serial = data["serial"].strip().upper()
            assert normalized_serial not in active_serials
            active_serials.add(normalized_serial)
            spawned_serials.append(data["serial"])
            try:
                await asyncio.sleep(0)
                return {"type": FlowResultType.CREATE_ENTRY}
            finally:
                active_serials.remove(normalized_serial)

    hass = SimpleNamespace(
        config_entries=SimpleNamespace(flow=DuplicateSensitiveFlowManager()),
    )
    summary = await _async_import_slicer_printers(
        hass,
        printers,
        rejected=rejected,
    )

    assert error == ""
    assert rejected == 1
    assert printers == [GOOD]
    assert spawned_serials == [GOOD["serial"]]
    assert summary.added == 1
    assert summary.rejected == 1
    assert summary.total == 2


def test_keeps_optional_name() -> None:
    printers, _, rejected = _parse_printers([{**GOOD, "name": "Workshop"}])
    assert printers[0]["name"] == "Workshop"
    assert rejected == 0


@pytest.mark.parametrize("missing", ["serial", "host", "access_code"])
def test_drops_printers_missing_required_fields(missing: str) -> None:
    """A partial printer would create an entry that can never connect."""
    incomplete = {k: v for k, v in GOOD.items() if k != missing}
    printers, error, rejected = _parse_printers([incomplete])
    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 1


def test_keeps_good_printers_alongside_bad_ones() -> None:
    printers, error, rejected = _parse_printers(
        [{"serial": "x"}, GOOD, "not-a-dict", 42]
    )
    assert error == ""
    assert printers == [GOOD]
    assert rejected == 3


@pytest.mark.parametrize("payload", [None, 42, "string", {"printers": "nope"}])
def test_rejects_non_list_payloads(payload) -> None:
    printers, error, rejected = _parse_printers(payload)
    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 0


def test_caps_the_number_of_printers() -> None:
    """A hostile or broken slicer must not be able to flood the config entries."""
    printers, error, rejected = _parse_printers(
        [GOOD | {"serial": f"S{i:015d}"} for i in range(500)]
    )
    assert error == ""
    assert len(printers) == SLICER_MAX_PRINTERS
    assert rejected == 500 - SLICER_MAX_PRINTERS


def test_rejects_oversized_fields_instead_of_truncating_credentials() -> None:
    printers, _, rejected = _parse_printers([{**GOOD, "name": "N" * 5000}])
    assert printers == []
    assert rejected == 1


@pytest.mark.parametrize("field", ["serial", "host", "access_code", "name"])
def test_rejects_non_string_fields(field: str) -> None:
    printers, error, rejected = _parse_printers(
        [{**GOOD, field: {"nested": "value"}}]
    )
    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 1


@pytest.mark.parametrize("field", ["serial", "access_code", "name"])
def test_rejects_nonprintable_payload_fields(field: str) -> None:
    printers, error, rejected = _parse_printers(
        [{**GOOD, field: "value\nforged-log-line"}]
    )
    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 1


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "169.254.169.254",
        "169.254.1.20",
        "fe80::1",
        "8.8.8.8",
        "printer.local",
        "192.168.1.50@example.com",
    ],
)
def test_rejects_unsafe_printer_targets_from_offer(host: str) -> None:
    printers, error, rejected = _parse_printers([{**GOOD, "host": host}])
    assert printers == []
    assert error == "slicer_bad_payload"
    assert rejected == 1


def test_strips_whitespace() -> None:
    printers, _, rejected = _parse_printers(
        [{k: f"  {v}  " for k, v in GOOD.items()}]
    )
    assert printers[0] == GOOD
    assert rejected == 0


def test_translation_json_has_no_duplicate_object_keys() -> None:
    translation_dir = (
        Path(__file__).resolve().parents[1]
        / "custom_components"
        / "bambu_lab"
        / "translations"
    )

    def reject_duplicate_keys(pairs):
        parsed = {}
        for key, value in pairs:
            if key in parsed:
                raise ValueError(f"duplicate JSON object key: {key}")
            parsed[key] = value
        return parsed

    parsed = {}
    for translation_path in translation_dir.glob("*.json"):
        parsed[translation_path.name] = json.loads(
            translation_path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )

    english_abort = parsed["en.json"]["config"]["abort"]
    assert english_abort["no_printers"] == "No unconfigured printers found in the account."
    assert english_abort["no_slicer_printers"] == (
        "The slicer is not offering any printers right now."
    )

    partial_placeholders = (
        "{total}",
        "{added}",
        "{skipped}",
        "{failed}",
        "{rejected}",
    )
    failed_placeholders = (
        "{total}",
        "{skipped}",
        "{failed}",
        "{rejected}",
    )
    for language in ("en.json", "yue.json"):
        abort_copy = parsed[language]["config"]["abort"]
        assert "{total}" in abort_copy["import_complete"]
        for placeholder in partial_placeholders:
            assert placeholder in abort_copy["import_partial"]
        for placeholder in failed_placeholders:
            assert placeholder in abort_copy["import_failed"]
        assert "{added}" not in abort_copy["import_failed"]
