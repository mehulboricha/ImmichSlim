"""Mode 2 External Library scanner & storage adapter (Direct SMB via smbprotocol + Native Volume)."""

from __future__ import annotations

import hashlib
import os
import platform
import posixpath
import shutil
import struct
import subprocess
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from backend.config import (
    PHOTO_EXTENSIONS,
    RAW_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ConversionProfile,
    ExternalSourceConfig,
    build_output_filename,
    resolve_live_photo_age_days,
)
from backend.media_engine import (
    evaluate_profile_skip_reason,
    extract_creation_datetime,
    get_exiftool,
    probe_video_duration,
)


@dataclass
class RemoteFileEntry:
    rel_path: str
    name: str
    size_bytes: int
    mtime: float
    parent_rel: str


class StorageBackend(Protocol):
    def test_connection(self) -> dict[str, Any]: ...
    def list_tree(self, rel_path: str = "", max_depth: int = 2) -> list[dict[str, Any]]: ...
    def walk_files(self, exclusions: list[str]) -> list[RemoteFileEntry]: ...
    def copy_to_temp(self, rel_path: str, local_dst: Path) -> None: ...
    def write_from_temp(self, local_src: Path, rel_path: str) -> None: ...
    def exists(self, rel_path: str) -> bool: ...
    def compute_sha1(self, rel_path: str) -> str: ...
    def move_to_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> str: ...
    def restore_from_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> str: ...
    def list_mirror_trash(self, trash_folder: str = "_ImmichSlim_Trash") -> list[dict[str, Any]]: ...
    def purge_mirror_trash(self, older_than_days: int | None = None, trash_folder: str = "_ImmichSlim_Trash") -> dict[str, Any]: ...
    def delete_from_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> None: ...
    def delete_file(self, rel_path: str) -> None: ...


def is_path_excluded(rel_path: str, exclusions: list[str]) -> bool:
    parts = [p.lower() for p in Path(rel_path).parts if p not in (".", "/", "")]
    excl_set = {e.strip().lower() for e in exclusions if e.strip()}
    return any(part in excl_set for part in parts)


class VolumeBackend:
    """Native mounted volume (/Volumes/... or local directory) backend."""

    def __init__(self, root_path: str | Path) -> None:
        self.root = Path(root_path).expanduser().resolve()

    def _resolve_rel(self, rel_path: str) -> Path:
        target = (self.root / rel_path).resolve()
        if target != self.root and self.root not in target.parents:
            raise ValueError(f"Path traversal blocked: {rel_path}")
        return target

    def test_connection(self) -> dict[str, Any]:
        if not self.root.exists() or not self.root.is_dir():
            raise FileNotFoundError(f"Mounted volume path does not exist: {self.root}")
        entries = list(self.root.iterdir())
        return {
            "ok": True,
            "source_type": "volume",
            "path": str(self.root),
            "top_entries": len(entries),
        }

    def list_tree(self, rel_path: str = "", max_depth: int = 2) -> list[dict[str, Any]]:
        base = self._resolve_rel(rel_path)
        if not base.exists():
            return []
        nodes: list[dict[str, Any]] = []
        for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            child_rel = str(entry.relative_to(self.root))
            children = self.list_tree(child_rel, max_depth - 1) if max_depth > 1 else []
            nodes.append({"name": entry.name, "rel_path": child_rel, "children": children})
        return nodes

    def walk_files(self, exclusions: list[str]) -> list[RemoteFileEntry]:
        files: list[RemoteFileEntry] = []
        if not self.root.exists():
            return files
        for dirpath, dirnames, filenames in os.walk(self.root):
            cur = Path(dirpath)
            rel_dir = "" if cur == self.root else str(cur.relative_to(self.root))
            # Prune excluded directories in-place so os.walk never enters them
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if not is_path_excluded(str(Path(rel_dir) / d) if rel_dir else d, exclusions)
                and not d.startswith("._")
            ]
            for fn in sorted(filenames):
                if fn.startswith("._") or fn == ".DS_Store":
                    continue
                rel_file = str(Path(rel_dir) / fn) if rel_dir else fn
                if is_path_excluded(rel_file, exclusions):
                    continue
                fp = cur / fn
                try:
                    st = fp.stat()
                    files.append(
                        RemoteFileEntry(
                            rel_path=rel_file,
                            name=fn,
                            size_bytes=st.st_size,
                            mtime=st.st_mtime,
                            parent_rel=rel_dir,
                        )
                    )
                except OSError:
                    continue
        return files

    def exists(self, rel_path: str) -> bool:
        return self._resolve_rel(rel_path).exists()

    def copy_to_temp(self, rel_path: str, local_dst: Path) -> None:
        src = self._resolve_rel(rel_path)
        shutil.copy2(src, local_dst)

    def compute_sha1(self, rel_path: str) -> str:
        src = self._resolve_rel(rel_path)
        h = hashlib.sha1()
        with src.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 256)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def write_from_temp(self, local_src: Path, rel_path: str) -> None:
        dst = self._resolve_rel(rel_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        expected_size = local_src.stat().st_size
        part = dst.with_name(f".{dst.name}.immichslim_part")
        try:
            shutil.copy2(local_src, part)
            if not part.exists() or part.stat().st_size != expected_size:
                raise OSError(f"Size mismatch writing {rel_path}: expected {expected_size}")
            os.replace(str(part), str(dst))
        except Exception:
            part.unlink(missing_ok=True)
            raise

    def move_to_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> str:
        src = self._resolve_rel(rel_path)
        trash_rel = str(Path(trash_folder) / rel_path)
        dst = self._resolve_rel(trash_rel)
        if dst.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            dst = dst.with_name(f"{dst.stem}.{stamp}{dst.suffix}")
            trash_rel = str(dst.relative_to(self.root))
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return trash_rel

    def restore_from_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> str:
        clean_rel = rel_path[len(trash_folder) + 1 :] if rel_path.startswith(f"{trash_folder}/") else rel_path
        src = self._resolve_rel(str(Path(trash_folder) / clean_rel))
        dst = self._resolve_rel(clean_rel)
        if dst.exists():
            raise FileExistsError(f"Restore destination already exists: {clean_rel}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return clean_rel

    def list_mirror_trash(self, trash_folder: str = "_ImmichSlim_Trash") -> list[dict[str, Any]]:
        trash_root = self._resolve_rel(trash_folder)
        if not trash_root.exists():
            return []
        now_ts = datetime.now(timezone.utc).timestamp()
        items: list[dict[str, Any]] = []
        for fp in sorted(trash_root.rglob("*")):
            if fp.is_file() and not fp.name.startswith("._"):
                st = fp.stat()
                rel_inside = str(fp.relative_to(trash_root))
                items.append(
                    {
                        "rel_path": rel_inside,
                        "name": fp.name,
                        "size_bytes": st.st_size,
                        "age_days": round(max(0.0, (now_ts - st.st_mtime) / 86400.0), 1),
                        "mtime": st.st_mtime,
                    }
                )
        return items

    def purge_mirror_trash(
        self,
        older_than_days: int | None = None,
        trash_folder: str = "_ImmichSlim_Trash",
    ) -> dict[str, Any]:
        trash_root = self._resolve_rel(trash_folder)
        if not trash_root.exists():
            return {"deleted_files": 0, "freed_bytes": 0}
        now_ts = datetime.now(timezone.utc).timestamp()
        deleted = 0
        freed = 0
        for fp in list(trash_root.rglob("*")):
            if fp.is_file():
                st = fp.stat()
                age_d = max(0.0, (now_ts - st.st_mtime) / 86400.0)
                if older_than_days is None or age_d >= older_than_days:
                    freed += st.st_size
                    fp.unlink(missing_ok=True)
                    deleted += 1
        return {"deleted_files": deleted, "freed_bytes": freed}

    def delete_from_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> None:
        clean_rel = rel_path[len(trash_folder) + 1 :] if rel_path.startswith(f"{trash_folder}/") else rel_path
        target = self._resolve_rel(str(Path(trash_folder) / clean_rel))
        target.unlink(missing_ok=True)

    def delete_file(self, rel_path: str) -> None:
        self._resolve_rel(rel_path).unlink(missing_ok=True)


def _clean_smb_host(host: str) -> str:
    h = host.strip()
    for prefix in ("smb://", "cifs://", "\\\\"):
        if h.lower().startswith(prefix):
            h = h[len(prefix) :]
    return h.strip("/\\").split("/")[0].split("\\")[0].strip()


# Cache last working (auth_protocol, require_signing) per (host, port, username)
_SMB_AUTH_LOCK = threading.Lock()
_SMB_AUTH_PREFS: dict[tuple[str, int, str], tuple[str, bool]] = {}


class SmbBackend:
    """Direct Samba / SMB share backend via smbprotocol."""

    def __init__(self, cfg: ExternalSourceConfig) -> None:
        self.cfg = cfg
        key = (_clean_smb_host(cfg.smb_host).lower(), int(cfg.smb_port or 445), cfg.smb_username or "")
        with _SMB_AUTH_LOCK:
            pref_proto, pref_signing = _SMB_AUTH_PREFS.get(key, ("negotiate", False))
        self._auth_protocol: str = pref_proto
        self._require_signing: bool = pref_signing

    def _unc(self, rel_path: str = "") -> str:
        clean_host = _clean_smb_host(self.cfg.smb_host)
        if not clean_host:
            raise ValueError("SMB host / address is required")
        clean_share = self.cfg.smb_share.strip().strip("/\\")
        if not clean_share:
            raise ValueError("SMB share name is required (use 'Browse Share' or enter a share name)")
        parts = [clean_host, clean_share]
        if self.cfg.smb_base_path:
            clean_base = self.cfg.smb_base_path.strip("/\\").replace("/", "\\")
            if clean_base:
                parts.append(clean_base)
        if rel_path:
            clean_rel = rel_path.strip("/\\").replace("/", "\\")
            if clean_rel:
                parts.append(clean_rel)
        return "\\\\" + "\\".join(p for p in parts if p)

    def _register(
        self,
        *,
        fresh: bool = False,
        auth_protocol: str | None = None,
        require_signing: bool | None = None,
        connection_cache: dict[str, Any] | None = None,
    ) -> Any:
        import smbclient

        proto = auth_protocol or self._auth_protocol
        signing = self._require_signing if require_signing is None else require_signing
        smbclient.ClientConfig(require_secure_negotiate=False)
        if fresh and connection_cache is None:
            smbclient.reset_connection_cache(fail_on_error=False)
        smbclient.register_session(
            _clean_smb_host(self.cfg.smb_host),
            username=self.cfg.smb_username or None,
            password=self.cfg.smb_password or None,
            port=self.cfg.smb_port,
            require_signing=signing,
            auth_protocol=proto,
            connection_cache=connection_cache,
        )
        return smbclient

    def _auth_candidates(self) -> list[tuple[str, bool]]:
        current = (self._auth_protocol, self._require_signing)
        defaults = [("negotiate", False), ("ntlm", False), ("negotiate", True), ("ntlm", True)]
        return [current] + [c for c in defaults if c != current]

    def _remember_auth(self, proto: str, signing: bool) -> None:
        self._auth_protocol = proto
        self._require_signing = signing
        key = (_clean_smb_host(self.cfg.smb_host).lower(), int(self.cfg.smb_port or 445), self.cfg.smb_username or "")
        with _SMB_AUTH_LOCK:
            _SMB_AUTH_PREFS[key] = (proto, signing)

    def _with_smb_retry(self, fn: Any, *, fresh: bool = False) -> Any:
        from smbprotocol.exceptions import (
            AccessDenied,
            NtStatus,
            SMBAuthenticationError,
            SMBOSError,
        )

        last_exc: Exception | None = None
        for proto, signing in self._auth_candidates():
            cache: dict[str, Any] | None = {} if fresh else None
            try:
                smbclient = self._register(
                    fresh=fresh,
                    auth_protocol=proto,
                    require_signing=signing,
                    connection_cache=cache,
                )
                result = fn(smbclient, cache)
                self._remember_auth(proto, signing)
                return result
            except SMBOSError as exc:
                if exc.ntstatus == NtStatus.STATUS_ACCESS_DENIED:
                    last_exc = exc
                    fresh = True
                    continue
                raise
            except (AccessDenied, SMBAuthenticationError) as exc:
                last_exc = exc
                fresh = True
                continue
            except Exception as exc:
                if "authenticated as a guest" in str(exc):
                    last_exc = exc
                    fresh = True
                    continue
                raise
            finally:
                if cache is not None:
                    import smbclient as _sc

                    _sc.reset_connection_cache(fail_on_error=False, connection_cache=cache)
        if last_exc is not None:
            raise last_exc
        return None

    def _scandir_compat(
        self,
        unc: str,
        *,
        fresh: bool = False,
        connection_cache: dict[str, Any] | None = None,
    ) -> list[Any]:
        from smbprotocol.exceptions import (
            AccessDenied,
            NtStatus,
            SMBAuthenticationError,
            SMBOSError,
        )
        from smbprotocol.open import DirectoryAccessMask

        min_dir_access = DirectoryAccessMask.FILE_LIST_DIRECTORY | DirectoryAccessMask.FILE_READ_ATTRIBUTES
        last_exc: Exception | None = None
        owns_cache = connection_cache is None
        for proto, signing in self._auth_candidates():
            cache: dict[str, Any] | None = (
                connection_cache if connection_cache is not None else ({} if fresh else None)
            )
            attempt_failed = False
            try:
                smbclient = self._register(
                    fresh=fresh and owns_cache,
                    auth_protocol=proto,
                    require_signing=signing,
                    connection_cache=cache,
                )
                try:
                    entries = list(smbclient.scandir(unc, connection_cache=cache))
                except (AccessDenied, SMBOSError) as dir_exc:
                    if isinstance(dir_exc, SMBOSError) and dir_exc.ntstatus != NtStatus.STATUS_ACCESS_DENIED:
                        raise
                    # Retry without FILE_READ_EA in case share/filesystem ACL denies extended attributes
                    entries = list(smbclient.scandir(unc, desired_access=min_dir_access, connection_cache=cache))
                self._remember_auth(proto, signing)
                return entries
            except SMBOSError as exc:
                if exc.ntstatus == NtStatus.STATUS_ACCESS_DENIED:
                    last_exc = exc
                    attempt_failed = True
                    fresh = True
                    continue
                attempt_failed = True
                raise
            except (AccessDenied, SMBAuthenticationError) as exc:
                last_exc = exc
                attempt_failed = True
                fresh = True
                continue
            except Exception as exc:
                if "authenticated as a guest" in str(exc):
                    last_exc = exc
                    attempt_failed = True
                    fresh = True
                    continue
                attempt_failed = True
                raise
            finally:
                # Never wipe a caller-supplied cache on success; only clean temporary internal caches or failed attempts
                if cache is not None and (owns_cache or attempt_failed):
                    import smbclient as _sc

                    _sc.reset_connection_cache(fail_on_error=False, connection_cache=cache)
        if last_exc is not None:
            if isinstance(last_exc, AccessDenied) or (
                isinstance(last_exc, SMBOSError) and last_exc.ntstatus == NtStatus.STATUS_ACCESS_DENIED
            ):
                share_hint = self.cfg.smb_share.strip().strip("/\\")
                mounted_hint = (
                    f" — or if this share is already mounted in Finder, switch Source Type to "
                    f'"Mounted Volume" and select /Volumes/{share_hint}'
                    if platform.system() == "Darwin" and share_hint
                    else ""
                )
                raise PermissionError(
                    f"SMB server denied access (STATUS_ACCESS_DENIED) to {unc}. "
                    f"Verify SMB username, password, and read/write permissions for this share{mounted_hint}."
                ) from last_exc
            raise last_exc
        return []

    def test_connection(self) -> dict[str, Any]:
        unc = self._unc()
        entries = self._scandir_compat(unc, fresh=True)
        return {
            "ok": True,
            "source_type": "smb",
            "host": self.cfg.smb_host,
            "share": self.cfg.smb_share,
            "top_entries": len(entries),
        }

    def list_tree(self, rel_path: str = "", max_depth: int = 2) -> list[dict[str, Any]]:
        import smbclient as _sc

        tree_cache: dict[str, Any] = {}

        def _build(cur_rel: str, depth: int) -> list[dict[str, Any]]:
            nodes: list[dict[str, Any]] = []
            for entry in sorted(
                self._scandir_compat(self._unc(cur_rel), connection_cache=tree_cache),
                key=lambda e: e.name.lower(),
            ):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                child_rel = posixpath.join(cur_rel, entry.name) if cur_rel else entry.name
                children = _build(child_rel, depth - 1) if depth > 1 else []
                nodes.append({"name": entry.name, "rel_path": child_rel, "children": children})
            return nodes

        try:
            return _build(rel_path, max_depth)
        finally:
            _sc.reset_connection_cache(fail_on_error=False, connection_cache=tree_cache)

    @staticmethod
    def _entry_size_and_mtime(entry: Any) -> tuple[int, float]:
        si = getattr(entry, "smb_info", None)
        if si is not None and getattr(si, "last_write_time", None) is not None:
            return int(getattr(si, "end_of_file", 0) or 0), float(si.last_write_time.timestamp())
        st = entry.stat()
        return int(st.st_size), float(st.st_mtime)

    def walk_files(self, exclusions: list[str]) -> list[RemoteFileEntry]:
        import smbclient as _sc

        files: list[RemoteFileEntry] = []
        walk_cache: dict[str, Any] = {}

        def _walk(rel_dir: str) -> None:
            for entry in sorted(
                self._scandir_compat(self._unc(rel_dir), connection_cache=walk_cache),
                key=lambda e: e.name.lower(),
            ):
                if entry.name.startswith("._") or entry.name == ".DS_Store":
                    continue
                child_rel = posixpath.join(rel_dir, entry.name) if rel_dir else entry.name
                if is_path_excluded(child_rel, exclusions):
                    continue
                if entry.is_dir():
                    _walk(child_rel)
                else:
                    try:
                        size_bytes, mtime = self._entry_size_and_mtime(entry)
                    except OSError:
                        continue
                    files.append(
                        RemoteFileEntry(
                            rel_path=child_rel,
                            name=entry.name,
                            size_bytes=size_bytes,
                            mtime=mtime,
                            parent_rel=rel_dir,
                        )
                    )

        try:
            _walk("")
            return files
        finally:
            _sc.reset_connection_cache(fail_on_error=False, connection_cache=walk_cache)

    def exists(self, rel_path: str) -> bool:
        unc = self._unc(rel_path)
        try:
            self._with_smb_retry(lambda sc, c: sc.stat(unc, connection_cache=c))
            return True
        except Exception:
            return False

    def copy_to_temp(self, rel_path: str, local_dst: Path) -> None:
        unc = self._unc(rel_path)

        def _op(smbclient: Any, cache: dict[str, Any] | None) -> None:
            with (
                smbclient.open_file(unc, mode="rb", connection_cache=cache) as src_f,
                local_dst.open("wb") as dst_f,
            ):
                shutil.copyfileobj(src_f, dst_f, length=1024 * 256)

        self._with_smb_retry(_op)

    def compute_sha1(self, rel_path: str) -> str:
        unc = self._unc(rel_path)

        def _op(smbclient: Any, cache: dict[str, Any] | None) -> str:
            h = hashlib.sha1()
            with smbclient.open_file(unc, mode="rb", connection_cache=cache) as src_f:
                while True:
                    chunk = src_f.read(1024 * 256)
                    if not chunk:
                        break
                    h.update(chunk)
            return h.hexdigest()

        return str(self._with_smb_retry(_op))

    def write_from_temp(self, local_src: Path, rel_path: str) -> None:
        parent = posixpath.dirname(rel_path)
        base = posixpath.basename(rel_path)
        part_rel = posixpath.join(parent, f".{base}.immichslim_part") if parent else f".{base}.immichslim_part"
        expected_size = local_src.stat().st_size
        parent_unc = self._unc(parent) if parent else ""
        part_unc = self._unc(part_rel)
        dst_unc = self._unc(rel_path)

        def _op(smbclient: Any, cache: dict[str, Any] | None) -> None:
            if parent_unc:
                smbclient.makedirs(parent_unc, exist_ok=True, connection_cache=cache)
            try:
                with (
                    local_src.open("rb") as src_f,
                    smbclient.open_file(part_unc, mode="wb", connection_cache=cache) as dst_f,
                ):
                    shutil.copyfileobj(src_f, dst_f, length=1024 * 256)
                st = smbclient.stat(part_unc, connection_cache=cache)
                if st.st_size != expected_size:
                    raise OSError(f"SMB size mismatch writing {rel_path}: {st.st_size} != {expected_size}")
                smbclient.replace(part_unc, dst_unc, connection_cache=cache)
            except Exception:
                try:
                    smbclient.remove(part_unc, connection_cache=cache)
                except Exception:
                    pass
                raise

        self._with_smb_retry(_op)

    def move_to_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> str:
        trash_rel = posixpath.join(trash_folder, rel_path)
        src_unc = self._unc(rel_path)

        def _op(smbclient: Any, cache: dict[str, Any] | None) -> str:
            nonlocal trash_rel
            try:
                smbclient.stat(self._unc(trash_rel), connection_cache=cache)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
                p_dir = posixpath.dirname(trash_rel)
                stem, ext = posixpath.splitext(posixpath.basename(trash_rel))
                stamped = f"{stem}.{stamp}{ext}"
                trash_rel = posixpath.join(p_dir, stamped) if p_dir else stamped
            except Exception:
                pass
            parent = posixpath.dirname(trash_rel)
            if parent:
                smbclient.makedirs(self._unc(parent), exist_ok=True, connection_cache=cache)
            smbclient.rename(src_unc, self._unc(trash_rel), connection_cache=cache)
            return trash_rel

        return str(self._with_smb_retry(_op))

    def restore_from_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> str:
        clean_rel = rel_path[len(trash_folder) + 1 :] if rel_path.startswith(f"{trash_folder}/") else rel_path
        if self.exists(clean_rel):
            raise FileExistsError(f"Restore destination already exists: {clean_rel}")
        trash_rel = posixpath.join(trash_folder, clean_rel)
        parent = posixpath.dirname(clean_rel)

        def _op(smbclient: Any, cache: dict[str, Any] | None) -> str:
            if parent:
                smbclient.makedirs(self._unc(parent), exist_ok=True, connection_cache=cache)
            smbclient.rename(self._unc(trash_rel), self._unc(clean_rel), connection_cache=cache)
            return clean_rel

        return str(self._with_smb_retry(_op))

    def list_mirror_trash(self, trash_folder: str = "_ImmichSlim_Trash") -> list[dict[str, Any]]:
        import smbclient as _sc

        now_ts = datetime.now(timezone.utc).timestamp()
        items: list[dict[str, Any]] = []
        if not self.exists(trash_folder):
            return []

        trash_cache: dict[str, Any] = {}

        def _walk_trash(rel_dir: str) -> None:
            full_rel = posixpath.join(trash_folder, rel_dir) if rel_dir else trash_folder
            for entry in sorted(
                self._scandir_compat(self._unc(full_rel), connection_cache=trash_cache),
                key=lambda e: e.name.lower(),
            ):
                if entry.name.startswith("._"):
                    continue
                child_rel = posixpath.join(rel_dir, entry.name) if rel_dir else entry.name
                if entry.is_dir():
                    _walk_trash(child_rel)
                else:
                    try:
                        size_bytes, mtime = self._entry_size_and_mtime(entry)
                    except OSError:
                        continue
                    items.append(
                        {
                            "rel_path": child_rel,
                            "name": entry.name,
                            "size_bytes": size_bytes,
                            "age_days": round(max(0.0, (now_ts - mtime) / 86400.0), 1),
                            "mtime": mtime,
                        }
                    )

        try:
            _walk_trash("")
            return items
        finally:
            _sc.reset_connection_cache(fail_on_error=False, connection_cache=trash_cache)

    def purge_mirror_trash(
        self,
        older_than_days: int | None = None,
        trash_folder: str = "_ImmichSlim_Trash",
    ) -> dict[str, Any]:
        deleted = 0
        freed = 0
        for item in self.list_mirror_trash(trash_folder):
            if older_than_days is None or item["age_days"] >= older_than_days:
                target_unc = self._unc(posixpath.join(trash_folder, item["rel_path"]))
                self._with_smb_retry(lambda sc, c, u=target_unc: sc.remove(u, connection_cache=c))
                deleted += 1
                freed += int(item["size_bytes"])
        return {"deleted_files": deleted, "freed_bytes": freed}

    def delete_from_mirror_trash(self, rel_path: str, trash_folder: str = "_ImmichSlim_Trash") -> None:
        clean_rel = rel_path[len(trash_folder) + 1 :] if rel_path.startswith(f"{trash_folder}/") else rel_path
        target_unc = self._unc(posixpath.join(trash_folder, clean_rel))
        self._with_smb_retry(lambda sc, c, u=target_unc: sc.remove(u, connection_cache=c))

    def delete_file(self, rel_path: str) -> None:
        target_unc = self._unc(rel_path)
        self._with_smb_retry(lambda sc, c, u=target_unc: sc.remove(u, connection_cache=c))


def get_storage_backend(cfg: ExternalSourceConfig) -> StorageBackend:
    if cfg.source_type == "smb":
        return SmbBackend(cfg)
    return VolumeBackend(cfg.volume_path)


def _ndr_encode_wstring(text: str) -> bytes:
    raw = (text + "\x00").encode("utf-16-le")
    char_count = len(raw) // 2
    pad_len = (-len(raw)) % 4
    return struct.pack("<III", char_count, 0, char_count) + raw + (b"\x00" * pad_len)


def _ndr_read_wstring(buf: bytes, offset: int) -> tuple[str, int]:
    if offset + 12 > len(buf):
        raise ValueError("Truncated NDR string header")
    _max_c, _off_c, actual_c = struct.unpack_from("<III", buf, offset)
    offset += 12
    byte_len = actual_c * 2
    if offset + byte_len > len(buf):
        raise ValueError("Truncated NDR string payload")
    raw = buf[offset : offset + byte_len]
    offset += byte_len
    pad_len = (-byte_len) % 4
    offset += pad_len
    return raw.decode("utf-16-le", errors="replace").rstrip("\x00"), offset


def _parse_netr_share_enum_stub(stub: bytes, level: int = 1) -> list[dict[str, Any]]:
    """Parse MS-SRVS NetrShareEnum Level 0 or Level 1 response NDR stub into share dicts."""
    if len(stub) < 20:
        raise ValueError("SMB NetrShareEnum response too short")
    _level, _switch, container_ptr, entries_read, buf_ptr = struct.unpack_from("<IIIII", stub, 0)
    pos = 20
    if not container_ptr or not buf_ptr or entries_read == 0:
        return []
    if pos + 4 > len(stub):
        raise ValueError("Missing conformant array count in NetrShareEnum response")
    (max_count,) = struct.unpack_from("<I", stub, pos)
    pos += 4
    count = min(entries_read, max_count)

    shares: list[dict[str, Any]] = []
    if level == 0:
        ptrs: list[int] = []
        for _ in range(count):
            if pos + 4 > len(stub):
                break
            (netname_ptr,) = struct.unpack_from("<I", stub, pos)
            ptrs.append(netname_ptr)
            pos += 4
        for netname_ptr in ptrs:
            name = ""
            if netname_ptr:
                name, pos = _ndr_read_wstring(stub, pos)
            if name:
                shares.append({"name": name, "remark": "", "hidden": name.endswith("$")})
    else:
        rows: list[tuple[int, int, int]] = []
        for _ in range(count):
            if pos + 12 > len(stub):
                break
            rows.append(struct.unpack_from("<III", stub, pos))
            pos += 12

        for netname_ptr, stype, remark_ptr in rows:
            name = ""
            remark = ""
            if netname_ptr:
                name, pos = _ndr_read_wstring(stub, pos)
            if remark_ptr:
                remark, pos = _ndr_read_wstring(stub, pos)
            base_type = stype & 0x0FFFFFFF
            if base_type == 0 and name:  # STYPE_DISKTREE
                shares.append(
                    {
                        "name": name,
                        "remark": remark,
                        "hidden": name.endswith("$"),
                    }
                )
    non_hidden = [s for s in shares if not s["hidden"]]
    return non_hidden if non_hidden else shares


def _rpc_netr_share_enum(pipe: Any, clean_host: str, level: int, call_id: int) -> list[dict[str, Any]]:
    """Send MS-SRVS NetrShareEnum (opnum=15) at the requested info level and parse shares."""
    stub = (
        struct.pack("<I", 0x00020000)
        + _ndr_encode_wstring(f"\\\\{clean_host}")
        + struct.pack("<IIIII", level, level, 0x00020004, 0, 0)
        + struct.pack("<II", 0xFFFFFFFF, 0)
    )
    req_ext = struct.pack("<IHH", len(stub), 0, 15)
    req_hdr = struct.pack(
        "<BBBBIHHI",
        5,
        0,
        0,
        0x03,
        0x00000010,
        16 + len(req_ext) + len(stub),
        0,
        call_id,
    )
    pipe.write(req_hdr + req_ext + stub, 0)

    resp_stub_chunks: list[bytes] = []
    while True:
        pdu = pipe.read(0, 65536)
        if len(pdu) < 24:
            raise RuntimeError("Truncated SMB NetrShareEnum response")
        ptype = pdu[2]
        pfc_flags = pdu[3]
        if ptype == 3:
            raise RuntimeError(f"SMB SRVSVC NetrShareEnum (level {level}) fault returned by server")
        resp_stub_chunks.append(pdu[24:])
        if pfc_flags & 0x02:  # PFC_LAST_FRAG
            break
    return _parse_netr_share_enum_stub(b"".join(resp_stub_chunks), level=level)


def list_smb_shares(
    host: str,
    port: int = 445,
    username: str = "",
    password: str = "",
) -> list[dict[str, Any]]:
    """Enumerate visible disk shares on an SMB server over IPC$\\srvsvc."""
    clean_host = _clean_smb_host(host)
    if not clean_host:
        raise ValueError("SMB host / address is required")

    from smbprotocol.connection import Connection
    from smbprotocol.exceptions import AccessDenied, SMBAuthenticationError, SMBException
    from smbprotocol.open import (
        CreateDisposition,
        CreateOptions,
        FileAttributes,
        FilePipePrinterAccessMask,
        ImpersonationLevel,
        Open,
        ShareAccess,
    )
    from smbprotocol.session import Session
    from smbprotocol.tree import TreeConnect

    last_exc: Exception | None = None
    for auth_proto, req_signing in (("negotiate", False), ("ntlm", False), ("negotiate", True), ("ntlm", True)):
        conn = Connection(uuid.uuid4(), clean_host, port, require_signing=req_signing)
        conn.connect(timeout=10)
        try:
            try:
                sess = Session(
                    conn,
                    username or None,
                    password or None,
                    require_encryption=False,
                    auth_protocol=auth_proto,
                )
                sess.connect()
            except (AccessDenied, SMBAuthenticationError, SMBException) as exc:
                last_exc = exc
                continue

            is_guest = sess.session_key is None
            mapped_to_guest = bool(username.strip()) and is_guest
            try:
                tree = TreeConnect(sess, f"\\\\{clean_host}\\IPC$")
                try:
                    tree.connect(require_secure_negotiate=False)
                except AccessDenied:
                    if mapped_to_guest:
                        last_exc = PermissionError(
                            f'SMB server mapped user "{username}" to a Guest/Anonymous session and denied IPC$ access. '
                            "Verify the SMB username and password."
                        )
                    elif not username.strip() and is_guest:
                        last_exc = PermissionError(
                            "Connected as Guest/Anonymous (SMB Username is blank), and the server denied IPC$ share browsing. "
                            "Enter your SMB Username & Password or type the exact Share Name manually above and click Open Share."
                        )
                    else:
                        last_exc = PermissionError(
                            "SMB authentication succeeded, but the server denied IPC$ share browsing "
                            "(STATUS_ACCESS_DENIED). Enter the exact Share Name manually above and click Open Share."
                        )
                    continue

                try:
                    pipe = Open(tree, "srvsvc")
                    pipe_masks = (
                        FilePipePrinterAccessMask.FILE_READ_DATA
                        | FilePipePrinterAccessMask.FILE_WRITE_DATA
                        | FilePipePrinterAccessMask.FILE_APPEND_DATA
                        | FilePipePrinterAccessMask.FILE_READ_ATTRIBUTES,
                        FilePipePrinterAccessMask.FILE_READ_DATA | FilePipePrinterAccessMask.FILE_WRITE_DATA,
                        FilePipePrinterAccessMask.GENERIC_READ | FilePipePrinterAccessMask.GENERIC_WRITE,
                    )
                    opened = False
                    for mask in pipe_masks:
                        try:
                            pipe = Open(tree, "srvsvc")
                            pipe.create(
                                ImpersonationLevel.Impersonation,
                                mask,
                                FileAttributes.FILE_ATTRIBUTE_NORMAL,
                                ShareAccess.FILE_SHARE_READ | ShareAccess.FILE_SHARE_WRITE,
                                CreateDisposition.FILE_OPEN,
                                CreateOptions.FILE_NON_DIRECTORY_FILE,
                            )
                            opened = True
                            break
                        except AccessDenied:
                            continue

                    if not opened:
                        if mapped_to_guest:
                            last_exc = PermissionError(
                                f'SMB server mapped user "{username}" to Guest and denied share enumeration. '
                                "Verify your SMB username and password."
                            )
                        else:
                            last_exc = PermissionError(
                                "SMB server denied share-list enumeration on IPC$/srvsvc (STATUS_ACCESS_DENIED). "
                                "Enter the Share Name manually above and click Open Share."
                            )
                        continue

                    try:
                        srvsvc_uuid = uuid.UUID("4b324fc8-1670-01d3-1278-5a47bf6ee188").bytes_le
                        ndr_uuid = uuid.UUID("8a885d04-1ceb-11c9-9fe8-08002b104860").bytes_le
                        bind_body = (
                            struct.pack("<HHIB3s", 4280, 4280, 0, 1, b"\x00\x00\x00")
                            + struct.pack("<HBB", 0, 1, 0)
                            + srvsvc_uuid
                            + struct.pack("<HH", 3, 0)
                            + ndr_uuid
                            + struct.pack("<HH", 2, 0)
                        )
                        bind_hdr = struct.pack(
                            "<BBBBIHHI",
                            5,
                            0,
                            11,
                            0x03,
                            0x00000010,
                            16 + len(bind_body),
                            0,
                            1,
                        )
                        pipe.write(bind_hdr + bind_body, 0)
                        bind_ack = pipe.read(0, 4096)
                        if len(bind_ack) < 16 or bind_ack[2] != 12:
                            raise RuntimeError("SMB SRVSVC bind rejected by server")

                        try:
                            return _rpc_netr_share_enum(pipe, clean_host, level=1, call_id=2)
                        except Exception:
                            try:
                                return _rpc_netr_share_enum(pipe, clean_host, level=0, call_id=3)
                            except AccessDenied:
                                if mapped_to_guest:
                                    last_exc = PermissionError(
                                        f'SMB server mapped user "{username}" to Guest and denied share enumeration. '
                                        "Verify your SMB username and password."
                                    )
                                else:
                                    last_exc = PermissionError(
                                        "SMB server denied share-list enumeration (STATUS_ACCESS_DENIED). "
                                        "Enter the Share Name manually above and click Open Share."
                                    )
                                continue
                    finally:
                        pipe.close()
                finally:
                    tree.disconnect()
            finally:
                sess.disconnect()
        finally:
            conn.disconnect()

    if last_exc is not None:
        raise last_exc
    return []


def browse_smb_directory(
    host: str,
    port: int = 445,
    username: str = "",
    password: str = "",
    share: str = "",
    rel_path: str = "",
) -> dict[str, Any]:
    """Browse SMB shares (when share is empty) or subdirectories inside a share."""
    clean_host = _clean_smb_host(host)
    clean_share = share.strip().strip("/\\")
    clean_rel = rel_path.strip("/\\").replace("\\", "/")

    if not clean_share:
        shares = list_smb_shares(clean_host, port=port, username=username, password=password)
        return {
            "kind": "shares",
            "host": clean_host,
            "share": "",
            "rel_path": "",
            "entries": [{"name": s["name"], "remark": s.get("remark", ""), "rel_path": ""} for s in shares],
        }

    cfg = ExternalSourceConfig(
        name="browse",
        source_type="smb",
        smb_host=clean_host,
        smb_port=port,
        smb_username=username,
        smb_password=password,
        smb_share=clean_share,
    )
    backend = SmbBackend(cfg)
    raw_entries = backend._scandir_compat(backend._unc(clean_rel), fresh=True)
    folders: list[dict[str, Any]] = []
    for entry in sorted(raw_entries, key=lambda e: e.name.lower()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name.startswith("._"):
            continue
        child_rel = posixpath.join(clean_rel, entry.name) if clean_rel else entry.name
        folders.append({"name": entry.name, "rel_path": child_rel})
    return {
        "kind": "folders",
        "host": clean_host,
        "share": clean_share,
        "rel_path": clean_rel,
        "entries": folders,
    }


def browse_volume_directory(path: str = "") -> dict[str, Any]:
    """Browse local or mounted directories (defaulting to /Volumes on macOS)."""
    is_mac = platform.system() == "Darwin"
    default_root = Path("/Volumes") if (is_mac and Path("/Volumes").exists()) else Path.home()
    target = Path(path).expanduser().resolve() if path.strip() else default_root.resolve()
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(f"Directory does not exist: {target}")

    volumes: list[str] = []
    if is_mac and Path("/Volumes").exists():
        for vp in sorted(Path("/Volumes").iterdir(), key=lambda p: p.name.lower()):
            if vp.is_dir() and not vp.name.startswith("."):
                volumes.append(str(vp))

    entries: list[dict[str, Any]] = []
    for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                entries.append({"name": entry.name, "path": str(entry)})
        except OSError:
            continue

    parent = str(target.parent) if target.parent != target else ""
    return {
        "kind": "folders",
        "path": str(target),
        "parent": parent,
        "volumes": volumes,
        "entries": entries,
    }


def pick_macos_folder(prompt: str = "Select External Media Folder") -> dict[str, Any]:
    """Open native macOS Finder folder chooser dialog via AppleScript."""
    if platform.system() != "Darwin":
        raise RuntimeError("Native Finder picker is only supported on macOS")
    script = f'POSIX path of (choose folder with prompt "{prompt}")'
    res = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        err = (res.stderr or "").strip()
        if "-128" in err or "User canceled" in err:
            return {"ok": False, "cancelled": True, "path": ""}
        raise RuntimeError(err or "Finder folder selection failed")
    picked = res.stdout.strip().rstrip("/") or "/"
    return {"ok": True, "cancelled": False, "path": picked}


def _determine_file_age_days(
    entry: RemoteFileEntry,
    backend: StorageBackend,
    now_ts: float,
    use_exif: bool = True,
) -> float:
    """Determine file age via EXIF/QuickTime creation date (for local volumes) falling back to mtime."""
    if use_exif and isinstance(backend, VolumeBackend):
        try:
            full_path = backend._resolve_rel(entry.rel_path)
            meta = get_exiftool().read_metadata(full_path)
            dt_str, _ = extract_creation_datetime(meta)
            if dt_str:
                from backend.media_engine import _parse_exif_dt

                dt = _parse_exif_dt(dt_str)
                if dt:
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return max(0.0, (now_ts - dt.timestamp()) / 86400.0)
        except Exception:
            pass
    return max(0.0, (now_ts - entry.mtime) / 86400.0)


def check_external_live_photo_safety(
    mov_entry: RemoteFileEntry,
    folder_entries: dict[str, RemoteFileEntry],
    paired_extensions: list[str],
    max_duration_sec: float,
    duration_probe_fn: Any,
) -> dict[str, Any]:
    """
    Mandatory Double Safety Check for External Library Live Photos:
      Check 1: Exact same-folder, case-insensitive base filename pairing with a still image.
      Check 2: ffprobe duration strictly <= max_duration_sec.
    """
    ext = Path(mov_entry.name).suffix.lower()
    if ext != ".mov":
        return {"is_paired": False, "is_verified_live_photo": False, "safety_badge": "", "safety_warning": ""}

    stem_lower = Path(mov_entry.name).stem.lower()
    allowed_stills = {e.lower() for e in paired_extensions}

    paired_still_entry: RemoteFileEntry | None = None
    for candidate in folder_entries.values():
        c_path = Path(candidate.name)
        if c_path.suffix.lower() in allowed_stills and c_path.stem.lower() == stem_lower:
            paired_still_entry = candidate
            break

    if paired_still_entry is None:
        return {"is_paired": False, "is_verified_live_photo": False, "safety_badge": "", "safety_warning": ""}

    # Check 2: Duration guard via ffprobe
    duration_sec = float(duration_probe_fn(mov_entry))
    if duration_sec <= max_duration_sec:
        return {
            "is_paired": True,
            "is_verified_live_photo": True,
            "paired_still": paired_still_entry.name,
            "paired_still_rel_path": paired_still_entry.rel_path,
            "duration_sec": round(duration_sec, 2),
            "max_duration_sec": max_duration_sec,
            "safety_badge": f"Paired: {paired_still_entry.name} + Duration: {duration_sec:.1f}s <= {max_duration_sec:.1f}s",
            "safety_warning": "",
        }

    # Check 1 matched, Check 2 failed -> DO NOT strip! Treat as standalone video with safety warning
    warning = (
        f"Skipped Live Strip: Duration {duration_sec:.1f}s > {max_duration_sec:.1f}s limit "
        "— treated as standalone video"
    )
    return {
        "is_paired": True,
        "is_verified_live_photo": False,
        "paired_still": paired_still_entry.name,
        "paired_still_rel_path": paired_still_entry.rel_path,
        "duration_sec": round(duration_sec, 2),
        "max_duration_sec": max_duration_sec,
        "safety_badge": "",
        "safety_warning": warning,
    }


def scan_external_candidates(
    source_cfg: ExternalSourceConfig,
    global_age_days: int,
    profile: ConversionProfile,
    temp_dir: Path,
    media_filter: str = "all",
    now_ts: float | None = None,
    db: Any = None,
) -> list[dict[str, Any]]:
    """Scan an external source and return eligible files with Live Photo double-safety metadata."""
    backend = get_storage_backend(source_cfg)
    entries = backend.walk_files(source_cfg.exclusions)
    ref_ts = now_ts or datetime.now(timezone.utc).timestamp()
    live_age_threshold = resolve_live_photo_age_days(global_age_days, profile.live_photo)

    # Group files by folder for O(1) still-image pairing & duplicate output detection
    by_folder: dict[str, dict[str, RemoteFileEntry]] = {}
    for e in entries:
        by_folder.setdefault(e.parent_rel, {})[e.name.lower()] = e

    cached_durations: dict[str, tuple[int, float, float]] = (
        db.get_cached_mov_durations(source_cfg.id) if (db is not None and source_cfg.id) else {}
    )
    fresh_probes: list[tuple[str, int, float, float]] = []

    def _probe_mov_duration(mov_entry: RemoteFileEntry) -> float:
        hit = cached_durations.get(mov_entry.rel_path)
        if hit is not None and hit[0] == mov_entry.size_bytes and abs(hit[1] - mov_entry.mtime) < 0.05:
            return hit[2]
        if isinstance(backend, VolumeBackend):
            dur = probe_video_duration(backend._resolve_rel(mov_entry.rel_path))
        else:
            # For SMB, download only into ./.temp inside isolated folder and clean up immediately
            probe_dir = temp_dir / "_probe_mov"
            probe_dir.mkdir(parents=True, exist_ok=True)
            tmp_mov = probe_dir / f"{uuid.uuid4().hex[:8]}_{mov_entry.name}"
            try:
                backend.copy_to_temp(mov_entry.rel_path, tmp_mov)
                dur = probe_video_duration(tmp_mov)
            finally:
                tmp_mov.unlink(missing_ok=True)
        fresh_probes.append((mov_entry.rel_path, mov_entry.size_bytes, mov_entry.mtime, float(dur)))
        return dur

    def _detect_duplicate_output(entry: RemoteFileEntry, media_kind: str) -> tuple[bool, str, int]:
        out_name = build_output_filename(entry.name, media_kind, profile)
        if out_name.lower() == entry.name.lower():
            return False, "", 0
        dup = by_folder.get(entry.parent_rel, {}).get(out_name.lower())
        if dup is None:
            return False, "", 0
        return True, dup.rel_path, dup.size_bytes

    candidates: list[dict[str, Any]] = []
    for entry in entries:
        ext = Path(entry.name).suffix.lower()
        is_photo = ext in PHOTO_EXTENSIONS or ext in RAW_EXTENSIONS
        is_video = ext in VIDEO_EXTENSIONS
        if not is_photo and not is_video:
            continue

        media_kind = "photo" if is_photo else "video"
        age_days = _determine_file_age_days(entry, backend, ref_ts)

        live_info: dict[str, Any] = {
            "is_paired": False,
            "is_verified_live_photo": False,
            "paired_still": "",
            "duration_sec": None,
            "safety_badge": "",
            "safety_warning": "",
        }
        if ext == ".mov":
            folder_map = by_folder.get(entry.parent_rel, {})
            try:
                live_info = check_external_live_photo_safety(
                    entry,
                    folder_map,
                    profile.live_photo.paired_still_extensions,
                    profile.live_photo.external_max_duration_sec,
                    _probe_mov_duration,
                )
                if live_info.get("is_verified_live_photo") and isinstance(backend, VolumeBackend):
                    try:
                        paired_name = live_info.get("paired_still", "")
                        still_entry = folder_map.get(paired_name.lower()) if paired_name else None
                        if still_entry is not None:
                            from backend.media_engine import get_exiftool

                            et = get_exiftool()
                            mov_meta = et.read_metadata(backend._resolve_rel(entry.rel_path))
                            still_meta = et.read_metadata(backend._resolve_rel(still_entry.rel_path))
                            mov_cid = next((str(v) for k, v in mov_meta.items() if "contentidentifier" in str(k).lower() and v), "")
                            still_cid = next((str(v) for k, v in still_meta.items() if "contentidentifier" in str(k).lower() and v), "")
                            if mov_cid and still_cid and mov_cid == still_cid:
                                live_info["content_id_match"] = True
                                live_info["safety_badge"] = f"{live_info['safety_badge']} · ContentID Match"
                    except Exception:
                        pass
            except Exception as exc:
                live_info["safety_warning"] = f"ffprobe failed on paired .mov: {exc}"

        is_android_motion = False
        motion_embedded_bytes = 0
        if (
            is_photo
            and profile.live_photo.include_android_motion_photos
            and ext in (".jpg", ".jpeg")
            and (entry.name.lower().endswith(".mp.jpg") or entry.name.lower().startswith("mvimg"))
        ):
            if isinstance(backend, VolumeBackend):
                try:
                    from backend.motion_photo import detect_android_motion_photo

                    mp = detect_android_motion_photo(backend._resolve_rel(entry.rel_path))
                    if mp:
                        is_android_motion = True
                        motion_embedded_bytes = int(mp["embedded_video_bytes"])
                except Exception:
                    pass
            else:
                is_android_motion = True

        if media_filter == "photos" and media_kind != "photo":
            continue
        if media_filter == "videos" and media_kind != "video":
            continue
        if media_filter == "live" and not (
            live_info.get("is_verified_live_photo") or live_info.get("safety_warning") or is_android_motion
        ):
            continue

        dup_exists, dup_path, dup_size = _detect_duplicate_output(entry, media_kind)
        if media_filter == "duplicates" and not dup_exists:
            continue

        if is_android_motion:
            eligible_live_strip = (profile.live_photo.policy == "strip") and (age_days >= live_age_threshold)
            skip_reason = evaluate_profile_skip_reason(entry.name, media_kind, profile)
            eligible_convert = (age_days >= global_age_days) and (skip_reason is None)
            if not eligible_live_strip and not eligible_convert and not dup_exists:
                continue
            candidates.append(
                {
                    "id": entry.rel_path,
                    "mode": "external",
                    "source_id": source_cfg.id,
                    "source_name": source_cfg.name,
                    "filename": entry.name,
                    "original_path": entry.rel_path,
                    "media_type": "photo",
                    "age_days": round(age_days, 1),
                    "size_bytes": entry.size_bytes,
                    "is_live_photo": False,
                    "is_android_motion_photo": True,
                    "live_photo_video_size": motion_embedded_bytes,
                    "live_verified": True,
                    "live_photo_paired_still": entry.name,
                    "safety_badge": f"Android Motion Photo (~{round(motion_embedded_bytes / 1024 / 1024, 2)} MB MP4)",
                    "safety_warning": "",
                    "duplicate_output_exists": dup_exists,
                    "duplicate_output_path": dup_path,
                    "duplicate_output_size": dup_size,
                    "eligible_live_strip": eligible_live_strip,
                    "eligible_convert": eligible_convert,
                }
            )
            continue

        if live_info["is_verified_live_photo"]:
            eligible_live_strip = (profile.live_photo.policy == "strip") and (age_days >= live_age_threshold)
            if (
                not eligible_live_strip
                and not (profile.live_photo.policy == "compress_mov" and age_days >= live_age_threshold)
                and not dup_exists
            ):
                continue
            candidates.append(
                {
                    "id": entry.rel_path,
                    "mode": "external",
                    "source_id": source_cfg.id,
                    "source_name": source_cfg.name,
                    "filename": entry.name,
                    "original_path": entry.rel_path,
                    "media_type": "video",
                    "age_days": round(age_days, 1),
                    "size_bytes": entry.size_bytes,
                    "is_live_photo": True,
                    "live_verified": True,
                    "content_id_match": bool(live_info.get("content_id_match", False)),
                    "live_photo_paired_still": live_info["paired_still"],
                    "live_photo_duration_sec": live_info["duration_sec"],
                    "safety_badge": live_info["safety_badge"],
                    "safety_warning": "",
                    "duplicate_output_exists": dup_exists,
                    "duplicate_output_path": dup_path,
                    "duplicate_output_size": dup_size,
                    "eligible_live_strip": eligible_live_strip,
                    "eligible_convert": profile.live_photo.policy == "compress_mov" and age_days >= live_age_threshold,
                }
            )
            continue

        # Standard photo or video (including paired .mov that exceeded duration limit -> safety_warning, or pre-existing duplicate output)
        skip_reason = evaluate_profile_skip_reason(entry.name, media_kind, profile)
        has_safety_warning = bool(live_info.get("safety_warning"))
        if age_days < global_age_days and not has_safety_warning and not dup_exists:
            continue
        if skip_reason is not None and not has_safety_warning and not dup_exists:
            continue

        candidates.append(
            {
                "id": entry.rel_path,
                "mode": "external",
                "source_id": source_cfg.id,
                "source_name": source_cfg.name,
                "filename": entry.name,
                "original_path": entry.rel_path,
                "media_type": media_kind,
                "age_days": round(age_days, 1),
                "size_bytes": entry.size_bytes,
                "is_live_photo": False,
                "live_verified": False,
                "live_photo_paired_still": live_info.get("paired_still", ""),
                "live_photo_duration_sec": live_info.get("duration_sec"),
                "safety_badge": "",
                "safety_warning": live_info.get("safety_warning", ""),
                "duplicate_output_exists": dup_exists,
                "duplicate_output_path": dup_path,
                "duplicate_output_size": dup_size,
                "eligible_live_strip": False,
                "eligible_convert": (age_days >= global_age_days) and (skip_reason is None),
            }
        )

    if db is not None and source_cfg.id and fresh_probes:
        db.upsert_mov_durations(source_cfg.id, fresh_probes)

    return candidates
