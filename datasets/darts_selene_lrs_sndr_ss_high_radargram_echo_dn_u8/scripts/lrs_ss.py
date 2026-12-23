#!/usr/bin/env python3
"""Download bookkeeping and build for darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8.

Subcommands (local files only; all network I/O is curl in download.sh):
  check-lbl  PRODUCT PATH          exact pinned size + sha256 + label passes the regime
  check-img  PRODUCT PATH HEADERS  exact pinned size, pinned ETag (from curl -D dump),
                                   size == FILE_RECORDS*RECORD_BYTES, header table
                                   times inside [START_TIME, STOP_TIME], image not constant
  validate                         re-check every accepted file, write SHA256SUMS
  build                            slice IMAGE objects, keep rule, samples + index
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lrs_label as L  # noqa: E402

DATASET_ID = L.DATASET_ID
SERIES_ID = L.SERIES_ID
EXPECTED_PRODUCTS = 31
DOMINANT_MAX = 0.80     # one DN covering >= 80% of the image -> dropped
MIN_DISTINCT = 32       # fewer distinct DN values -> dropped (degenerate)
SRC_COLS = ["day", "product_id", "lbl_size", "lbl_sha256", "img_size", "img_etag",
            "img_last_modified", "lines", "line_samples", "pmax", "pmin",
            "start_time", "stop_time", "start_lat", "stop_lat"]


def paths(repo_root, data_dir):
    repo = os.path.abspath(repo_root)
    data = data_dir if os.path.isabs(data_dir) else os.path.join(repo, data_dir)
    return {
        "data": data,
        "dl": os.path.join(data, "downloads", DATASET_ID),
        "samples": os.path.join(data, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(data, "index", DATASET_ID),
        "filtered": os.path.join(data, "filtered", DATASET_ID),
    }


def load_sources(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != SRC_COLS:
            raise SystemExit(f"bad sources.tsv header {header}")
        for line in fh:
            r = dict(zip(SRC_COLS, line.rstrip("\n").split("\t")))
            for k in ("lbl_size", "img_size", "lines", "line_samples"):
                r[k] = int(r[k])
            for k in ("pmax", "pmin"):
                r[k] = float(r[k])
            rows.append(r)
    if len(rows) != EXPECTED_PRODUCTS:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_PRODUCTS}")
    ids = [r["product_id"] for r in rows]
    if ids != sorted(set(ids)):
        raise SystemExit("sources.tsv product ids not strictly increasing")
    return {r["product_id"]: r for r in rows}, rows


def label_matches_row(info, row):
    """Label regime checks plus agreement with the pinned sources.tsv geometry."""
    bad = L.selection_failures(info)
    if info["product_id"] != row["product_id"]:
        bad.append("product_id")
    if info["lines"] != row["lines"] or info["line_samples"] != row["line_samples"]:
        bad.append("geometry != sources.tsv")
    if abs(info["pmax"] - row["pmax"]) > 1e-9 or abs(info["pmin"] - row["pmin"]) > 1e-9:
        bad.append("pmax/pmin != sources.tsv")
    if info["file_records"] * info["record_bytes"] != row["img_size"]:
        bad.append("FILE_RECORDS*RECORD_BYTES != pinned img_size")
    return bad


def check_lbl(row, path):
    raw = open(path, "rb").read()
    if len(raw) != row["lbl_size"]:
        return None, f"label size {len(raw)} != {row['lbl_size']}"
    if hashlib.sha256(raw).hexdigest() != row["lbl_sha256"]:
        return None, "label sha256 mismatch"
    try:
        info = L.label_info(raw.decode("latin-1"))
    except ValueError as e:
        return None, f"label parse: {e}"
    bad = label_matches_row(info, row)
    if bad:
        return None, "label: " + ";".join(bad)
    return info, None


_TIME_RE = re.compile(rb"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}$")


def header_table_stats(data, info):
    """Walk the 41-byte per-pulse HEADER entries. Blank (all-space) entries are the
    archive's padding for along-track dummy columns. Returns (n_valid, n_blank, err)."""
    rec = info["header_bytes"]
    n = info["header_repetitions"]
    t0 = datetime.datetime.fromisoformat(info["start_time"]) - datetime.timedelta(seconds=5)
    t1 = datetime.datetime.fromisoformat(info["stop_time"]) + datetime.timedelta(seconds=5)
    valid = blank = 0
    for i in range(n):
        e = data[i * rec:(i + 1) * rec]
        if e.strip(b" ") == b"":
            blank += 1
            continue
        ts = e[:23]
        if not _TIME_RE.match(ts):
            return valid, blank, f"pulse {i}: bad OBSERVATION_TIME {ts!r}"
        t = datetime.datetime.fromisoformat(ts.decode())
        if not (t0 <= t <= t1):
            return valid, blank, f"pulse {i}: time {ts!r} outside label START/STOP +-5 s"
        valid += 1
    tail = data[n * rec:L.HEADER_RECORDS * info["record_bytes"]]
    if tail.strip(b" ") != b"":
        return valid, blank, "non-space bytes after the header table"
    return valid, blank, None


def image_slice(data, info):
    off = (info["image_record"] - 1) * info["record_bytes"]
    n = info["lines"] * info["line_samples"]
    if off + n != len(data):
        raise ValueError(f"image end {off + n} != file size {len(data)}")
    return data[off:off + n]


def histogram(buf):
    return [buf.count(bytes([v])) for v in range(256)]


def read_etag(headers_path):
    txt = open(headers_path, encoding="latin-1").read().replace("\r\n", "\n")
    blocks = [b for b in txt.split("\n\n") if b.startswith("HTTP/")]
    if not blocks:
        return None
    for line in blocks[-1].splitlines():
        if line.lower().startswith("etag:"):
            return line.split(":", 1)[1].strip().strip('"')
    return None


def check_img(row, info, path, headers_path=None):
    size = os.path.getsize(path)
    if size != row["img_size"]:
        return f"img size {size} != pinned {row['img_size']}"
    if headers_path is not None:
        et = read_etag(headers_path)
        if et != row["img_etag"]:
            return f"ETag {et!r} != pinned {row['img_etag']!r}"
    data = open(path, "rb").read()
    valid, blank, err = header_table_stats(data, info)
    if err:
        return err
    if valid < info["header_repetitions"] // 2:
        return f"only {valid} valid header entries"
    img = image_slice(data, info)
    if len(set(img)) < 2:
        return "image constant"  # dominance/degeneracy is the build keep rule's job
    return None


def cmd_check_lbl(a, P, src):
    row = src[a.product]
    _, err = check_lbl(row, a.path)
    if err:
        print(f"REJECT {a.product}.lbl: {err}", file=sys.stderr)
        return 1
    return 0


def cmd_check_img(a, P, src):
    row = src[a.product]
    info, err = check_lbl(row, os.path.join(P["dl"], a.product + ".lbl"))
    if err:
        print(f"REJECT {a.product}.img: accepted label missing/invalid: {err}", file=sys.stderr)
        return 1
    err = check_img(row, info, a.path, a.headers)
    if err:
        print(f"REJECT {a.product}.img: {err}", file=sys.stderr)
        return 1
    return 0


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_validate(a, P, src):
    lines = []
    for pid, row in src.items():
        lp = os.path.join(P["dl"], pid + ".lbl")
        ip = os.path.join(P["dl"], pid + ".img")
        info, err = check_lbl(row, lp)
        if err:
            raise SystemExit(f"{pid}: {err}")
        err = check_img(row, info, ip)
        if err:
            raise SystemExit(f"{pid}: {err}")
        lines.append(f"{sha256_file(lp)}  {pid}.lbl")
        lines.append(f"{sha256_file(ip)}  {pid}.img")
    stray = sorted(set(os.listdir(P["dl"])) - {f"{p}.{e}" for p in src for e in ("lbl", "img")}
                   - {"SHA256SUMS"})
    if stray:
        raise SystemExit(f"stray files in download dir: {stray[:5]}")
    with open(os.path.join(P["dl"], "SHA256SUMS"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"validated {len(src)} products; SHA256SUMS written")
    return 0


def axis_diagnostics(img, lines, ns):
    """Mean |DN difference| between along-row neighbours (adjacent pulses) and
    between adjacent rows (adjacent range bins), on every 64th row pair."""
    dh = dv = cnt = 0
    for r in range(0, lines - 1, 64):
        a = img[r * ns:(r + 1) * ns]
        b = img[(r + 1) * ns:(r + 2) * ns]
        dh += sum(abs(x - y) for x, y in zip(a, a[1:]))
        dv += sum(abs(x - y) for x, y in zip(a, b))
        cnt += 1
    return dh / (cnt * (ns - 1)), dv / (cnt * ns)


def cmd_build(a, P, src):
    sums = {}
    with open(os.path.join(P["dl"], "SHA256SUMS")) as fh:
        for line in fh:
            h, name = line.split()
            sums[name] = h
    os.makedirs(P["samples"], exist_ok=True)
    os.makedirs(P["index"], exist_ok=True)
    os.makedirs(P["filtered"], exist_ok=True)
    for f in os.listdir(P["samples"]):
        os.remove(os.path.join(P["samples"], f))
    index_rows, sel_rows = [], []
    for pid, row in src.items():
        lp = os.path.join(P["dl"], pid + ".lbl")
        ip = os.path.join(P["dl"], pid + ".img")
        if sha256_file(lp) != sums[pid + ".lbl"] or sha256_file(ip) != sums[pid + ".img"]:
            raise SystemExit(f"{pid}: file differs from SHA256SUMS")
        info, err = check_lbl(row, lp)
        if err:
            raise SystemExit(f"{pid}: {err}")
        data = open(ip, "rb").read()
        if len(data) != row["img_size"]:
            raise SystemExit(f"{pid}: size changed")
        valid, blank, err = header_table_stats(data, info)
        if err:
            raise SystemExit(f"{pid}: {err}")
        img = image_slice(data, info)
        hist = histogram(img)
        n = len(img)
        modal_v = max(range(256), key=lambda v: hist[v])
        modal_share = hist[modal_v] / n
        distinct = sum(1 for c in hist if c)
        dn255 = hist[255] / n
        dn0 = hist[0] / n
        dh, dv = axis_diagnostics(img, info["lines"], info["line_samples"])
        decision = "keep"
        if modal_share >= DOMINANT_MAX:
            decision = f"drop_dominant_dn{modal_v}"
        elif distinct < MIN_DISTINCT:
            decision = "drop_few_distinct"
        sel_rows.append([pid, row["day"], str(info["lines"]), str(info["line_samples"]),
                         f"{info['pmax']:.3f}", f"{info['pmin']:.3f}", str(valid), str(blank),
                         f"{dn255:.6f}", f"{dn0:.6f}", str(modal_v), f"{modal_share:.6f}",
                         str(distinct), f"{dh:.4f}", f"{dv:.4f}", decision])
        if decision != "keep":
            print(f"{pid}: {decision}")
            continue
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, pid + ".u8")
        out = os.path.join(P["data"], rel)
        with open(out + ".tmp", "wb") as fh:
            fh.write(img)
        os.replace(out + ".tmp", out)
        vmin = min(v for v in range(256) if hist[v])
        vmax = max(v for v in range(256) if hist[v])
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
            "sample_shape": [info["lines"], info["line_samples"]],
            "sample_axes": ["range_line", "pulse"],
            "product_id": pid, "day": row["day"],
            "start_time": info["start_time"], "stop_time": info["stop_time"],
            "pmax_dbw_m2": info["pmax"], "pmin_dbw_m2": info["pmin"],
            "min": vmin, "max": vmax, "distinct_values": distinct,
            "dn255_share": round(dn255, 6), "modal_value": modal_v,
            "modal_share": round(modal_share, 6),
            "sha256": hashlib.sha256(img).hexdigest(),
        })
        print(f"{pid}: lines={info['lines']} dn255={dn255:.3f} modal={modal_v}@{modal_share:.3f} "
              f"distinct={distinct} |dDN| along-pulse={dh:.2f} along-range={dv:.2f} blank_hdr={blank}")
    with open(os.path.join(P["filtered"], "selection.tsv"), "w") as fh:
        fh.write("\t".join(["product_id", "day", "lines", "line_samples", "pmax", "pmin",
                            "header_valid", "header_blank", "dn255_share", "dn0_share",
                            "modal_value", "modal_share", "distinct", "mean_absdiff_pulse",
                            "mean_absdiff_range", "decision"]) + "\n")
        for r in sel_rows:
            fh.write("\t".join(r) + "\n")
    with open(os.path.join(P["index"], "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tot = sum(r["sample_size_bytes"] for r in index_rows)
    print(f"kept {len(index_rows)} of {len(src)} products; primary bytes {tot}")
    if not index_rows:
        raise SystemExit("no products kept")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check-lbl")
    s.add_argument("product")
    s.add_argument("path")
    s = sub.add_parser("check-img")
    s.add_argument("product")
    s.add_argument("path")
    s.add_argument("headers")
    sub.add_parser("validate")
    sub.add_parser("build")
    sub.add_parser("list")
    a = ap.parse_args()
    P = paths(a.repo_root, a.data_dir)
    src, rows = load_sources(a.sources)
    if a.cmd == "list":
        for r in rows:
            print(f"{r['day']}\t{r['product_id']}")
        return 0
    return {"check-lbl": cmd_check_lbl, "check-img": cmd_check_img,
            "validate": cmd_validate, "build": cmd_build}[a.cmd](a, P, src)


if __name__ == "__main__":
    sys.exit(main())
