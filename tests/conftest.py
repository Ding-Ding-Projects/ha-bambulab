"""Test fixtures for the bambu_lab fork's unattended-add path."""

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/bambu_lab during tests."""
    yield
