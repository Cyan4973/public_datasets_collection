#!/usr/bin/env python3
"""Per-family Manifold archival for accepted public_datasets_collection families.

Archives accepted dataset payloads (one resumable .tar.zst per family per layer)
under `openzl_corpus/tree/public_datasets_collection/`:
  - samples/<dataset_id>.tar.zst   : .data/samples/<id>/ + .data/index/<id>/
  - downloads/<dataset_id>.tar.zst : .data/downloads/<id>/

Every upload is verified to the exact byte via `manifold getFileSize` before the
local staging file is removed, and recorded in `.data/manifold_archive_manifest.tsv`
(also uploaded to `<prefix>/manifest.tsv`).

Usage:
  python3 tools/manifold_archive.py sync --layers samples,downloads --workers 8
  python3 tools/manifold_archive.py sync --datasets <id1> <id2>
  python3 tools/manifold_archive.py verify --layers samples,downloads
  python3 tools/manifold_archive.py restore <dataset_id> --layers samples,downloads
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = REPO_ROOT / ".data"
DATASETS_DIR = REPO_ROOT / "datasets"
STAGE_DIR = DATA_ROOT / "tmp" / "manifold_stage"
MANIFEST_PATH = DATA_ROOT / "manifold_archive_manifest.tsv"

DEFAULT_PREFIX = "openzl_corpus/tree/public_datasets_collection"
MANIFEST_COLUMNS = [
    "dataset_id",
    "layer",
    "bucket_path",
    "archive_bytes",
    "raw_bytes",
    "archive_sha256",
    "verified_at",
]
LS_LINE_RE = re.compile(r"^\s*(\d+)\s+(\S+)\s*$")
MANIFEST_LOCK = threading.Lock()


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def manifold_bin() -> str:
    return shutil.which("manifold") or "/usr/local/bin/manifold"


def accepted_dataset_ids() -> list[str]:
    return sorted(p.parent.name for p in DATASETS_DIR.glob("*/manifest.toml"))


def dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                pass
    return total


def layer_rel_paths(dataset_id: str, layer: str) -> list[str]:
    if layer == "samples":
        rels = []
        if (DATA_ROOT / "samples" / dataset_id).is_dir():
            rels.append(f"samples/{dataset_id}")
        if (DATA_ROOT / "index" / dataset_id).is_dir():
            rels.append(f"index/{dataset_id}")
        return rels
    if layer == "downloads":
        if (DATA_ROOT / "downloads" / dataset_id).is_dir():
            return [f"downloads/{dataset_id}"]
        return []
    raise ValueError(f"unsupported layer: {layer}")


def manifold_mkdir_p(bucket_dir: str) -> None:
    proc = subprocess.run(
        [manifold_bin(), "mkdirs", bucket_dir.rstrip("/")],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        # mkdirs can return non-zero if directory already exists; check ls
        chk = subprocess.run([manifold_bin(), "ls", bucket_dir.rstrip("/")], capture_output=True, text=True)
        if chk.returncode != 0:
            raise RuntimeError(f"manifold mkdirs {bucket_dir} failed: {proc.stderr.strip()}")


def manifold_list_sizes(bucket_dir: str) -> dict[str, int]:
    proc = subprocess.run(
        [manifold_bin(), "ls", bucket_dir.rstrip("/")],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {}
    sizes: dict[str, int] = {}
    for line in proc.stdout.splitlines():
        m = LS_LINE_RE.match(line)
        if m:
            sizes[m.group(2)] = int(m.group(1))
    return sizes


def manifold_get_file_size(bucket_path: str) -> int | None:
    proc = subprocess.run(
        [manifold_bin(), "getFileSize", bucket_path],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    for line in reversed(proc.stdout.splitlines()):
        line = line.strip()
        if line.isdigit():
            return int(line)
    return None


def load_manifest() -> dict[tuple[str, str], dict]:
    if not MANIFEST_PATH.is_file():
        return {}
    rows: dict[tuple[str, str], dict] = {}
    with MANIFEST_PATH.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            rows[(row["dataset_id"], row["layer"])] = row
    return rows


def save_manifest(rows: dict[tuple[str, str], dict]) -> None:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST_PATH.with_suffix(".tsv.tmp")
    ordered = [rows[k] for k in sorted(rows)]
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=MANIFEST_COLUMNS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in ordered:
            writer.writerow({c: row.get(c, "") for c in MANIFEST_COLUMNS})
    os.replace(tmp, MANIFEST_PATH)


def build_tar_zst(rel_paths: list[str], out_path: Path, zstd_level: int, zstd_threads: int) -> tuple[int, str]:
    """Create .tar.zst rooted at DATA_ROOT and return (archive_bytes, sha256)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tar_proc = subprocess.Popen(
        ["tar", "-C", str(DATA_ROOT), "-cf", "-", *rel_paths],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    zstd_proc = subprocess.Popen(
        ["zstd", "-q", f"-{zstd_level}", f"-T{zstd_threads}", "-f", "-o", str(out_path), "-"],
        stdin=tar_proc.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert tar_proc.stdout is not None
    tar_proc.stdout.close()
    _, zstd_err = zstd_proc.communicate()
    _, tar_err = tar_proc.communicate()
    if tar_proc.returncode != 0:
        raise RuntimeError(f"tar failed rc={tar_proc.returncode}: {tar_err.decode(errors='replace')[-300:]}")
    if zstd_proc.returncode != 0:
        raise RuntimeError(f"zstd failed rc={zstd_proc.returncode}: {zstd_err.decode(errors='replace')[-300:]}")
    h = hashlib.sha256()
    size = 0
    with out_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
            size += len(chunk)
    return size, h.hexdigest()


def upload_one(
    dataset_id: str,
    layer: str,
    prefix: str,
    remote_sizes: dict[str, int],
    manifest: dict[tuple[str, str], dict],
    *,
    force: bool = False,
    zstd_threads: int = 4,
    put_threads: int = 8,
    retries: int = 3,
) -> dict:
    rels = layer_rel_paths(dataset_id, layer)
    if not rels:
        return {"dataset_id": dataset_id, "layer": layer, "status": "missing_local"}

    filename = f"{dataset_id}.tar.zst"
    bucket_path = f"{prefix.rstrip('/')}/{layer}/{filename}"

    if not force:
        rem = remote_sizes.get(filename)
        rec = manifest.get((dataset_id, layer))
        if rem is not None and rem > 0:
            if rec is None or int(rec.get("archive_bytes") or 0) == rem:
                return {"dataset_id": dataset_id, "layer": layer, "status": "skipped", "archive_bytes": rem}

    raw_bytes = sum(dir_size_bytes(DATA_ROOT / rel) for rel in rels)
    zstd_level = 3 if layer == "samples" else 1
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = STAGE_DIR / f"{layer}__{dataset_id}.{os.getpid()}.{threading.get_ident()}.tar.zst"

    t0 = time.monotonic()
    try:
        archive_bytes, sha256 = build_tar_zst(rels, tmp_path, zstd_level=zstd_level, zstd_threads=zstd_threads)
        last_err = ""
        for attempt in range(1, retries + 1):
            proc = subprocess.run(
                [manifold_bin(), "put", "--threads", str(put_threads), "--overwrite", str(tmp_path), bucket_path],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                remote_sz = manifold_get_file_size(bucket_path)
                if remote_sz == archive_bytes:
                    row = {
                        "dataset_id": dataset_id,
                        "layer": layer,
                        "bucket_path": bucket_path,
                        "archive_bytes": str(archive_bytes),
                        "raw_bytes": str(raw_bytes),
                        "archive_sha256": sha256,
                        "verified_at": now_iso(),
                    }
                    with MANIFEST_LOCK:
                        manifest[(dataset_id, layer)] = row
                        save_manifest(manifest)
                    return {
                        "dataset_id": dataset_id,
                        "layer": layer,
                        "status": "uploaded",
                        "archive_bytes": archive_bytes,
                        "raw_bytes": raw_bytes,
                        "seconds": round(time.monotonic() - t0, 1),
                    }
                last_err = f"size mismatch: local={archive_bytes} remote={remote_sz}"
            else:
                last_err = f"manifold put rc={proc.returncode}: {(proc.stderr or proc.stdout)[-300:].strip()}"
            if attempt < retries:
                time.sleep(2 * attempt)
        return {"dataset_id": dataset_id, "layer": layer, "status": "error", "error": last_err}
    except Exception as exc:  # noqa: BLE001
        return {"dataset_id": dataset_id, "layer": layer, "status": "error", "error": str(exc)[:400]}
    finally:
        tmp_path.unlink(missing_ok=True)


def upload_manifest(prefix: str) -> None:
    if not MANIFEST_PATH.is_file():
        return
    bucket_path = f"{prefix.rstrip('/')}/manifest.tsv"
    local_sz = MANIFEST_PATH.stat().st_size
    proc = subprocess.run(
        [manifold_bin(), "put", "--overwrite", str(MANIFEST_PATH), bucket_path],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"failed to upload manifest.tsv: {proc.stderr[-300:]}")
    remote_sz = manifold_get_file_size(bucket_path)
    if remote_sz != local_sz:
        raise RuntimeError(f"manifest.tsv size mismatch: local={local_sz} remote={remote_sz}")
    print(f"Uploaded and verified {bucket_path} ({local_sz:,} bytes)", flush=True)


def cmd_sync(args) -> int:
    layers = [x.strip() for x in args.layers.split(",") if x.strip()]
    ids = args.datasets if args.datasets else accepted_dataset_ids()
    prefix = args.prefix.rstrip("/")
    manifest = load_manifest()

    remote_by_layer: dict[str, dict[str, int]] = {}
    for layer in layers:
        layer_dir = f"{prefix}/{layer}"
        manifold_mkdir_p(layer_dir)
        remote_by_layer[layer] = manifold_list_sizes(layer_dir)
        print(f"[{layer}] {len(remote_by_layer[layer])} archives already present in {layer_dir}", flush=True)

    tasks = [(cid, layer) for layer in layers for cid in ids]
    print(f"Syncing {len(tasks)} tasks ({len(ids)} datasets x {layers}) with {args.workers} workers...", flush=True)

    counts = {"uploaded": 0, "skipped": 0, "missing_local": 0, "error": 0}
    total_archive = 0
    total_raw = 0
    errors = []
    started = time.monotonic()

    def _run(item: tuple[str, str]) -> dict:
        cid, layer = item
        return upload_one(
            cid,
            layer,
            prefix,
            remote_by_layer[layer],
            manifest,
            force=args.force,
            zstd_threads=args.zstd_threads,
            put_threads=args.put_threads,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for done, res in enumerate(pool.map(_run, tasks), 1):
            st = res["status"]
            counts[st] = counts.get(st, 0) + 1
            if st == "uploaded":
                total_archive += res.get("archive_bytes", 0)
                total_raw += res.get("raw_bytes", 0)
            elif st == "error":
                errors.append(res)
                print(f"ERROR [{res['layer']}] {res['dataset_id']}: {res['error']}", flush=True)
            if done % 25 == 0 or done == len(tasks):
                elapsed = time.monotonic() - started
                rate = (total_archive / 1e6 / elapsed) if elapsed > 0 else 0.0
                print(
                    f"progress {done}/{len(tasks)} ({elapsed:.0f}s): "
                    f"uploaded={counts['uploaded']} skipped={counts['skipped']} "
                    f"missing={counts['missing_local']} errors={counts['error']} | "
                    f"sent {total_archive/1e9:.2f} GB compressed ({total_raw/1e9:.2f} GB raw, {rate:.1f} MB/s)",
                    flush=True,
                )

    upload_manifest(prefix)
    if errors:
        print(f"FINISHED WITH {len(errors)} ERRORS", file=sys.stderr)
        return 1
    print("SYNC COMPLETE (0 errors)", flush=True)
    return 0


def cmd_verify(args) -> int:
    layers = [x.strip() for x in args.layers.split(",") if x.strip()]
    ids = args.datasets if args.datasets else accepted_dataset_ids()
    prefix = args.prefix.rstrip("/")
    manifest = load_manifest()

    all_ok = True
    for layer in layers:
        layer_dir = f"{prefix}/{layer}"
        remote = manifold_list_sizes(layer_dir)
        present = missing_remote = missing_local = mismatch = 0
        total_bytes = 0
        missing_list = []
        for cid in ids:
            has_local = bool(layer_rel_paths(cid, layer))
            fname = f"{cid}.tar.zst"
            rsz = remote.get(fname)
            if rsz is None or rsz <= 0:
                if has_local:
                    missing_remote += 1
                    missing_list.append(cid)
                    all_ok = False
                else:
                    missing_local += 1
                continue
            rec = manifest.get((cid, layer))
            if rec is not None and int(rec.get("archive_bytes") or 0) != rsz:
                mismatch += 1
                all_ok = False
                print(f"MISMATCH [{layer}] {cid}: manifest={rec.get('archive_bytes')} remote={rsz}")
                continue
            present += 1
            total_bytes += rsz
        print(
            f"[{layer}] verified={present}/{len(ids)} ({total_bytes/1e9:.2f} GB in Manifold) | "
            f"missing_remote={missing_remote} missing_local={missing_local} size_mismatch={mismatch}"
        )
        if missing_list:
            print(f"  missing_remote sample: {missing_list[:15]}")
    return 0 if all_ok else 1


def cmd_restore(args) -> int:
    layers = [x.strip() for x in args.layers.split(",") if x.strip()]
    prefix = args.prefix.rstrip("/")
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    for layer in layers:
        bucket_path = f"{prefix}/{layer}/{args.dataset_id}.tar.zst"
        tmp_path = STAGE_DIR / f"restore_{layer}_{args.dataset_id}.tar.zst"
        try:
            proc = subprocess.run(
                [manifold_bin(), "get", "--threads", "12", bucket_path, str(tmp_path)],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                print(f"ERROR manifold get {bucket_path}: {proc.stderr[-300:]}", file=sys.stderr)
                return 1
            remote_sz = manifold_get_file_size(bucket_path)
            local_sz = tmp_path.stat().st_size
            if remote_sz != local_sz:
                print(f"ERROR size mismatch for {bucket_path}: local={local_sz} remote={remote_sz}", file=sys.stderr)
                return 1
            zstd_proc = subprocess.Popen(["zstd", "-dc", str(tmp_path)], stdout=subprocess.PIPE)
            tar_proc = subprocess.Popen(["tar", "-C", str(DATA_ROOT), "-xf", "-"], stdin=zstd_proc.stdout)
            assert zstd_proc.stdout is not None
            zstd_proc.stdout.close()
            rc_tar = tar_proc.wait()
            rc_zstd = zstd_proc.wait()
            if rc_tar != 0 or rc_zstd != 0:
                print(f"ERROR extracting {bucket_path}: zstd={rc_zstd} tar={rc_tar}", file=sys.stderr)
                return 1
            print(f"Restored {bucket_path} ({local_sz:,} bytes) into {DATA_ROOT}")
        finally:
            tmp_path.unlink(missing_ok=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prefix", default=DEFAULT_PREFIX)
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("sync")
    s.add_argument("--layers", default="samples,downloads")
    s.add_argument("--datasets", nargs="*", default=[])
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--zstd-threads", type=int, default=4)
    s.add_argument("--put-threads", type=int, default=8)
    s.add_argument("--force", action="store_true")

    v = sub.add_parser("verify")
    v.add_argument("--layers", default="samples,downloads")
    v.add_argument("--datasets", nargs="*", default=[])

    r = sub.add_parser("restore")
    r.add_argument("dataset_id")
    r.add_argument("--layers", default="samples,downloads")

    args = parser.parse_args()
    return {"sync": cmd_sync, "verify": cmd_verify, "restore": cmd_restore}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
