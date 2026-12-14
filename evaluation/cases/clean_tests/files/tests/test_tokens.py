import time

import jwt
import pytest
from app.auth import decode_token, issue_token

TEST_SECRET = "test-only-secret-not-used-anywhere"
FAKE_API_KEY = "sk_test_00000000000000000000"


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", TEST_SECRET)
    monkeypatch.setenv("PAYMENTS_API_KEY", FAKE_API_KEY)


def test_round_trip():
    token = issue_token(user_id=42)
    assert decode_token(token)["sub"] == 42


def test_expired_token_is_rejected():
    expired = jwt.encode({"sub": 1, "exp": int(time.time()) - 10}, TEST_SECRET, algorithm="HS256")
    assert decode_token(expired) is None


def test_token_signed_with_another_key_is_rejected():
    forged = jwt.encode({"sub": 1}, "some-other-key", algorithm="HS256")
    assert decode_token(forged) is None


@pytest.mark.parametrize("bad", ["", "not-a-token", "a.b.c"])
def test_garbage_is_rejected(bad):
    assert decode_token(bad) is None
