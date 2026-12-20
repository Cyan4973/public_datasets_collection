#!/usr/bin/env python3
"""SuperTux level (.stl) solid-tilemap extraction, pure standard library.

Subcommands
  selftest                 parse synthetic levels and check every rule
  build   --downloads D --files F --data-root R
  verify  --downloads D --files F --data-root R --manifest M

The level format is the SuperTux "supertux-level" s-expression document
(version 3). This module walks the s-expression tree; it never regexes the
whole file. Only (tilemap ...) lists that are direct children of a
(sector ...) list and carry (solid #t) are emitted. Their (tiles ...) list is
run-length decoded (a negative integer -n repeats the next value n times),
checked against width*height and the uint16 range, and the solid tilemaps of
one level are concatenated in file order (sector order, then tilemap order)
into one little-endian uint16 sample.

verify re-derives every sample with an independent bracket scanner (no shared
tokenizer or tree walker) and compares bytes, hashes and the index.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "supertux_level_solid_tilemap_tile_ids_u16"
SERIES_ID = "solid_tile_ids_u16"
PINNED_COMMIT = "12c499b8bdc5bb6158f819d61e2db105f82a4b08"
ALLOWED_DIRS = ("world1", "world2", "bonus1", "revenge_in_redmond", "misc")
MIN_SOLID_CELLS = 1000

# Exact license strings found in the pinned levels and how they are taken.
# Anything else (GPL-only, missing, unknown) is excluded and logged.
LICENSE_POLICY = {
    "CC-BY-SA 4.0 International": ("CC-BY-SA-4.0", "single CC BY-SA 4.0 grant"),
    "GPL 2+ / CC-by-sa 3.0": (
        "CC-BY-SA-3.0",
        "dual GPL-2.0-or-later / CC BY-SA 3.0; the CC BY-SA 3.0 option is taken",
    ),
}
# Fallback pattern for CC grants in strings not in the table above.
CC_PATTERN = re.compile(r"\bCC[- ]?(BY([- ]?SA)?|0)\b", re.IGNORECASE)


class SexpError(ValueError):
    pass


class Symbol(str):
    """An s-expression symbol (distinct from a quoted string)."""


# --------------------------------------------------------------------------
# Tokenizer + tree builder (build path)
# --------------------------------------------------------------------------

_TOKEN = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<comment>;[^\n]*)
    | (?P<open>\()
    | (?P<close>\))
    | (?P<string>"(?:[^"\\]|\\.)*")
    | (?P<atom>[^\s()";]+)
    """,
    re.VERBOSE | re.DOTALL,
)
_INT = re.compile(r"[+-]?[0-9]+\Z")
_REAL = re.compile(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_ESC = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}


def _unescape(body: str) -> str:
    out = []
    i = 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            out.append(_ESC.get(body[i + 1], body[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def parse_sexp(text: str) -> list:
    """Return the list of top-level s-expression values in ``text``."""
    stack: list[list] = [[]]
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if m is None:
            raise SexpError(f"unterminated string or bad token at offset {pos}")
        pos = m.end()
        kind = m.lastgroup
        if kind in ("ws", "comment"):
            continue
        if kind == "open":
            stack.append([])
        elif kind == "close":
            if len(stack) == 1:
                raise SexpError(f"unbalanced ')' at offset {m.start()}")
            done = stack.pop()
            stack[-1].append(done)
        elif kind == "string":
            stack[-1].append(_unescape(m.group()[1:-1]))
        else:
            tok = m.group()
            if _INT.match(tok):
                stack[-1].append(int(tok))
            elif _REAL.match(tok):
                stack[-1].append(float(tok))
            elif tok == "#t":
                stack[-1].append(True)
            elif tok == "#f":
                stack[-1].append(False)
            else:
                stack[-1].append(Symbol(tok))
    if len(stack) != 1:
        raise SexpError("unbalanced '(' at end of document")
    return stack[0]


def head(node) -> str | None:
    if isinstance(node, list) and node and isinstance(node[0], Symbol):
        return str(node[0])
    return None


def children(node: list, name: str) -> list[list]:
    return [c for c in node[1:] if head(c) == name]


def single(node: list, name: str, required: bool = True):
    found = children(node, name)
    if len(found) > 1:
        raise SexpError(f"({head(node)}) has {len(found)} ({name}) entries")
    if not found:
        if required:
            raise SexpError(f"({head(node)}) lacks ({name})")
        return None
    return found[0]


def scalar(node: list, name: str, kinds, required: bool = True, default=None):
    item = single(node, name, required)
    if item is None:
        return default
    if len(item) != 2:
        raise SexpError(f"({name}) must hold exactly one value, got {len(item) - 1}")
    value = item[1]
    # Translatable strings: (name (_ "text"))
    if isinstance(value, list) and head(value) == "_" and len(value) == 2:
        value = value[1]
    if isinstance(value, bool) and bool not in kinds:
        raise SexpError(f"({name}) has unexpected boolean")
    if not isinstance(value, kinds):
        raise SexpError(f"({name}) has unexpected value type {type(value).__name__}")
    return value


def count_heads(node, name: str) -> int:
    total = 0
    if isinstance(node, list):
        if head(node) == name:
            total += 1
        for c in node:
            if isinstance(c, list):
                total += count_heads(c, name)
    return total


def rle_decode(tokens: list) -> list[int]:
    out: list[int] = []
    i = 0
    n = len(tokens)
    while i < n:
        v = tokens[i]
        if isinstance(v, bool) or not isinstance(v, int):
            raise SexpError(f"non-integer tile token {v!r} at position {i}")
        if v < 0:
            if i + 1 >= n:
                raise SexpError("RLE run length at end of tile list")
            nxt = tokens[i + 1]
            if isinstance(nxt, bool) or not isinstance(nxt, int) or nxt < 0:
                raise SexpError(f"RLE run of {-v} followed by invalid value {nxt!r}")
            out.extend([nxt] * (-v))
            i += 2
        else:
            out.append(v)
            i += 1
    return out


def classify_license(text: str | None) -> tuple[str | None, str]:
    if text is None:
        return None, "missing license field"
    if text in LICENSE_POLICY:
        return LICENSE_POLICY[text]
    # Unknown wording: only a plain CC grant is kept; anything mentioning
    # GPL without a CC option or with no CC token is dropped.
    if CC_PATTERN.search(text):
        return None, f"unpinned CC wording {text!r}; excluded pending review"
    return None, f"non-CC license {text!r}"


def extract_level(text: str) -> dict:
    """Parse one level document and return metadata plus solid tilemaps."""
    top = parse_sexp(text)
    if len(top) != 1 or head(top[0]) != "supertux-level":
        raise SexpError("document is not a single (supertux-level ...) list")
    root = top[0]
    version = scalar(root, "version", (int,))
    if version != 3:
        raise SexpError(f"unsupported supertux-level version {version}; expected 3")
    name = scalar(root, "name", (str,), required=False, default="")
    author = scalar(root, "author", (str,), required=False, default=None)
    license_text = scalar(root, "license", (str,), required=False, default=None)

    sectors = children(root, "sector")
    if not sectors:
        raise SexpError("level has no (sector ...)")
    direct_tilemaps = 0
    tilemaps = []
    for s_idx, sector in enumerate(sectors):
        sector_name = scalar(sector, "name", (str,), required=False, default="")
        for t_idx, tm in enumerate(children(sector, "tilemap")):
            direct_tilemaps += 1
            solid = scalar(tm, "solid", (bool,), required=False, default=False)
            width = scalar(tm, "width", (int,))
            height = scalar(tm, "height", (int,))
            tiles_node = single(tm, "tiles")
            if width < 0 or height < 0:
                raise SexpError(f"negative tilemap size {width}x{height}")
            entry = {
                "sector_index": s_idx,
                "sector": sector_name,
                "tilemap_index": t_idx,
                "name": scalar(tm, "name", (str,), required=False, default=""),
                "solid": bool(solid),
                "width": width,
                "height": height,
                "z_pos": scalar(tm, "z-pos", (int, float), required=False, default=0),
                "has_path": bool(
                    single(tm, "path", required=False) is not None
                    or single(tm, "path-ref", required=False) is not None
                ),
            }
            if solid:
                cells = rle_decode(tiles_node[1:])
                if len(cells) != width * height:
                    raise SexpError(
                        f"sector {s_idx} tilemap {t_idx}: decoded {len(cells)} cells != "
                        f"{width}x{height}"
                    )
                if cells and max(cells) > 0xFFFF:
                    raise SexpError(f"tile id {max(cells)} exceeds uint16")
                entry["cells"] = cells
            tilemaps.append(entry)
    total = count_heads(root, "tilemap")
    if total != direct_tilemaps:
        raise SexpError(
            f"{total - direct_tilemaps} (tilemap) lists outside sector direct children"
        )
    return {
        "version": version,
        "name": name,
        "author": author,
        "license": license_text,
        "sector_count": len(sectors),
        "tilemaps": tilemaps,
    }


# --------------------------------------------------------------------------
# Independent scanner (verify path): bracket matching on raw text
# --------------------------------------------------------------------------

def _scan_lists(text: str):
    """Yield (start, end, depth) of every parenthesised list, skipping strings
    and comments. Written separately from parse_sexp on purpose."""
    stack = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            if i >= n:
                raise ValueError("unterminated string")
        elif c == ";":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        elif c == "(":
            stack.append(i)
        elif c == ")":
            if not stack:
                raise ValueError("unbalanced )")
            start = stack.pop()
            yield start, i + 1, len(stack)
        i += 1
    if stack:
        raise ValueError("unbalanced (")


def _list_head(text: str, start: int) -> str:
    m = re.compile(r"\(\s*([^\s()\"]+)").match(text, start)
    return m.group(1) if m else ""


def independent_solid_cells(text: str) -> list[list[int]]:
    """Return decoded solid tilemaps in file order using raw-text scanning."""
    spans = sorted(_scan_lists(text))
    by_start = {s: (e, d) for s, e, d in spans}
    # depth: 0 = supertux-level, 1 = sector, 2 = tilemap, 3 = tilemap fields
    tilemaps = [(s, e) for s, e, d in spans if d == 2 and _list_head(text, s) == "tilemap"]
    stray = [s for s, e, d in spans if d != 2 and _list_head(text, s) == "tilemap"]
    if stray:
        raise ValueError(f"{len(stray)} tilemap lists at unexpected depth")
    out = []
    for s, e in tilemaps:
        fields = {}
        for fs, (fe, fd) in by_start.items():
            if s < fs < e and fd == 3:
                key = _list_head(text, fs)
                fields.setdefault(key, []).append(text[fs + 1 : fe - 1].split(None, 1))
        solid = fields.get("solid", [["solid", "#f"]])
        if len(solid) != 1:
            raise ValueError("duplicate solid field")
        if solid[0][1].strip() != "#t":
            continue
        w = int(fields["width"][0][1])
        h = int(fields["height"][0][1])
        toks = fields["tiles"][0][1].split() if len(fields["tiles"][0]) > 1 else []
        cells: list[int] = []
        it = iter(toks)
        for tok in it:
            v = int(tok)
            if v < 0:
                cells.extend([int(next(it))] * (-v))
            else:
                cells.append(v)
        if len(cells) != w * h:
            raise ValueError("independent decode length mismatch")
        out.append(cells)
    return out


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def read_files_tsv(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        rel, size, blob, sha = line.split("\t")
        rows.append({"path": rel, "size": int(size), "git_blob_sha1": blob, "sha256": sha})
    return rows


def sample_name(rel: str) -> str:
    d, f = rel.split("/")
    return f"{d}__{f[:-4]}.u16le.bin"


def to_bytes(cells: list[int]) -> bytes:
    arr = array.array("H", cells)
    if arr.itemsize != 2:
        raise SystemExit("array('H') is not 16-bit on this platform")
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def stats_of(cells: list[int]) -> dict:
    zeros = cells.count(0)
    return {
        "min": min(cells),
        "max": max(cells),
        "distinct_values": len(set(cells)),
        "zero_fraction": round(zeros / len(cells), 6),
        "nonzero_above_255_fraction": round(
            sum(1 for v in cells if v > 255) / max(1, len(cells) - zeros), 6
        ),
    }


def load_level(downloads: Path, row: dict) -> str:
    p = downloads / "levels" / row["path"]
    raw = p.read_bytes()
    if len(raw) != row["size"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise SystemExit(f"FATAL: local file does not match pin: {p}")
    return raw.decode("utf-8")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    files = read_files_tsv(Path(args.files))
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (samples_dir, index_path.parent, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()

    index_rows = []
    excluded = []
    attribution = []
    for row in sorted(files, key=lambda r: r["path"]):
        rel = row["path"]
        if rel.split("/")[0] not in ALLOWED_DIRS or not rel.endswith(".stl"):
            raise SystemExit(f"FATAL: pinned file outside allowed scope: {rel}")
        level = extract_level(load_level(downloads, row))
        spdx, note = classify_license(level["license"])
        if spdx is None:
            excluded.append({"path": rel, "reason": note, "license": level["license"]})
            print(f"exclude {rel}: {note}")
            continue
        solid = [t for t in level["tilemaps"] if t["solid"]]
        cells: list[int] = []
        layout = []
        for t in solid:
            layout.append({k: t[k] for k in (
                "sector_index", "sector", "tilemap_index", "name", "width", "height",
                "z_pos", "has_path")} | {"offset_values": len(cells)})
            cells.extend(t["cells"])
        if len(cells) < MIN_SOLID_CELLS or not any(cells):
            reason = f"solid layers hold {len(cells)} cells, nonzero={any(cells)}"
            excluded.append({"path": rel, "reason": reason, "license": level["license"]})
            print(f"exclude {rel}: {reason}")
            continue
        payload = to_bytes(cells)
        out = samples_dir / sample_name(rel)
        out.write_bytes(payload)
        st = stats_of(cells)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(cells),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_path": f"data/levels/{rel}",
            "source_commit": PINNED_COMMIT,
            "source_sha256": row["sha256"],
            "level_name": level["name"],
            "author": level["author"],
            "license_string": level["license"],
            "license_taken": spdx,
            "license_note": note,
            "sector_count": level["sector_count"],
            "tilemap_count_all": len(level["tilemaps"]),
            "solid_tilemap_count": len(solid),
            "solid_tilemaps": layout,
            **st,
        })
        attribution.append({
            "source_path": f"data/levels/{rel}",
            "level_name": level["name"],
            "author": level["author"],
            "license_string": level["license"],
            "license_taken": spdx,
        })
        print(f"sample {rel}: values={len(cells)} solid_tilemaps={len(solid)} "
              f"zero={st['zero_fraction']:.3f} max={st['max']} license={spdx}")

    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    agg = hashlib.sha256()
    for r in index_rows:
        agg.update(r["sha256"].encode())
    zeros = sum(r["zero_fraction"] * r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "source_commit": PINNED_COMMIT,
        "pinned_files": len(files),
        "sample_count": len(index_rows),
        "excluded": excluded,
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "aggregate_sha256": agg.hexdigest(),
        "overall_zero_fraction": round(zeros / max(1, total_values), 6),
        "license_counts": {
            k: sum(1 for r in index_rows if r["license_taken"] == k)
            for k in sorted({r["license_taken"] for r in index_rows})
        },
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    (filtered_dir / "attribution.json").write_text(json.dumps(attribution, indent=2) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, indent=2))
    print(f"excluded={len(excluded)}")
    return 0


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------

def cmd_verify(args) -> int:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    files = read_files_tsv(Path(args.files))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l]
    by_path = {r["source_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("FATAL: duplicate source_path in index")

    expected_paths = set()
    for frow in sorted(files, key=lambda r: r["path"]):
        rel = frow["path"]
        text = load_level(downloads, frow)
        lic = re.search(r'^\s*\(license\s+"((?:[^"\\]|\\.)*)"\s*\)', text, re.MULTILINE)
        lic_text = lic.group(1) if lic else None
        if not re.match(r'\s*\(supertux-level\s+\(version\s+3\s*\)', text):
            raise SystemExit(f"FATAL: {rel} is not a version-3 supertux-level")
        cells_by_tm = independent_solid_cells(text)
        cells = [v for tm in cells_by_tm for v in tm]
        keep = (
            lic_text in LICENSE_POLICY
            and len(cells) >= MIN_SOLID_CELLS
            and any(cells)
        )
        key = f"data/levels/{rel}"
        if not keep:
            if key in by_path:
                raise SystemExit(f"FATAL: {rel} should be excluded but is indexed")
            continue
        expected_paths.add(key)
        r = by_path.get(key)
        if r is None:
            raise SystemExit(f"FATAL: {rel} missing from index")
        if max(cells) > 0xFFFF:
            raise SystemExit(f"FATAL: {rel} tile id exceeds uint16")
        payload = to_bytes(cells)
        disk = (data_root / r["sample_path"]).read_bytes()
        if disk != payload:
            raise SystemExit(f"FATAL: {rel} sample bytes differ from independent decode")
        if hashlib.sha256(disk).hexdigest() != r["sha256"]:
            raise SystemExit(f"FATAL: {rel} sha256 mismatch")
        if (r["value_count"], r["sample_size_bytes"]) != (len(cells), 2 * len(cells)):
            raise SystemExit(f"FATAL: {rel} index counts mismatch")
        layout = r["solid_tilemaps"]
        if len(layout) != len(cells_by_tm):
            raise SystemExit(f"FATAL: {rel} solid tilemap count mismatch")
        off = 0
        for tm, cm in zip(layout, cells_by_tm):
            if tm["offset_values"] != off or tm["width"] * tm["height"] != len(cm):
                raise SystemExit(f"FATAL: {rel} tilemap layout mismatch")
            off += len(cm)
        if r["license_string"] != lic_text or r["license_taken"] != LICENSE_POLICY[lic_text][0]:
            raise SystemExit(f"FATAL: {rel} license record mismatch")
        if len(set(cells)) < 2:
            raise SystemExit(f"FATAL: {rel} constant sample")
        for k, v in stats_of(cells).items():
            if r[k] != v:
                raise SystemExit(f"FATAL: {rel} stat {k} mismatch {r[k]} != {v}")
        for key_ in ("dataset_id", "series_id", "numeric_kind", "bit_width",
                     "endianness", "element_size_bytes"):
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                    "bit_width": 16, "endianness": "little", "element_size_bytes": 2}[key_]
            if r[key_] != want:
                raise SystemExit(f"FATAL: {rel} index field {key_}={r[key_]!r}")

    if set(by_path) != expected_paths:
        raise SystemExit(f"FATAL: index has unexpected rows: {sorted(set(by_path) - expected_paths)}")
    on_disk = sorted(p.name for p in samples_dir.glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("FATAL: sample directory contents differ from index")

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("FATAL: manifest series missing")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"FATAL: manifest claims {series[0]['sample_count']} samples / "
            f"{series[0]['total_size_bytes']} bytes; realized {len(rows)} / {total_bytes}"
        )
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (
        counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total_values < 10000 or median < 1000:
        raise SystemExit("FATAL: below acceptance floor")
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate sample payloads")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"median_values={median}")
    return 0


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

SYNTH = r'''; comment with (parens) and "quotes"
(supertux-level
  (version 3)
  (name (_ "Synth (test)"))
  (author "A \"B\" C")
  (license "CC-BY-SA 4.0 International")
  (sector
    (name "main")
    (scripted-object (script "a(\") ; b"))
    (tilemap (solid #f) (width 2) (height 2) (tiles 5 6 7 8))
    (tilemap
      (handle (offset_x 0))
      (solid #t) (z-pos 0) (name "solid") (width 4) (height 3)
      (tiles -5 0 300 7935 -3 1 65535 0))
    (tilemap (solid #t) (path-ref "p") (width 2) (height 1) (tiles 9 10))
  )
  (sector (name "two")
    (tilemap (solid #t) (width 3) (height 1) (tiles -3 0))
  )
)
'''


def cmd_selftest(_args) -> int:
    lvl = extract_level(SYNTH)
    assert lvl["name"] == "Synth (test)", lvl["name"]
    assert lvl["author"] == 'A "B" C', lvl["author"]
    solid = [t for t in lvl["tilemaps"] if t["solid"]]
    got = [t["cells"] for t in solid]
    want = [[0, 0, 0, 0, 0, 300, 7935, 1, 1, 1, 65535, 0], [9, 10], [0, 0, 0]]
    assert got == want, got
    indep = independent_solid_cells(SYNTH)
    assert indep == got, (indep, got)
    assert solid[1]["has_path"] and not solid[0]["has_path"]
    assert to_bytes([1, 256, 65535]) == b"\x01\x00\x00\x01\xff\xff"
    for bad, msg in [
        (SYNTH.replace("(version 3)", "(version 2)"), "version"),
        (SYNTH.replace("(tiles 9 10)", "(tiles 9)"), "length"),
        (SYNTH.replace("(tiles 9 10)", "(tiles 9 65536)"), "uint16"),
        (SYNTH.replace("(tiles 9 10)", "(tiles -2 -1)"), "rle"),
        (SYNTH.replace("(tiles 9 10)", "(tiles 9 1.5)"), "int"),
        (SYNTH.replace('(sector (name "two")', '(sector (name "two") (foo (tilemap (solid #t) (width 1) (height 1) (tiles 1)))'), "nested"),
        (SYNTH + ")", "balance"),
    ]:
        try:
            extract_level(bad)
        except SexpError:
            continue
        raise AssertionError(f"selftest: {msg} case was not rejected")
    assert classify_license("GPL 2+ / CC-by-sa 3.0")[0] == "CC-BY-SA-3.0"
    assert classify_license("GPL 2+")[0] is None
    assert classify_license(None)[0] is None
    print("selftest_ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--files", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
