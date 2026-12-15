"""Tests for authentication, session cookies, credential rotation, and secret masking."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.auth import create_session_token, hash_password, verify_password, verify_session_token
from backend.config import ConfigManager, mask_config


def test_password_hashing_and_session_tokens() -> None:
    h = hash_password("ImmichSlim")
    assert verify_password("ImmichSlim", h) is True
    assert verify_password("wrong", h) is False

    token = create_session_token("ImmichSlim", "my-secret", ttl_hours=1)
    payload = verify_session_token(token, "my-secret")
    assert payload is not None
    assert payload["sub"] == "ImmichSlim"
    assert verify_session_token(token, "wrong-secret") is None


def test_auth_masks_hash_and_secret(tmp_path: Path) -> None:
    mgr = ConfigManager(tmp_path / "config.yaml")
    cfg = mgr.load()
    assert cfg.auth.username == "ImmichSlim"
    assert verify_password("ImmichSlim", cfg.auth.password_hash) is True
    assert cfg.auth.session_secret != ""

    masked = mask_config(cfg)
    assert masked["auth"]["password_hash"] == "••••"
    assert masked["auth"]["session_secret"] == "••••"


def test_login_logout_change_credentials_and_ws_guard(isolated_env: Path) -> None:
    import backend.main as main_mod

    main_mod.runtime = None
    with TestClient(main_mod.app) as client:
        st = client.get("/api/auth/status").json()
        assert st["auth_enabled"] is True
        assert st["authenticated"] is False

        # Protected REST endpoint rejects unauthenticated requests
        assert client.get("/api/config").status_code == 401

        # Wrong password rejected
        assert (
            client.post("/api/auth/login", json={"username": "ImmichSlim", "password": "bad"}).status_code
            == 401
        )

        # Default login succeeds
        res = client.post("/api/auth/login", json={"username": "ImmichSlim", "password": "ImmichSlim"})
        assert res.status_code == 200
        assert res.json()["username"] == "ImmichSlim"
        assert res.json()["is_default_password"] is True

        # Authenticated config & WebSocket work
        cfg_resp = client.get("/api/config")
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["config"]["auth"]["password_hash"] == "••••"

        with client.websocket_connect("/ws/events") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "state"

        # Change username & password
        chg = client.post(
            "/api/auth/change-credentials",
            json={
                "current_password": "ImmichSlim",
                "new_username": "admin",
                "new_password": "NewStrongPassword!99",
            },
        )
        assert chg.status_code == 200
        assert chg.json()["username"] == "admin"
        assert chg.json()["is_default_password"] is False

        # Logout clears session
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/config").status_code == 401

        # Old credentials fail, new credentials succeed
        assert (
            client.post("/api/auth/login", json={"username": "ImmichSlim", "password": "ImmichSlim"}).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login", json={"username": "admin", "password": "NewStrongPassword!99"}
            ).status_code
            == 200
        )
    main_mod.runtime = None
