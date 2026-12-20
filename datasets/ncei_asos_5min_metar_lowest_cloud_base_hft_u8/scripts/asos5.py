#!/usr/bin/env python3
"""NOAA NCEI ASOS 5-minute (DSI 6401) lowest cloud-layer base height, uint8.

Subcommands:
  validate  semantic check of downloaded station-month files (download.sh)
  build     parse files, emit one uint8 sample per station-month + index
  verify    independently re-derive every sample and check index/manifest

Pure standard library. Value convention (per 5-minute report):
  0..254  base of the lowest reported sky-condition layer (FEW/SCT/BKN/OVC/VV)
          in hundreds of feet, exactly the 3-digit METAR code
  255     derived sentinel: no layer reported (CLR/SKC), or the lowest layer
          is above 25,400 ft (code > 254; counted separately)
Reports with no sky-condition group and no CLR/SKC (sensor missing, garbled or
truncated), or whose lowest group has an unknown height (FEW/// etc.), are
missing and dropped (counted per sample).
"""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "ncei_asos_5min_metar_lowest_cloud_base_hft_u8"
SERIES_ID = "lowest_cloud_base_hft_u8"
CLR_SENTINEL = 255
MIN_VALUES = 1000
MAX_SINGLE_VALUE_SHARE = 0.80
MAX_NONSTRUCTURAL_SHARE = 0.05

SKY_RE = re.compile(r"^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU|///)?$")
ZTIME_RE = re.compile(r"^\d{6}Z$")


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        assert header == ["station", "month", "filename", "size_bytes", "last_modified", "url"], header
        for line in fh:
            if not line.strip():
                continue
            station, month, filename, size, modified, url = line.rstrip("\n").split("\t")
            rows.append({"station": station, "month": month, "filename": filename,
                         "size_bytes": int(size), "url": url})
    return rows


def file_path(download_dir, row):
    return Path(download_dir) / row["month"] / row["filename"]


# ---------------------------------------------------------------------------
# build-side parser (token based)
# ---------------------------------------------------------------------------

def structural(line, station, yyyymm):
    """Return (lst_key, body) for a structural record, else None."""
    if len(line) < 40 or not line.isascii() or not line.isprintable():
        return None
    if not line[0:5].isdigit() or line[5:9] != station:
        return None
    key = line[13:25]
    if not key.isdigit() or key[0:6] != yyyymm:
        return None
    i = line.find(" 5-MIN ")
    if i < 0:
        return None
    body = line[i + 7:]
    j = body.find(" RMK")
    if j >= 0:
        body = body[:j]
    toks = body.split()
    if len(toks) < 2 or toks[0] != station or not ZTIME_RE.match(toks[1]):
        return None
    return key, toks[2:]


def sky_outcome(toks):
    """('layer', h) | ('clr', None) | ('unknown', None) | ('none', None)."""
    for t in toks:
        m = SKY_RE.match(t)
        if m:
            if m.group(2) == "///":
                return "unknown", None
            return "layer", int(m.group(2))
    for t in toks:
        if t == "CLR" or t == "SKC":
            return "clr", None
    return "none", None


def parse_file(path, station, month):
    yyyymm = month.replace("-", "")
    raw = Path(path).read_bytes()
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    st = Counter()
    values = bytearray()
    seen = set()
    for bline in lines:
        st["lines"] += 1
        try:
            line = bline.decode("ascii").rstrip("\r")
        except UnicodeDecodeError:
            st["nonstructural"] += 1
            continue
        s = structural(line, station, yyyymm)
        if s is None:
            st["nonstructural"] += 1
            continue
        key, toks = s
        kind, h = sky_outcome(toks)
        if kind == "unknown":
            st["unknown_height_dropped"] += 1
            continue
        if kind == "none":
            st["no_sky_dropped"] += 1
            continue
        if key in seen:
            st["duplicate_time_dropped"] += 1
            continue
        seen.add(key)
        if kind == "clr":
            st["clr"] += 1
            values.append(CLR_SENTINEL)
        else:
            st["layer"] += 1
            if h > 120:
                st["layer_above_12kft"] += 1
            if h > 254:
                st["layer_above_254_capped"] += 1
                values.append(CLR_SENTINEL)
            else:
                values.append(h)
    return bytes(values), st


def sample_rel(station, month):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{station}_{month}.u8.bin"


def exclusion_reason(values):
    if len(values) < MIN_VALUES:
        return f"value_count {len(values)} < {MIN_VALUES}"
    c = Counter(values)
    v, n = c.most_common(1)[0]
    if n / len(values) >= MAX_SINGLE_VALUE_SHARE:
        return f"value {v} covers {n / len(values):.3f} >= {MAX_SINGLE_VALUE_SHARE}"
    if len(c) < 3:
        return f"only {len(c)} distinct values"
    return None


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------

def cmd_validate(args):
    rows = read_sources(args.sources)
    bad = []
    for row in rows:
        p = file_path(args.download_dir, row)
        reason = None
        if not p.is_file():
            reason = "missing"
        elif p.stat().st_size != row["size_bytes"]:
            reason = f"size {p.stat().st_size} != {row['size_bytes']}"
        else:
            data = p.read_bytes()
            lines = [ln for ln in data.split(b"\n") if ln]
            yyyymm = row["month"].replace("-", "").encode()
            tag = b" 5-MIN " + row["station"].encode() + b" "
            good = sum(1 for ln in lines
                       if ln[5:9] == row["station"].encode() and ln[13:19] == yyyymm and tag in ln)
            if not data.endswith(b"\n"):
                reason = "no trailing LF"
            elif len(lines) < 1000:
                reason = f"only {len(lines)} lines"
            elif good < 0.95 * len(lines):
                reason = f"only {good}/{len(lines)} lines carry station+month+5-MIN tag"
        print(f"{row['station']}\t{row['month']}\t{'OK' if reason is None else 'BAD ' + reason}")
        if reason is not None:
            bad.append((row, reason))
            if args.delete_invalid and p.is_file():
                p.unlink()
    print(f"validated files={len(rows)} bad={len(bad)}")
    if bad:
        for row, reason in bad[:20]:
            print(f"BAD {row['filename']}: {reason}", file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def cmd_build(args):
    data_root = Path(args.data_root)
    rows = read_sources(args.sources)
    download_dir = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows, excluded, totals = [], [], Counter()
    for row in rows:
        p = file_path(download_dir, row)
        if not p.is_file() or p.stat().st_size != row["size_bytes"]:
            raise SystemExit(f"missing or wrong-size download {p}")
        values, st = parse_file(p, row["station"], row["month"])
        if st["nonstructural"] > MAX_NONSTRUCTURAL_SHARE * st["lines"]:
            raise SystemExit(f"{p}: {st['nonstructural']}/{st['lines']} non-structural lines")
        totals.update(st)
        reason = exclusion_reason(values)
        if reason is not None:
            excluded.append({"station": row["station"], "month": row["month"],
                             "value_count": len(values), "reason": reason})
            totals["excluded_samples"] += 1
            continue
        rel = sample_rel(row["station"], row["month"])
        (data_root / rel).write_bytes(values)
        c = Counter(values)
        n = len(values)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
            "station": row["station"], "month": row["month"],
            "source_file": row["filename"],
            "sha256": hashlib.sha256(values).hexdigest(),
            "min": min(values), "max": max(values), "distinct_values": len(c),
            "sentinel_255_share": round(c.get(CLR_SENTINEL, 0) / n, 6),
            "max_single_value_share": round(c.most_common(1)[0][1] / n, 6),
            "source_lines": st["lines"], "layer_reports": st["layer"], "clr_reports": st["clr"],
            "layer_above_12kft": st["layer_above_12kft"],
            "layer_above_254_capped": st["layer_above_254_capped"],
            "no_sky_dropped": st["no_sky_dropped"],
            "unknown_height_dropped": st["unknown_height_dropped"],
            "duplicate_time_dropped": st["duplicate_time_dropped"],
            "nonstructural_dropped": st["nonstructural"],
        })
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    stations_kept = sorted({r["station"] for r in index_rows})
    above12_stations = sorted({r["station"] for r in index_rows if r["layer_above_12kft"] > 0})
    summary = {
        "station_months_pinned": len(rows),
        "samples": len(index_rows),
        "stations_with_samples": len(stations_kept),
        "stations_reporting_layers_above_12kft": len(above12_stations),
        "total_values": total_values,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "sentinel_255_share_overall": round(
            sum(r["sentinel_255_share"] * r["value_count"] for r in index_rows) / max(total_values, 1), 6),
        "totals": dict(sorted(totals.items())),
        "excluded": excluded,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded_samples={len(excluded)}")
    for e in excluded:
        print(f"  excluded {e['station']} {e['month']}: {e['reason']}")
    if not index_rows:
        raise SystemExit("no samples built")


# ---------------------------------------------------------------------------
# verify (independent parser: whole-line regexes, no shared helpers)
# ---------------------------------------------------------------------------

V_HEAD = re.compile(r"^(\d{5})([A-Z0-9]{4})[ A-Z0-9]{4}(\d{12})")
V_SKY = re.compile(r"(?<!\S)(?:FEW|SCT|BKN|OVC|VV)(\d{3}|///)(?:CB|TCU|///)?(?!\S)")
V_CLR = re.compile(r"(?<!\S)(?:CLR|SKC)(?!\S)")


def v_derive(path, station, yyyymm):
    body_re = re.compile(r" 5-MIN +" + station + r" +\d{6}Z(?: +(.*))?$")
    out = []
    times = set()
    cnt = Counter()
    chunks = Path(path).read_bytes().split(b"\n")
    if chunks[-1] == b"":
        chunks = chunks[:-1]
    for raw in chunks:
        cnt["lines"] += 1
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        try:
            line = raw.decode("ascii")
        except UnicodeDecodeError:
            cnt["nonstructural"] += 1
            continue
        if len(line) < 40 or not line.isprintable():
            cnt["nonstructural"] += 1
            continue
        h = V_HEAD.match(line)
        if not h or h.group(2) != station or not h.group(3).startswith(yyyymm):
            cnt["nonstructural"] += 1
            continue
        pre = line.split(" RMK", 1)[0]
        m = body_re.search(pre[pre.find(" 5-MIN "):] if " 5-MIN " in pre else "")
        if not m:
            cnt["nonstructural"] += 1
            continue
        body = " " + (m.group(1) or "") + " "
        sky = V_SKY.search(body)
        if sky:
            if sky.group(1) == "///":
                cnt["unknown_height_dropped"] += 1
                continue
            value = min(int(sky.group(1)), 255)
            kind = "layer"
        elif V_CLR.search(body):
            value, kind = 255, "clr"
        else:
            cnt["no_sky_dropped"] += 1
            continue
        t = h.group(3)
        if t in times:
            cnt["duplicate_time_dropped"] += 1
            continue
        times.add(t)
        cnt[kind] += 1
        out.append(value)
    return bytes(out), cnt


def parse_manifest_series(manifest_path):
    text = Path(manifest_path).read_text(encoding="utf-8")
    try:
        import tomllib
        man = tomllib.loads(text)
        return man["series"]
    except ModuleNotFoundError:  # pragma: no cover
        raise SystemExit("python >= 3.11 (tomllib) required for verify")


def cmd_verify(args):
    data_root = Path(args.data_root)
    rows = read_sources(args.sources)
    download_dir = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    with open(index_path, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            index[r["sample_path"]] = r
    errors = []
    expected_paths = set()
    total_bytes = 0
    excluded = 0
    for row in rows:
        p = file_path(download_dir, row)
        if not p.is_file() or p.stat().st_size != row["size_bytes"]:
            errors.append(f"download missing/wrong size: {p}")
            continue
        vals, cnt = v_derive(p, row["station"], row["month"].replace("-", ""))
        c = Counter(vals)
        is_excluded = (len(vals) < MIN_VALUES or not vals
                       or c.most_common(1)[0][1] / len(vals) >= MAX_SINGLE_VALUE_SHARE
                       or len(c) < 3)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['station']}_{row['month']}.u8.bin"
        if is_excluded:
            excluded += 1
            if rel in index or (data_root / rel).exists():
                errors.append(f"{rel}: should have been excluded but exists")
            continue
        expected_paths.add(rel)
        sp = data_root / rel
        if not sp.is_file():
            errors.append(f"{rel}: missing sample")
            continue
        got = sp.read_bytes()
        if got != vals:
            errors.append(f"{rel}: bytes differ from independent re-derivation "
                          f"(got {len(got)} values, expected {len(vals)})")
            continue
        r = index.get(rel)
        if r is None:
            errors.append(f"{rel}: not in index")
            continue
        n = len(vals)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": n, "value_count": n,
            "sha256": hashlib.sha256(vals).hexdigest(), "min": min(vals), "max": max(vals),
            "distinct_values": len(c), "layer_reports": cnt["layer"], "clr_reports": cnt["clr"],
            "no_sky_dropped": cnt["no_sky_dropped"],
            "unknown_height_dropped": cnt["unknown_height_dropped"],
            "duplicate_time_dropped": cnt["duplicate_time_dropped"],
            "nonstructural_dropped": cnt["nonstructural"], "source_lines": cnt["lines"],
        }
        for k, v in checks.items():
            if r.get(k) != v:
                errors.append(f"{rel}: index {k}={r.get(k)!r} expected {v!r}")
        if cnt["nonstructural"] > MAX_NONSTRUCTURAL_SHARE * cnt["lines"]:
            errors.append(f"{rel}: too many non-structural lines")
        total_bytes += n
    extra = set(index) - expected_paths
    if extra:
        errors.append(f"index has {len(extra)} unexpected rows, e.g. {sorted(extra)[:3]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{q.name}"
               for q in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin")}
    if on_disk - expected_paths:
        errors.append(f"stray sample files: {sorted(on_disk - expected_paths)[:3]}")
    counts = sorted(r["value_count"] for r in index.values())
    if counts and counts[len(counts) // 2] < MIN_VALUES:
        errors.append("median sample below 1000 values")
    if total_bytes < 100_000:
        errors.append("total primary bytes below floor")
    # manifest totals
    series = [s for s in parse_manifest_series(args.manifest) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest series missing")
    else:
        s = series[0]
        if s.get("sample_count") != len(expected_paths):
            errors.append(f"manifest sample_count {s.get('sample_count')} != {len(expected_paths)}")
        if s.get("total_size_bytes") != total_bytes:
            errors.append(f"manifest total_size_bytes {s.get('total_size_bytes')} != {total_bytes}")
    print(f"verified samples={len(expected_paths)} excluded={excluded} total_bytes={total_bytes} "
          f"errors={len(errors)}")
    for e in errors[:50]:
        print("ERROR", e, file=sys.stderr)
    if errors:
        sys.exit(1)


# ---------------------------------------------------------------------------
# self-test on synthetic records
# ---------------------------------------------------------------------------

def cmd_selftest(args):
    import tempfile
    pre = "03017KDEN DEN"
    def rec(ts, body, rmk="RMK AO2"):
        return f"{pre}{ts}1050{ts[4:6]}/{ts[6:8]}/24 00:00:31  5-MIN KDEN 010700Z {body} {rmk}".rstrip()
    lines = [
        rec("202403010000", "19012KT 10SM CLR 02/M11 A2983"),                     # 255
        rec("202403010005", "19012KT 10SM FEW003 SCT009 OVC029 01/M01 A2994"),    # 3
        rec("202403010010", "19012KT 1/4SM FG VV001 01/01 A2994"),                # 1
        rec("202403010015", "19012KT 10SM OVC000 01/01 A2994"),                   # 0
        rec("202403010020", "19012KT 10SM BKN045CB 01/01 A2994"),                 # 45
        rec("202403010025", "19012KT 10SM FEW/// BKN020 01/01 A2994"),            # unknown -> drop
        rec("202403010030", "M M M M /M"),                                       # none -> drop
        rec("202403010035", "19012KT 10SM FEW260 01/01 A2994"),                   # 255 capped
        rec("202403010040", "19012KT 10SM FEW250 01/01 A2994"),                   # 250
        rec("202403010040", "19012KT 10SM FEW100 01/01 A2994"),                   # dup -> drop
        rec("202403010045", "19012KT 10SM CLR 01/01 A2994", "RMK AO2 CIG 010 BKN010"),  # 255 (RMK ignored)
        rec("202402290050", "19012KT 10SM FEW010 01/01 A2994"),                   # other month -> nonstructural
        "03017KDEN DEN2024030100" + "garbage",                                    # nonstructural
        rec("202403010055", "19012KT 10SM BKN01 01/01 A2994"),                    # malformed -> none drop
        rec("202403010100", "19012KT 10SM SCT015TCU BKN030 01/01 A2994"),         # 15
    ]
    expect = bytes([255, 3, 1, 0, 45, 255, 250, 255, 15])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.dat"
        p.write_text("\n".join(lines) + "\n", encoding="ascii")
        a, st = parse_file(p, "KDEN", "2024-03")
        b, cnt = v_derive(p, "KDEN", "202403")
    assert a == expect, (list(a), list(expect))
    assert b == expect, (list(b), list(expect))
    for k in ("unknown_height_dropped", "no_sky_dropped", "duplicate_time_dropped", "clr", "layer"):
        assert st[k] == cnt[k], (k, st[k], cnt[k])
    assert st["nonstructural"] == cnt["nonstructural"] == 2, (st, cnt)
    assert st["layer_above_254_capped"] == 1 and st["no_sky_dropped"] == 2
    print("selftest OK", dict(st))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--sources", required=True)
    v.add_argument("--download-dir", required=True)
    v.add_argument("--delete-invalid", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--data-root", required=True)
    w = sub.add_parser("verify")
    w.add_argument("--sources", required=True)
    w.add_argument("--data-root", required=True)
    w.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
