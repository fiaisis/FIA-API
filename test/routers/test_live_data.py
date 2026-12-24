"""Unit tests for live-data router endpoints."""

from unittest.mock import MagicMock, patch

import pytest

from fia_api.core.responses import LiveDataProcessorStateResponse
from fia_api.routers.live_data import get_live_data_processor_status


@pytest.mark.asyncio
async def test_get_live_data_processor_status_returns_validated_model():
    payload = {
        "state": "real_time",
        "instrument": "MERLIN",
        "run_name": "MERLIN00075560",
        "run_title": "Sample Run",
        "run_start_timestamp": "2026-11-26 09:54:39",
        "run_start_time_ms": 1795686879000,
        "updated_at": "2026-11-26T10:15:02+00:00",
        "lag_seconds": 0.4,
        "event_count": 1245000,
        "last_reduction_at": "2026-11-26T10:15:00+00:00",
        "detail": None,
    }
    with patch("fia_api.routers.live_data.get_live_data_processor_state", return_value=payload) as mock_get:
        result = await get_live_data_processor_status(MagicMock(), "merlin")

    assert result == LiveDataProcessorStateResponse(**payload)
    mock_get.assert_called_once_with("merlin")


@pytest.mark.asyncio
async def test_get_live_data_processor_status_returns_none_when_missing():
    with patch("fia_api.routers.live_data.get_live_data_processor_state", return_value=None):
        result = await get_live_data_processor_status(MagicMock(), "MERLIN")

    assert result is None


@pytest.mark.asyncio
async def test_get_live_data_processor_status_returns_none_when_invalid():
    with patch("fia_api.routers.live_data.get_live_data_processor_state", return_value={"bad": "payload"}):
        result = await get_live_data_processor_status(MagicMock(), "MERLIN")

    assert result is None
