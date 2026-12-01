#!/usr/bin/env python3
"""MegaScenes COLMAP descriptors.db.gz -> raw uint8 SIFT descriptor samples.

Pure standard library (gzip, sqlite3). Subcommands:

  plan     parse a saved S3 ListObjectsV2 XML page into the pinned sources.tsv
  check    validate one downloaded descriptors.db.gz (gzip, SQLite, schema, blobs)
  build    emit one uint8 sample per image (first IMAGE_CAP images per scene)
  verify   re-derive every sample from the downloads by a second query path
  selftest round-trip a synthetic descriptors database through both paths

MegaScenes splits each scene's COLMAP database into database.db and a gzip'd
SQLite database holding only COLMAP's `descriptors` table:
  CREATE TABLE descriptors (image_id INTEGER PRIMARY KEY NOT NULL,
    rows INTEGER NOT NULL, cols INTEGER NOT NULL, data BLOB, ...)
`data` is a row-major rows x cols uint8 matrix (COLMAP FeatureDescriptors,
one 128-D SIFT descriptor per keypoint). Bytes are copied unchanged.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
from collections import Counter
from pathlib import Path

DATASET_ID = "megascenes_colmap_sift_descriptors_u8"
SERIES = "sift_descriptors_u8"
DIM = 128
IMAGE_CAP = 8  # first 8 non-empty, non-duplicate images (by image_id) per scene
SELECT_COUNT = 48  # objects pinned, evenly spaced over the eligible sorted pool
POOL_MIN_BYTES = 1024  # excludes the 285-byte empty databases
POOL_MAX_BYTES = 16 * 1024 * 1024  # bounds the transfer (~half the non-empty objects)
BASE_URL = "https://megascenes.s3.us-west-2.amazonaws.com/"
KEY_RE = re.compile(r"^databases/descriptors/(\d{3})/(\d{3})/descriptors\.db\.gz$")
SOURCES_HEADER = ["key", "filename", "size_bytes", "md5", "last_modified", "url"]
SQLITE_MAGIC = b"SQLite format 3\x00"


# ---------------------------------------------------------------- helpers
def scene_name(key: str) -> str:
    m = KEY_RE.match(key)
    if not m:
        raise RuntimeError(f"unexpected key {key}")
    return f"{m.group(1)}_{m.group(2)}"


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != SOURCES_HEADER:
        raise RuntimeError("sources.tsv header mismatch")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != len(SOURCES_HEADER):
            raise RuntimeError(f"bad sources row: {line!r}")
        row = dict(zip(SOURCES_HEADER, parts))
        row["size_bytes"] = int(row["size_bytes"])
        rows.append(row)
    return rows


class GunzippedDb:
    """Context manager: gunzip a .db.gz to a temp file, open it read-only, delete after."""

    def __init__(self, gz_path: Path, tmp_dir: Path):
        self.gz_path = gz_path
        self.tmp_dir = tmp_dir
        self.path = None
        self.conn = None

    def __enter__(self) -> sqlite3.Connection:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(suffix=".db", dir=self.tmp_dir)
        self.path = Path(name)
        try:
            with os.fdopen(fd, "wb") as out, gzip.open(self.gz_path, "rb") as src:
                shutil.copyfileobj(src, out, 1 << 20)
            with open(self.path, "rb") as f:
                if f.read(16) != SQLITE_MAGIC:
                    raise ValueError(f"{self.gz_path.name}: gunzipped payload is not an SQLite database")
            self.conn = sqlite3.connect(f"file:{self.path}?mode=ro&immutable=1", uri=True)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self.conn

    def __exit__(self, *exc):
        if self.conn is not None:
            self.conn.close()
        if self.path is not None and self.path.exists():
            self.path.unlink()
        return False


def check_schema(conn: sqlite3.Connection, label: str) -> None:
    cols = [(r[1], r[2].upper()) for r in conn.execute("PRAGMA table_info(descriptors)")]
    want = [("image_id", "INTEGER"), ("rows", "INTEGER"), ("cols", "INTEGER"), ("data", "BLOB")]
    if cols != want:
        raise ValueError(f"{label}: descriptors schema {cols} != {want}")


def iter_images_ordered(conn: sqlite3.Connection, label: str):
    """Build path: one ordered scan. Yields (image_id, rows, data bytes)."""
    check_schema(conn, label)
    for image_id, rows, cols, data in conn.execute(
            "SELECT image_id, rows, cols, data FROM descriptors ORDER BY image_id"):
        yield validate_row(label, image_id, rows, cols, data)


def iter_images_by_id(conn: sqlite3.Connection, label: str):
    """Verify path: list IDs, sort in Python, then fetch each blob by primary key."""
    check_schema(conn, label)
    ids = sorted(r[0] for r in conn.execute("SELECT image_id FROM descriptors"))
    if len(set(ids)) != len(ids):
        raise ValueError(f"{label}: duplicate image_id")
    for image_id in ids:
        rows, cols, data = conn.execute(
            "SELECT rows, cols, data FROM descriptors WHERE image_id = ?", (image_id,)).fetchone()
        yield validate_row(label, image_id, rows, cols, data)


def validate_row(label, image_id, rows, cols, data):
    if not isinstance(image_id, int) or image_id < 1:
        raise ValueError(f"{label}: bad image_id {image_id!r}")
    if not isinstance(rows, int) or rows < 0:
        raise ValueError(f"{label}: image {image_id} bad rows {rows!r}")
    if data is None:
        data = b""
    if not isinstance(data, bytes):
        raise ValueError(f"{label}: image {image_id} data is {type(data).__name__}, not BLOB")
    if rows > 0 and cols != DIM:
        raise ValueError(f"{label}: image {image_id} cols={cols}, expected {DIM}")
    if len(data) != rows * (cols if rows else 0):
        raise ValueError(f"{label}: image {image_id} blob {len(data)} bytes != rows*cols {rows}*{cols}")
    return image_id, rows, data


# ---------------------------------------------------------------- plan
def cmd_plan(args) -> None:
    pattern = re.compile(
        r"<Contents><Key>([^<]*)</Key><LastModified>([^<]*)</LastModified>"
        r"<ETag>&quot;([^&]*)&quot;</ETag><Size>(\d+)</Size>"
    )
    listed = []
    for page in args.pages:
        text = Path(page).read_text(encoding="utf-8")
        if "<IsTruncated>false</IsTruncated>" not in text and len(args.pages) == 1:
            raise RuntimeError("single listing page is truncated")
        for key, modified, etag, size in pattern.findall(text):
            if KEY_RE.match(key):
                listed.append((key, modified, etag, int(size)))
    listed.sort()
    if len({r[0] for r in listed}) != len(listed):
        raise RuntimeError("duplicate keys in listing")
    pool = [r for r in listed if POOL_MIN_BYTES < r[3] <= POOL_MAX_BYTES]
    if len(pool) < SELECT_COUNT:
        raise RuntimeError(f"eligible pool {len(pool)} < {SELECT_COUNT}")
    picked = [pool[(i * len(pool)) // SELECT_COUNT] for i in range(SELECT_COUNT)]
    out = ["\t".join(SOURCES_HEADER)]
    for key, modified, etag, size in picked:
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise RuntimeError(f"{key}: multipart ETag {etag}; MD5 not available")
        out.append("\t".join([key, scene_name(key) + ".descriptors.db.gz", str(size), etag,
                              modified, BASE_URL + key]))
    Path(args.out).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listed={len(listed)} empty_or_tiny={sum(1 for r in listed if r[3] <= POOL_MIN_BYTES)} "
          f"pool={len(pool)} picked={len(picked)} bytes={sum(r[3] for r in picked)}")


# ---------------------------------------------------------------- check
def cmd_check(args) -> None:
    path = Path(args.file)
    label = path.name
    with GunzippedDb(path, Path(args.tmp_dir)) as conn:
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError(f"{label}: SQLite quick_check failed")
        images = nonempty = keypoints = 0
        for _image_id, rows, _data in iter_images_ordered(conn, label):
            images += 1
            keypoints += rows
            nonempty += rows > 0
    if nonempty == 0:
        raise ValueError(f"{label}: no image has descriptors")
    print(f"ok images={images} nonempty={nonempty} keypoints={keypoints}")


# ---------------------------------------------------------------- build / verify
def derive(data_root: Path, sources: list[dict], write: bool):
    download_dir = data_root / "downloads" / DATASET_ID / "descriptors"
    tmp_dir = data_root / "tmp" / DATASET_ID
    sample_root = data_root / "samples" / DATASET_ID / SERIES
    records = []
    hist = Counter()
    stats = {"source_count": 0, "source_bytes": 0, "image_cap_per_scene": IMAGE_CAP,
             "images_in_sources": 0, "empty_images_skipped": 0, "duplicate_images_skipped": [],
             "images_beyond_cap": 0, "scenes": []}
    seen: dict[str, str] = {}
    for src in sources:
        path = download_dir / src["filename"]
        if path.stat().st_size != src["size_bytes"]:
            raise RuntimeError(f"size mismatch {src['filename']}")
        md5 = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                md5.update(chunk)
        if md5.hexdigest() != src["md5"]:
            raise RuntimeError(f"md5 mismatch {src['filename']}")
        stats["source_count"] += 1
        stats["source_bytes"] += src["size_bytes"]
        scene = scene_name(src["key"])
        scene_stats = {"scene": scene, "images": 0, "empty": 0, "kept": 0}
        with GunzippedDb(path, tmp_dir) as conn:
            it = iter_images_ordered(conn, scene) if write else iter_images_by_id(conn, scene)
            for image_id, rows, data in it:
                scene_stats["images"] += 1
                if rows == 0:
                    scene_stats["empty"] += 1
                    continue
                if scene_stats["kept"] >= IMAGE_CAP:
                    stats["images_beyond_cap"] += 1
                    continue
                name = f"{scene}_img{image_id:06d}"
                digest = hashlib.sha256(data).hexdigest()
                if digest in seen:
                    stats["duplicate_images_skipped"].append({"sample": name, "same_as": seen[digest]})
                    continue
                lo, hi = min(data), max(data)
                if lo == hi:
                    raise RuntimeError(f"constant descriptor matrix {name}")
                seen[digest] = name
                scene_stats["kept"] += 1
                hist.update(data)
                rel = Path("samples") / DATASET_ID / SERIES / f"{name}.bin"
                out = data_root / rel
                if write:
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(data)
                else:
                    if not out.is_file():
                        raise RuntimeError(f"missing sample {rel}")
                    if hashlib.sha256(out.read_bytes()).hexdigest() != digest:
                        raise RuntimeError(f"sample bytes differ from source-derived values: {rel}")
                records.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES,
                    "sample_path": rel.as_posix(),
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(data),
                    "value_count": len(data),
                    "shape": [rows, DIM],
                    "source_key": src["key"],
                    "source_md5": src["md5"],
                    "image_id": image_id,
                    "keypoints": rows,
                    "zero_count": data.count(0),
                    "min": lo,
                    "max": hi,
                    "sha256": digest,
                })
        stats["images_in_sources"] += scene_stats["images"]
        stats["empty_images_skipped"] += scene_stats["empty"]
        if scene_stats["kept"] == 0:
            raise RuntimeError(f"scene {scene} produced no samples")
        stats["scenes"].append(scene_stats)
    total_values = sum(r["value_count"] for r in records)
    stats[SERIES] = {"samples": len(records), "values": total_values, "bytes": total_values,
                     "keypoints": sum(r["keypoints"] for r in records)}
    stats["value_histogram"] = [hist.get(v, 0) for v in range(256)]
    stats["zero_fraction"] = round(hist.get(0, 0) / total_values, 6) if total_values else 0.0
    expected = {r["sample_path"] for r in records}
    if write:
        for f in sorted(sample_root.glob("*.bin")):
            if f.relative_to(data_root).as_posix() not in expected:
                f.unlink()
    else:
        present = {f.relative_to(data_root).as_posix() for f in sample_root.glob("*.bin")}
        if present != expected:
            raise RuntimeError(f"sample tree has unexpected files: {sorted(present - expected)[:5]}")
    return records, stats


def cmd_build_verify(args, write: bool) -> None:
    data_root = (Path(args.repo_root) / args.data_dir).resolve()
    sources = read_sources(Path(args.sources))
    if len(sources) != args.expect_files:
        raise RuntimeError(f"expected {args.expect_files} sources, got {len(sources)}")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    records, stats = derive(data_root, sources, write)
    if write:
        index_path.parent.mkdir(parents=True, exist_ok=True)
        stats_path.parent.mkdir(parents=True, exist_ok=True)
        index_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")
        stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        verb = "built"
    else:
        existing = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if existing != records:
            raise RuntimeError("sample index differs from fresh source-derived records")
        if json.loads(stats_path.read_text(encoding="utf-8")) != stats:
            raise RuntimeError("ingest stats differ from fresh source-derived stats")
        if args.manifest:
            import tomllib
            manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
            for series in manifest["series"]:
                got = stats.get(series["id"])
                if got is None:
                    raise RuntimeError(f"manifest series {series['id']} not produced")
                if series["sample_count"] != got["samples"] or series["total_size_bytes"] != got["bytes"]:
                    raise RuntimeError(f"manifest counts for {series['id']} != realized {got}")
        verb = "verified"
    counts = sorted(r["value_count"] for r in records)
    median = counts[len(counts) // 2] if counts else 0
    if median < 1000:
        raise RuntimeError(f"median sample value count {median} < 1000")
    print(f"{verb} sources={stats['source_count']} images_in_sources={stats['images_in_sources']} "
          f"empty_skipped={stats['empty_images_skipped']} beyond_cap={stats['images_beyond_cap']} "
          f"duplicates={len(stats['duplicate_images_skipped'])} {SERIES}={stats[SERIES]} "
          f"median_values={median} min_values={counts[0] if counts else 0} max_values={counts[-1] if counts else 0} "
          f"zero_fraction={stats['zero_fraction']}")


# ---------------------------------------------------------------- selftest
def cmd_selftest(_args) -> None:
    import random
    rng = random.Random(11)
    work = Path(tempfile.mkdtemp(prefix="msdesc_selftest_"))
    try:
        db = work / "d.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE images (image_id INTEGER PRIMARY KEY NOT NULL)")
        conn.execute("CREATE TABLE descriptors   (image_id  INTEGER  PRIMARY KEY  NOT NULL,"
                     "    rows      INTEGER               NOT NULL,    cols      INTEGER"
                     "               NOT NULL,    data      BLOB,FOREIGN KEY(image_id) "
                     "REFERENCES images(image_id) ON DELETE CASCADE)")
        expect = {}
        for image_id in (7, 2, 5, 9):  # inserted out of order on purpose
            rows = 0 if image_id == 5 else rng.randint(3, 40)
            data = bytes(rng.randrange(256) for _ in range(rows * DIM))
            expect[image_id] = (rows, data)
            conn.execute("INSERT INTO descriptors VALUES (?,?,?,?)",
                         (image_id, rows, DIM if rows else 0, data))
        conn.commit()
        conn.close()
        gz = work / "d.db.gz"
        with open(db, "rb") as f, gzip.open(gz, "wb") as g:
            g.write(f.read())
        tmp = work / "tmp"
        for reader in (iter_images_ordered, iter_images_by_id):
            with GunzippedDb(gz, tmp) as c:
                got = list(reader(c, "selftest"))
            assert [g[0] for g in got] == [2, 5, 7, 9], got
            for image_id, rows, data in got:
                assert (rows, data) == expect[image_id]
        assert not any(tmp.iterdir()), "temp database not removed"
        # A blob whose length disagrees with rows*cols must be rejected.
        try:
            validate_row("bad", 3, 2, DIM, b"\x01" * (DIM * 2 - 1))
        except ValueError:
            pass
        else:
            raise AssertionError("short blob accepted")
        try:
            validate_row("bad", 3, 2, 64, b"\x01" * 128)
        except ValueError:
            pass
        else:
            raise AssertionError("cols != 128 accepted")
        # Non-SQLite gzip payload must be rejected.
        bogus = work / "bogus.db.gz"
        with gzip.open(bogus, "wb") as g:
            g.write(b"<Error>AccessDenied</Error>" + b"\0" * 64)
        try:
            with GunzippedDb(bogus, tmp):
                pass
        except ValueError:
            pass
        else:
            raise AssertionError("non-SQLite payload accepted")
        assert not any(tmp.iterdir()), "temp database not removed after failure"
        assert struct.unpack("<4B", bytes([0, 1, 254, 255])) == (0, 1, 254, 255)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("selftest ok")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--out", required=True)
    p.add_argument("pages", nargs="+")
    p = sub.add_parser("check")
    p.add_argument("--tmp-dir", required=True)
    p.add_argument("file")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        p.add_argument("--expect-files", type=int, required=True)
        p.add_argument("--manifest")
    sub.add_parser("selftest")
    args = parser.parse_args()
    if args.cmd == "plan":
        cmd_plan(args)
    elif args.cmd == "check":
        cmd_check(args)
    elif args.cmd == "build":
        cmd_build_verify(args, True)
    elif args.cmd == "verify":
        cmd_build_verify(args, False)
    else:
        cmd_selftest(args)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, AssertionError, OSError, sqlite3.Error, EOFError, gzip.BadGzipFile) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
