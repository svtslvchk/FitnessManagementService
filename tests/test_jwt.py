from time import time
from uuid import uuid4

import jwt
import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core.jwt import create_access_token, decode_access_token
from app.exceptions.auth import InvalidTokenError


def valid_payload():
    issued_at = int(time())
    return {
        "sub": str(uuid4()),
        "iat": issued_at,
        "exp": issued_at + 1800,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "token_type": "access",
    }


def signed_token(payload, algorithm="HS256", key=None):
    return jwt.encode(payload, key or settings.jwt_secret_key, algorithm=algorithm)


def test_access_token_contains_required_claims_and_round_trips():
    user_id = uuid4()
    token = create_access_token(user_id)
    payload = decode_access_token(token)
    assert payload.sub == user_id
    assert isinstance(payload.iat, int)
    assert isinstance(payload.exp, int)
    assert payload.exp - payload.iat == settings.jwt_access_token_expire_minutes * 60
    assert payload.iss == settings.jwt_issuer
    assert payload.aud == settings.jwt_audience
    assert payload.token_type == "access"
    assert "role" not in jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=["HS256"],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
    )


@pytest.mark.parametrize("missing", ("sub", "iat", "exp", "iss", "aud", "token_type"))
def test_missing_claim_is_rejected(missing):
    payload = valid_payload()
    del payload[missing]
    with pytest.raises(InvalidTokenError):
        decode_access_token(signed_token(payload))


@pytest.mark.parametrize(
    ("claim", "value"),
    (
        ("exp", 1),
        ("iat", int(time()) + 3600),
        ("iss", "wrong-issuer"),
        ("aud", "wrong-audience"),
        ("token_type", "refresh"),
        ("sub", "not-a-uuid"),
        ("iat", "123"),
    ),
)
def test_invalid_claim_is_rejected(claim, value):
    payload = valid_payload()
    payload[claim] = value
    with pytest.raises(InvalidTokenError):
        decode_access_token(signed_token(payload))


def test_tampered_signature_and_wrong_algorithm_are_rejected():
    token = signed_token(valid_payload())
    parts = token.split(".")
    parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
    with pytest.raises(InvalidTokenError):
        decode_access_token(".".join(parts))
    with pytest.raises(InvalidTokenError):
        decode_access_token(signed_token(valid_payload(), algorithm="HS384"))
    with pytest.raises(InvalidTokenError):
        decode_access_token(jwt.encode(valid_payload(), None, algorithm="none"))


def test_invalid_jwt_configuration_is_rejected(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_password="unused")
    with pytest.raises(ValidationError):
        Settings(db_password="unused", jwt_secret_key="too-short")
    with pytest.raises(ValidationError):
        Settings(
            db_password="unused",
            jwt_secret_key=settings.jwt_secret_key,
            jwt_algorithm="HS384",
        )
    with pytest.raises(ValidationError):
        Settings(
            db_password="unused",
            jwt_secret_key=settings.jwt_secret_key,
            jwt_access_token_expire_minutes=0,
        )
