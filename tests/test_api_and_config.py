"""Tests for config secret masking, schedule generator, and FastAPI endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import (
    ConfigManager,
    ExternalSourceConfig,
    ImmichInstanceConfig,
    ImmichUserConfig,
    LoadGuardConfig,
    RootConfig,
    mask_config,
)
from backend.scheduler import generate_schedule_snippets


def test_secret_masking_and_preservation(tmp_path: Path) -> None:
    mgr = ConfigManager(tmp_path / "config.yaml")
    cfg = RootConfig(
        immich_instances=[
            ImmichInstanceConfig(
                id="inst-1",
                name="Home Pi",
                server_url="http://localhost:2283",
                load_guard=LoadGuardConfig(ssh_password="ssh_secret_pw"),
                users=[
                    ImmichUserConfig(
                        id="u1",
                        name="Alice",
                        user_type="admin",
                        api_key="supersecretapikey1234",
                    )
                ],
            )
        ],
        external_sources=[
            ExternalSourceConfig(
                id="e1",
                name="NAS",
                source_type="smb",
                smb_host="10.0.0.5",
                smb_share="photos",
                smb_password="smb_secret_password",
                immich_instance_id="inst-1",
                load_guard=LoadGuardConfig(ssh_password="ext_lg_secret_pw"),
            )
        ],
    )
    mgr.save(cfg)

    masked = mask_config(mgr.get())
    assert masked["immich_instances"][0]["users"][0]["api_key"] == "••••1234"
    assert masked["immich_instances"][0]["load_guard"]["ssh_password"] == "••••t_pw"
    assert masked["external_sources"][0]["smb_password"] == "••••word"
    assert masked["external_sources"][0]["load_guard"]["ssh_password"] == "••••t_pw"

    # Saving back the masked payload must NOT overwrite the real secrets
    incoming = RootConfig.model_validate(masked)
    saved = mgr.save(incoming)
    assert saved.immich_instances[0].users[0].api_key == "supersecretapikey1234"
    assert saved.immich_instances[0].load_guard.ssh_password == "ssh_secret_pw"
    assert saved.external_sources[0].smb_password == "smb_secret_password"
    assert saved.external_sources[0].load_guard.ssh_password == "ext_lg_secret_pw"


def test_legacy_immich_users_migration_to_instances() -> None:
    legacy = {
        "load_guard": {"enabled": True, "http_url": "http://10.0.0.2:9095/load", "max_load_threshold": 6.5},
        "immich_users": [
            {"id": "u1", "name": "Alice", "server_url": "http://10.0.0.2:2283/", "api_key": "adm", "is_admin": True},
            {"id": "u2", "name": "Guest", "server_url": "http://10.0.0.2:2283", "api_key": "std", "is_admin": False},
        ],
    }
    cfg = RootConfig.model_validate(legacy)
    assert len(cfg.immich_instances) == 1
    inst = cfg.immich_instances[0]
    assert inst.server_url == "http://10.0.0.2:2283"
    assert inst.load_guard.http_url == "http://10.0.0.2:9095/load"
    assert inst.load_guard.max_load_threshold == 6.5
    assert [u.user_type for u in inst.users] == ["admin", "standard"]
    assert inst.users[0].server_url == "http://10.0.0.2:2283"


def test_schedule_generator() -> None:
    out = generate_schedule_snippets(mode="internal", profile_id="immichslim_default", hour=3, minute=15, dry_run=True)
    assert "<integer>3</integer>" in out["launchd_plist"]
    assert "<integer>15</integer>" in out["launchd_plist"]
    assert "--dry-run" in out["cron_line"]


def test_fastapi_core_endpoints(isolated_env: Path) -> None:
    import backend.main as main_mod

    main_mod.runtime = None  # Reset runtime to use isolated_env config
    with TestClient(main_mod.app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        # Protected endpoints require authentication
        assert client.post("/api/temp/clean").status_code == 401

        # Authenticate with default credentials ImmichSlim / ImmichSlim
        r_login = client.post("/api/auth/login", json={"username": "ImmichSlim", "password": "ImmichSlim"})
        assert r_login.status_code == 200

        r_prev = client.post(
            "/api/profiles/preview-filename",
            json={"filename": "IMG_1234.mov", "media_type": "video", "profile_id": "immichslim_default"},
        )
        assert r_prev.status_code == 200
        assert r_prev.json()["output_filename"] == "IMG_1234_h265.mp4"

        r_clean = client.post("/api/temp/clean")
        assert r_clean.status_code == 200
        assert r_clean.json()["stats"]["bytes_used"] == 0
    main_mod.runtime = None
