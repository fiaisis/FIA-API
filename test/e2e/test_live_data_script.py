"""
e2e for live data script fetching/editing
"""

import asyncio
import json
from contextlib import aclosing
from http import HTTPStatus
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from starlette.testclient import TestClient

from fia_api.core.cache import get_valkey_client, log_stream_generator
from fia_api.fia_api import app

from .constants import API_KEY_HEADER, STAFF_HEADER, USER_HEADER

client = TestClient(app)


@patch("fia_api.core.auth.tokens.requests.post")
def test_live_data_script_updating_and_fetching(mock_post, faker):
    mock_post.return_value.status_code = HTTPStatus.OK
    script_line_1 = faker.text()
    script_line_2 = faker.text()
    expected_script = f"{script_line_1}\n{script_line_2}\n"
    endpoint = "/live-data/test/script"
    original_script = client.get(endpoint).json()
    try:
        update = client.put(endpoint, json={"value": expected_script}, headers=STAFF_HEADER)
        assert update.status_code == HTTPStatus.OK
        response = client.get(endpoint)
        assert response.status_code == HTTPStatus.OK
        assert response.json() == expected_script
    finally:
        client.put(endpoint, json={"value": original_script}, headers=STAFF_HEADER)


@patch("fia_api.core.auth.tokens.requests.post")
def test_live_data_script_updating_bad_creds(mock_post):
    mock_post.return_value.status_code = HTTPStatus.OK
    response = client.put("/live-data/test/script", json={"value": "print('hello world')"}, headers=USER_HEADER)
    assert response.status_code == HTTPStatus.FORBIDDEN


def test_stream_logs_unauthorized():
    response = client.get("/live-data/test/logs")
    assert response.status_code == HTTPStatus.UNAUTHORIZED


def test_live_data_instruments_unauthorized():
    response = client.get("/live-data/instruments")
    assert response.status_code == HTTPStatus.UNAUTHORIZED


def test_live_data_processor_status_unauthorized():
    response = client.get("/live-data/MERLIN/status")
    assert response.status_code == HTTPStatus.UNAUTHORIZED


@patch("fia_api.routers.live_data.get_live_data_processor_state")
def test_live_data_processor_status_returns_state(mock_get_state):
    expected = {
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
    mock_get_state.return_value = expected

    response = client.get("/live-data/merlin/status", headers=API_KEY_HEADER)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == expected
    mock_get_state.assert_called_once_with("merlin")


@patch("fia_api.routers.live_data.get_live_data_processor_state", return_value=None)
def test_live_data_processor_status_returns_null_when_missing(mock_get_state):
    response = client.get("/live-data/MERLIN/status", headers=API_KEY_HEADER)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is None
    mock_get_state.assert_called_once_with("MERLIN")


@patch("fia_api.routers.live_data.get_live_data_processor_state", return_value={"unexpected": "shape"})
def test_live_data_processor_status_returns_null_when_malformed(mock_get_state):
    response = client.get("/live-data/MERLIN/status", headers=API_KEY_HEADER)

    assert response.status_code == HTTPStatus.OK
    assert response.json() is None
    mock_get_state.assert_called_once_with("MERLIN")


@pytest.mark.parametrize("resume", [False, True])
def test_stream_logs_success(resume):
    """
    Test streaming logs using the real Valkey instance in CI,
    but forcefully stopping the loop to prevent TestClient hangs.
    """
    real_valkey_client = get_valkey_client()
    instrument = uuid4().hex
    stream_key = f"{instrument}_live_data_processor_logs"

    params = {}
    if resume:
        previous_id = real_valkey_client.xadd(stream_key, {"msg": "Previous log", "level": "WARNING"})
        params["since"] = previous_id.decode() if isinstance(previous_id, bytes) else previous_id
    test_message = {"msg": "E2E integration test log", "level": "INFO"}
    expected_id = real_valkey_client.xadd(stream_key, test_message)

    async def read_first_event(instrument_name, since):
        async with aclosing(log_stream_generator(instrument_name, since)) as stream:
            yield await anext(stream)

    try:
        with (
            patch("fia_api.routers.live_data.log_stream_generator", read_first_event),
            client.stream("GET", f"/live-data/{instrument}/logs", headers=API_KEY_HEADER, params=params) as response,
        ):
            assert response.status_code == HTTPStatus.OK
            expected_id = expected_id.decode() if isinstance(expected_id, bytes) else expected_id
            events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
            assert events == [{**test_message, "valkey_id": expected_id}]
    finally:
        real_valkey_client.delete(stream_key)


@patch("fia_api.core.cache.get_valkey_client")  # Adjust path as needed
def test_stream_logs_valkey_error(mock_get_client):
    """
    Test that a Valkey exception is caught and yielded to the client safely.
    """
    mock_client = MagicMock()
    error_msg = "Simulated Valkey Connection Refused"

    mock_client.xread.side_effect = [Exception(error_msg), asyncio.CancelledError("Force kill test loop")]

    mock_get_client.return_value = mock_client

    instrument = "test"

    with client.stream("GET", f"/live-data/{instrument}/logs", headers=API_KEY_HEADER) as response:
        assert response.status_code == HTTPStatus.OK

        for line in response.iter_lines():
            if line and line.startswith("data: "):
                payload = json.loads(line[6:])

                assert "error" in payload
                assert payload["error"] == error_msg

                # Exit the stream reader
                break
