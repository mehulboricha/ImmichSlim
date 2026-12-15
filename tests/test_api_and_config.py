"""Tests for config secret masking, schedule generator, and FastAPI endpoints."""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import (
    ConfigManager,
    ExternalSourceConfig,
    ImmichUserConfig,
    RootConfig,
    mask_config,
)
from backend.scheduler import generate_schedule_snippets


def test_secret_masking_and_preservation(tmp_path: Path) -> None:
    mgr = ConfigManager(tmp_path / "config.yaml")
    cfg = RootConfig(
        immich_users=[
            ImmichUserConfig(id="u1", name="Alice", server_url="http://localhost:2283", api_key="supersecretapikey1234")
        ],
        external_sources=[
            ExternalSourceConfig(
                id="e1",
                name="NAS",
                source_type="smb",
                smb_host="10.0.0.5",
                smb_share="photos",
                smb_password="smb_secret_password",
            )
        ],
    )
    mgr.save(cfg)

    masked = mask_config(mgr.get())
    assert masked["immich_users"][0]["api_key"] == "••••1234"
    assert masked["external_sources"][0]["smb_password"] == "••••word"

    # Saving back the masked payload must NOT overwrite the real secrets
    incoming = RootConfig.model_validate(masked)
    saved = mgr.save(incoming)
    assert saved.immich_users[0].api_key == "supersecretapikey1234"
    assert saved.external_sources[0].smb_password == "smb_secret_password"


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
