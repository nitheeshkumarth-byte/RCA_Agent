import time
from types import SimpleNamespace

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from fastapi.testclient import TestClient

from backend.app import main
from backend.app.config import now, uid


def test_signed_identity_and_isolation(monkeypatch):
    with TestClient(main.app) as client:
        path = (
            "/api/incidents/"
            + client.post(
                "/api/incidents",
                json={
                    "host": "lab",
                    "service": "api",
                    "summary": "Write failure",
                    "severity": "high",
                    "timestamp": now(),
                    "event_id": uid(),
                    "fixture": "storage",
                },
            ).json()["id"]
        )
        assert client.get(path).json()["status"] == "review"
        private = generate_private_key(public_exponent=65537, key_size=2048)
        monkeypatch.setattr(main, "demo", False)
        monkeypatch.setenv("ISSUER", "https://issuer.invalid")
        monkeypatch.setenv("AUDIENCE", "console")
        monkeypatch.setattr(
            jwt,
            "PyJWKClient",
            lambda url: SimpleNamespace(
                get_signing_key_from_jwt=lambda value: SimpleNamespace(
                    key=private.public_key()
                )
            ),
        )

        def auth(tenant, role="observer", **override):
            claims = {
                "iss": "https://issuer.invalid",
                "aud": "console",
                "sub": "alice",
                "tenant_id": tenant,
                "exp": int(time.time()) + 300,
                "realm_access": {"roles": [role]},
            }
            claims.update(override)
            return {
                "Authorization": "Bearer "
                + jwt.encode(claims, private, algorithm="RS256")
            }

        assert client.get(path).status_code == 401
        assert client.get(path, headers=auth(main.local, exp=1)).status_code == 401
        assert (
            client.get(path, headers=auth(main.local, aud="other")).status_code == 401
        )
        assert client.get(path, headers=auth(main.local)).status_code == 200
        assert (
            client.post(path + "/cancel", headers=auth(main.local)).status_code == 403
        )
        for suffix in ["", "/package", "/archive", "/events"]:
            assert (
                client.get(
                    path + suffix, headers=auth(uid(), "administrator")
                ).status_code
                == 404
            )
        assert (
            client.get("/api/integrations", headers=auth(main.local)).status_code == 403
        )
        assert (
            client.post(
                path + "/cancel", headers=auth(main.local, "infrastructure-engineer")
            ).status_code
            == 200
        )
        assert (
            client.get(path, headers=auth(main.local)).json()["status"] == "cancelled"
        )
