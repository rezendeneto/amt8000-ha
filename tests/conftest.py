"""Test configuration."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    yield


@pytest.fixture(autouse=True)
def allow_localhost(socket_enabled):
    """The fake panel listens on 127.0.0.1."""
    yield
