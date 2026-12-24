"""Tests for cache helpers."""

import asyncio
import json
import os
from unittest.mock import MagicMock, Mock, patch

import pytest
from redis.exceptions import RedisError

from fia_api.core.cache import (
    _create_client,
    cache_get,
    cache_get_json,
    cache_set_json,
    get_live_data_processor_state,
    get_valkey_client,
    hash_key,
    log_stream_generator,
)

TTL_SECONDS = 30


def test_cache_get_json_returns_none_when_no_client():
    with patch("fia_api.core.cache.get_valkey_client", return_value=None) as mock_client:
        assert cache_get_json("key") is None
        mock_client.assert_called_once_with()


def test_cache_get_returns_none_when_no_client():
    with patch("fia_api.core.cache.get_valkey_client", return_value=None) as mock_client:
        assert cache_get("key") is None
        mock_client.assert_called_once_with()


def test_cache_get_returns_payload():
    mock_client = Mock()
    mock_client.get.return_value = "some_string_value"
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get("key") == "some_string_value"
        mock_client.get.assert_called_once_with("key")


def test_cache_get_redis_error():
    mock_client = Mock()
    mock_client.get.side_effect = RedisError("boom")
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get("key") is None


def test_cache_get_json_returns_parsed_payload():
    mock_client = Mock()
    mock_client.get.return_value = '{"answer": 42}'
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get_json("key") == {"answer": 42}
        mock_client.get.assert_called_once_with("key")


def test_cache_get_json_returns_none_for_bad_json():
    mock_client = Mock()
    mock_client.get.return_value = "not-json"
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get_json("key") is None


def test_cache_set_json_sets_payload_with_ttl():
    mock_client = Mock()
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        cache_set_json("key", {"answer": 42}, TTL_SECONDS)
        mock_client.setex.assert_called_once()
        args = mock_client.setex.call_args[0]
        assert args[0] == "key"
        assert args[1] == TTL_SECONDS
        assert json.loads(args[2]) == {"answer": 42}


def test_cache_set_json_noop_for_bad_payload():
    mock_client = Mock()
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        cache_set_json("key", object(), TTL_SECONDS)
        mock_client.setex.assert_not_called()


def test_cache_set_json_noop_for_non_positive_ttl():
    with patch("fia_api.core.cache.get_valkey_client") as mock_client:
        cache_set_json("key", {"answer": 42}, 0)
        mock_client.assert_not_called()


def test_create_client_with_url():
    with (
        patch.dict(os.environ, {"VALKEY_URL": "redis://localhost"}, clear=True),
        patch("fia_api.core.cache.Redis.from_url") as mock_from_url,
    ):
        _create_client()
        mock_from_url.assert_called_once()


def test_create_client_uses_default_url():
    with (
        patch.dict(os.environ, {}, clear=True),
        patch("fia_api.core.cache.Redis.from_url") as mock_from_url,
    ):
        _create_client()
        mock_from_url.assert_called_once()
        args = mock_from_url.call_args[0]
        assert args[0] == "redis://valkey.valkey.svc.cluster.local:6379/0"


def test_create_client_no_host():
    with (
        patch.dict(os.environ, {}, clear=True),
        patch("fia_api.core.cache.Redis.from_url") as mock_from_url,
    ):
        _create_client()
        mock_from_url.assert_called_once()


def test_get_valkey_client_disabled():
    with patch("fia_api.core.cache._valkey_state") as mock_state_func:
        mock_state = Mock()
        mock_state.disabled = True
        mock_state_func.return_value = mock_state
        assert get_valkey_client() is None


def test_get_valkey_client_creation_error():
    with patch("fia_api.core.cache._valkey_state") as mock_state_func:
        mock_state = Mock()
        mock_state.disabled = False
        mock_state.client = None
        mock_state_func.return_value = mock_state

        with patch("fia_api.core.cache._create_client", side_effect=RedisError("boom")):
            assert get_valkey_client() is None
            assert mock_state.disabled is True


def test_cache_get_json_redis_error():
    mock_client = Mock()
    mock_client.get.side_effect = RedisError("boom")
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get_json("key") is None


def test_cache_get_json_bytes():
    mock_client = Mock()
    mock_client.get.return_value = b'{"answer": 42}'
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get_json("key") == {"answer": 42}


def test_cache_get_json_unknown_type():
    mock_client = Mock()
    mock_client.get.return_value = 123  # Not bytes or str
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get_json("key") is None


def test_cache_set_json_client_none():
    with patch("fia_api.core.cache.get_valkey_client", return_value=None):
        cache_set_json("key", {}, TTL_SECONDS)
        # Should just return without error


def test_cache_set_json_redis_error():
    mock_client = Mock()
    mock_client.setex.side_effect = RedisError("boom")
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        cache_set_json("key", {}, TTL_SECONDS)
        # Should check if cache got disabled
        # We can mock _disable_cache to verify it IS called

    with (
        patch("fia_api.core.cache.get_valkey_client", return_value=mock_client),
        patch("fia_api.core.cache._disable_cache") as mock_disable,
    ):
        cache_set_json("key", {}, TTL_SECONDS)
        mock_disable.assert_called_once()


def test_get_valkey_client_returns_existing_client():
    with patch("fia_api.core.cache._valkey_state") as mock_state_func:
        mock_state = Mock()
        mock_state.disabled = False
        existing_client = Mock()
        mock_state.client = existing_client
        mock_state_func.return_value = mock_state

        assert get_valkey_client() is existing_client
        # Should NOT call _create_client
        with patch("fia_api.core.cache._create_client") as mock_create:
            get_valkey_client()
            mock_create.assert_not_called()


def test_cache_get_json_returns_none_if_raw_is_none():
    mock_client = Mock()
    mock_client.get.return_value = None
    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_client):
        assert cache_get_json("key") is None


def test_hash_key_returns_sha256_hex():
    assert hash_key("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


@pytest.mark.asyncio
async def test_log_stream_generator_yields_data():
    """
    Tests that the generator properly yields SSE formatted JSON data.
    """
    mock_valkey_client = MagicMock()

    # Simulate a response from xread
    mock_data = {"msg": "Test log", "level": "INFO"}
    stream_id = "1620000000-0"

    mock_valkey_client.xread.return_value = [["test_instrument_live_data_processor_logs", [(stream_id, mock_data)]]]

    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_valkey_client):
        gen = log_stream_generator("test_instrument")

        # Manually get the next yielded value
        result = await anext(gen)

        expected_dict = {"msg": "Test log", "level": "INFO", "valkey_id": stream_id}
        expected_json = json.dumps(expected_dict)

        expected_sse = f"id: {stream_id}\ndata: {expected_json}\n\n"

        assert result == expected_sse

        # Safely shut down the infinite generator
        await gen.aclose()


@pytest.mark.asyncio
async def test_log_stream_generator_keepalive():
    """
    Tests that the generator yields a keep-alive ping when no data is returned.
    """
    mock_valkey_client = MagicMock()

    # Simulate an empty response from xread (block timeout reached)
    mock_valkey_client.xread.return_value = []

    with patch("fia_api.core.cache.get_valkey_client", return_value=mock_valkey_client):
        gen = log_stream_generator("test_instrument")

        # Step through once
        result = await anext(gen)

        # Verify keep-alive format
        assert result == ": keep-alive\n\n"

        # Safely shut down
        await gen.aclose()


@pytest.mark.asyncio
async def test_log_stream_generator_valkey_error():
    """
    Tests the exception handling block when Valkey raises an error.
    """
    mock_valkey_client = MagicMock()

    # Force xread to raise a standard exception
    error_message = "Connection refused"
    mock_valkey_client.xread.side_effect = Exception(error_message)

    with (
        patch("fia_api.core.cache.get_valkey_client", return_value=mock_valkey_client),
        patch("fia_api.core.cache.logger.error") as mock_logger,
    ):
        gen = log_stream_generator("test_instrument")

        result = await anext(gen)

        expected_payload = json.dumps({"error": error_message})
        assert result == f"data: {expected_payload}\n\n"

        mock_logger.assert_called_once()
        assert "Error reading from Valkey stream" in mock_logger.call_args[0][0]

        await gen.aclose()


@pytest.mark.asyncio
async def test_log_stream_generator_disconnect():
    """
    Simulates a FastAPI client disconnect by raising asyncio.CancelledError
    where the generator awaits the thread.
    """
    mock_valkey_client = MagicMock()

    with (
        patch("fia_api.core.cache.get_valkey_client", return_value=mock_valkey_client),
        patch("asyncio.to_thread", side_effect=asyncio.CancelledError("Client disconnected")),
    ):
        gen = log_stream_generator("test_instrument")

        with pytest.raises(asyncio.CancelledError):
            await anext(gen)


@pytest.mark.asyncio
async def test_log_stream_generator_no_client():
    """
    Tests that RuntimeError is raised when Valkey client is not available.
    """
    with patch("fia_api.core.cache.get_valkey_client", return_value=None):
        gen = log_stream_generator("test_instrument")

        with pytest.raises(RuntimeError, match="Valkey client is not available"):
            await anext(gen)


def test_get_live_data_processor_state_reads_uppercased_key():
    expected = {"state": "idle", "instrument": "MERLIN"}
    with patch("fia_api.core.cache.cache_get_json", return_value=expected) as mock_get_json:
        assert get_live_data_processor_state("merlin") == expected
        mock_get_json.assert_called_once_with("instrument:MERLIN:processor_state")


def test_get_live_data_processor_state_returns_none_for_non_dict():
    with patch("fia_api.core.cache.cache_get_json", return_value=["not", "a", "dict"]):
        assert get_live_data_processor_state("MERLIN") is None


def test_get_live_data_processor_state_returns_none_when_missing():
    with patch("fia_api.core.cache.cache_get_json", return_value=None):
        assert get_live_data_processor_state("MERLIN") is None
