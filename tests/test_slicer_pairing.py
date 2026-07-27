"""Tests for the token-free discovery path.

The offer payload arrives from another program on the LAN, so these focus on
what happens when it is malformed, oversized or hostile -- not just when it is
well behaved.
"""

import pytest

from custom_components.bambu_lab.slicer_pairing import (
    SLICER_MAX_FIELD_LEN,
    SLICER_MAX_PRINTERS,
    SLICER_SERVICE_TYPE,
    _parse_printers,
)

GOOD = {"serial": "01P00A000000000", "host": "192.168.1.50", "access_code": "12345678"}


def test_service_type_is_slicer_specific() -> None:
    """Must not collide with the printers' own advertisements."""
    assert SLICER_SERVICE_TYPE == "_bambu-slicer._tcp.local."


def test_parses_a_wrapped_list() -> None:
    printers, error = _parse_printers({"printers": [GOOD]})
    assert error == ""
    assert printers == [GOOD]


def test_parses_a_bare_list() -> None:
    printers, error = _parse_printers([GOOD])
    assert error == ""
    assert printers == [GOOD]


def test_keeps_optional_name() -> None:
    printers, _ = _parse_printers([{**GOOD, "name": "Workshop"}])
    assert printers[0]["name"] == "Workshop"


@pytest.mark.parametrize("missing", ["serial", "host", "access_code"])
def test_drops_printers_missing_required_fields(missing: str) -> None:
    """A partial printer would create an entry that can never connect."""
    incomplete = {k: v for k, v in GOOD.items() if k != missing}
    printers, error = _parse_printers([incomplete])
    assert printers == []
    assert error == "slicer_bad_payload"


def test_keeps_good_printers_alongside_bad_ones() -> None:
    printers, error = _parse_printers([{"serial": "x"}, GOOD, "not-a-dict", 42])
    assert error == ""
    assert printers == [GOOD]


@pytest.mark.parametrize("payload", [None, 42, "string", {"printers": "nope"}])
def test_rejects_non_list_payloads(payload) -> None:
    printers, error = _parse_printers(payload)
    assert printers == []
    assert error == "slicer_bad_payload"


def test_caps_the_number_of_printers() -> None:
    """A hostile or broken slicer must not be able to flood the config entries."""
    printers, error = _parse_printers([GOOD | {"serial": f"S{i:015d}"} for i in range(500)])
    assert error == ""
    assert len(printers) == SLICER_MAX_PRINTERS


def test_truncates_oversized_fields() -> None:
    printers, _ = _parse_printers([{**GOOD, "name": "N" * 5000}])
    assert len(printers[0]["name"]) == SLICER_MAX_FIELD_LEN


def test_strips_whitespace() -> None:
    printers, _ = _parse_printers([{k: f"  {v}  " for k, v in GOOD.items()}])
    assert printers[0] == GOOD
