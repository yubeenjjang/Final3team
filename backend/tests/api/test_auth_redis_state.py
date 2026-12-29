from secrets import token_hex
from unittest.mock import Mock

import pytest
from redis import Redis
from redis.exceptions import ConnectionError, TimeoutError

from api.auth import state


@pytest.fixture
def redis_client(monkeypatch):
    client = Mock(spec=Redis)
    monkeypatch.setattr(Redis, "from_url", Mock(return_value=client))
    return client


@pytest.fixture
def redis_auth(monkeypatch, redis_client):
    monkeypatch.setenv("REDIS_URL", "redis://localhost/0")
    auth = state._configured_auth_state()
    monkeypatch.setattr(state, "_auth_state", auth)
    return auth


def test_revocation_survives_new_state_until_remaining_ttl(redis_auth, redis_client, monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(state, "monotonic", clock)
    deadlines = {}

    def set_expiry(key, _value, *, ex):
        deadlines[key] = clock() + ex

    redis_client.set.side_effect = set_expiry
    redis_client.exists.side_effect = lambda key: deadlines.get(key, 0) > clock()
    redis_auth.revoke("token-id", 9)
    redis_client.set.assert_called_once_with("revoked:token-id", 1, ex=9)

    clock.return_value = 108.0
    restarted = state._configured_auth_state()
    assert restarted.is_revoked("token-id")
    clock.return_value = 109.0
    assert not restarted.is_revoked("token-id")
    assert not redis_auth.is_revoked("token-id")
    assert Redis.from_url.call_count == 2


def test_redis_write_failure_keeps_memory_revocation(redis_auth, redis_client):
    redis_client.set.side_effect = ConnectionError("raw Redis error")
    with pytest.raises(state.AuthStateUnavailable) as error:
        redis_auth.revoke("token-id", 9)
    assert not str(error.value)
    assert error.value.__suppress_context__
    assert redis_auth.is_revoked("token-id")
    redis_client.exists.assert_not_called()


def test_redis_read_failure_does_not_affect_login_or_refresh(redis_auth, redis_client, monkeypatch):
    monkeypatch.setenv("JWT_SECRET", token_hex(32))
    redis_client.exists.side_effect = TimeoutError("raw Redis error")
    with pytest.raises(state.AuthStateUnavailable):
        redis_auth.is_revoked("other-token")

    state.enforce_login_limit("127.0.0.1")
    with state.refresh_lock("refresh-id"):
        pass
    with state.refresh_lock("refresh-id"):
        pass

    redis_client.exists.assert_called_once_with("revoked:other-token")
    redis_client.set.assert_not_called()
    Redis.from_url.assert_called_once()


def test_no_redis_url_uses_memory(monkeypatch, redis_client):
    monkeypatch.delenv("REDIS_URL", raising=False)
    auth = state._configured_auth_state()
    auth.revoke("token-id", 9)
    assert auth.is_revoked("token-id")
    assert not state._configured_auth_state().is_revoked("token-id")
    Redis.from_url.assert_not_called()
