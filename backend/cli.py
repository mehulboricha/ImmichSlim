"""CLI entry point for ImmichSlim with --dry-run, mode selection, and lifecycle .temp cleanup."""

from __future__ import annotations

import argparse
import asyncio
import copy
import sys
from typing import Any

from backend.config import ConfigManager, ConversionProfile, resolve_conversion_age_days
from backend.database import Database
from backend.external_source import scan_external_candidates
from backend.immich_client import ImmichClient, classify_internal_candidates
from backend.load_guard import LoadGuard
from backend.media_engine import get_exiftool
from backend.pipeline import PipelineManager
from backend.preflight import check_preflight
from backend.scan_manager import ScanManager, ScanState
from backend.temp_manager import TempManager


async def _run_cli(args: argparse.Namespace) -> int:
    cfg_mgr = ConfigManager()
    cfg = cfg_mgr.load()
    temp_mgr = TempManager(cfg.app.temp_dir)
    # 1. Sweep ./.temp on CLI batch start
    temp_mgr.startup_sweep()

    if args.command == "preflight":
        info = check_preflight(temp_mgr.temp_dir)
        print(f"OS: {info['os']} ({info['arch']}) | Default Video: {info['default_video_encoder']} | Photo: {info['default_photo_engine']}")
        for c in info["checks"]:
            mark = "OK" if c["ok"] else ("FAIL" if c["required"] else "WARN")
            print(f"  [{mark}] {c['name']}: {c['detail']}")
        temp_mgr.shutdown_wipe()
        return 0 if info["healthy"] else 1

    db = Database(cfg.app.db_path)
    load_guard = LoadGuard(db=db)
    pipeline = PipelineManager(db, temp_mgr, load_guard)

    try:
        use_inst_profiles = args.profile is None
        fallback_profile = copy.deepcopy(cfg.get_profile(args.profile))

        def _prep_prof(p: ConversionProfile) -> ConversionProfile:
            out = copy.deepcopy(p)
            if args.live_age_mode:
                out.live_photo.age_mode = args.live_age_mode
            if args.live_custom_days is not None:
                out.live_photo.custom_age_days = args.live_custom_days
            return out

        profile = _prep_prof(fallback_profile)
        dry_run = bool(args.dry_run)

        scan_mgr = ScanManager(db=db)
        filter_state = ScanState(mode=args.mode)
        items: list[dict[str, Any]] = []
        if args.mode == "internal":
            for inst, u in cfg.iter_immich_users():
                if args.source and args.source != u.id and args.source != u.name and args.source != inst.id and args.source != inst.name:
                    continue
                eff_prof = _prep_prof(inst.get_effective_profile(cfg)) if use_inst_profiles else profile
                eff_age = resolve_conversion_age_days(cfg.performance.global_age_days, eff_prof, args.age_days)
                client = ImmichClient(u.server_url, u.api_key)
                assets = await client.search_internal_assets()
                raw_cands = classify_internal_candidates(assets, u, eff_age, eff_prof)
                items.extend(
                    scan_mgr._filter_resolved_candidates(
                        filter_state,
                        raw_cands,
                        "internal",
                        eff_prof,
                        cfg.performance.min_savings_percent,
                        include_previously_skipped=bool(getattr(args, "include_skipped", False)),
                    )
                )
        elif args.mode == "external":
            for src in cfg.external_sources:
                if not src.enabled:
                    continue
                if args.source and args.source != src.id and args.source != src.name:
                    continue
                eff_prof = _prep_prof(src.get_effective_profile(cfg)) if use_inst_profiles else profile
                eff_age = resolve_conversion_age_days(cfg.performance.global_age_days, eff_prof, args.age_days)
                raw_cands = scan_external_candidates(
                    src,
                    global_age_days=eff_age,
                    profile=eff_prof,
                    temp_dir=temp_mgr.temp_dir,
                    db=db,
                )
                items.extend(
                    scan_mgr._filter_resolved_candidates(
                        filter_state,
                        raw_cands,
                        "external",
                        eff_prof,
                        cfg.performance.min_savings_percent,
                        include_previously_skipped=bool(getattr(args, "include_skipped", False)),
                    )
                )

        if filter_state.skipped_history_count > 0:
            print(f"Filtered {filter_state.skipped_history_count} previously processed/skipped item(s)")

        if args.limit and args.limit > 0:
            items = items[: args.limit]

        print(
            f"ImmichSlim CLI | mode={args.mode} | profile={profile.name} | "
            f"candidates={len(items)} | dry_run={dry_run} | strip_live_only={args.strip_live_only}"
        )
        if not items:
            print("No eligible items found.")
            return 0

        await pipeline.start_batch(
            cfg=cfg,
            mode=args.mode,
            items=items,
            profile=profile,
            dry_run=dry_run,
            strip_live_only=args.strip_live_only,
            trigger_external_scan=args.trigger_scan,
            source_name=f"cli:{args.mode}",
            use_instance_profiles=use_inst_profiles,
        )
        if pipeline._current_task:
            await pipeline._current_task

        print(
            f"Finished | succeeded={pipeline.state.succeeded} "
            f"skipped={pipeline.state.skipped} failed={pipeline.state.failed} "
            f"saved_bytes={pipeline.state.bytes_saved}"
        )
        return 0 if pipeline.state.failed == 0 else 2
    finally:
        # 2. Wipe ./.temp on CLI completion / exit
        temp_mgr.shutdown_wipe()
        get_exiftool().shutdown()
        db.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="ImmichSlim CLI Optimizer & Archiver")
    p.add_argument("command", nargs="?", default="run", choices=["run", "preflight"])
    p.add_argument("--mode", choices=["internal", "external"], default="internal")
    p.add_argument("--profile", default=None, help="Conversion profile ID (default from config)")
    p.add_argument("--source", default=None, help="Optional user or external source ID/name filter")
    p.add_argument("--age-days", type=int, default=None, help="Override global age threshold in days")
    p.add_argument(
        "--live-age-mode",
        choices=["same_as_global", "immediate", "custom_days"],
        default=None,
        help="Override Live Photo age rule",
    )
    p.add_argument("--live-custom-days", type=int, default=None)
    p.add_argument("--strip-live-only", action="store_true", help="Only strip Live Photo .mov companions")
    p.add_argument("--trigger-scan", action="store_true", help="Trigger Immich external scan after batch")
    p.add_argument("--include-skipped", action="store_true", help="Include files previously skipped under same settings")
    p.add_argument("--limit", type=int, default=0, help="Limit number of items processed")
    p.add_argument("--dry-run", action="store_true", help="Simulate without modifying Immich or disk")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    sys.exit(main())
