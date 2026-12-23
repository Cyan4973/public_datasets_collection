#!/usr/bin/env python3
"""LRO Diviner calibrated RDR (LRO-L-DLRE-4-RDR-V1.0) channel-7 radiance: pure stdlib.

Each 10-minute product YYYYMMDDHHMM_rdr.zip holds one member
YYYYMMDDHHMM_RDR.TAB: a PDS3 FIXED_LENGTH ASCII table (ROW_BYTES 342, CRLF)
with a 1368-byte text header (three '# Header' lines plus a '#'-prefixed
column-name line) and ROWS comma-separated, space-aligned records of 33
columns described by DLRE_RDR.FMT. One record = one detector sounding
(channel c 1..9, detector det 1..21).

Build route (this module): stdlib zipfile streams the member; columns are
located by NAME in the table's own '#' column-name line ('af', 'c',
'radiance'); each record is split on ','.

Kept rows (pinned science rule, see README):
  * c == 7;
  * activity flag af >= 0 (not "moving"), af // 100 == 1 (orientation: on
    Moon), (af // 10) % 10 in {1, 2} (observation: standard or rotated
    nadir); any instrument-mode digit (nominal / small / large roll ...).
  Dropped and counted: moving (af < 0, af not -9999/-9998), not on Moon
  (near limb, off Moon, actuator homed, unknown orientation), on Moon but not
  nadir, af unknown/invalid (-9999/-9998), radiance fill (-9999/-9998).
Kept radiance text must match -?D+.DDDD (fixed 4 decimals) and lie within
-1000..1000 (DLRE_RDR.FMT range); otherwise fatal. int(digits)/10000 must
equal float(text) (1e-4 lattice round trip). Value = float(text) as
little-endian IEEE 754 binary64, in stored record order.

Subcommands: self-test, check-fmt, check-label, check-zip, build.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import zipfile

ROW_BYTES = 342
HEADER_BYTES = 1368
HEADER_LINES = 4
N_COLUMNS = 33
CHANNEL = b"7"
FILLS = (-9999.0, -9998.0)
DATA_SET_ID = "LRO-L-DLRE-4-RDR-V1.0"
RAD_RE = re.compile(rb"^-?[0-9]+\.[0-9]{4}$")
AF_RE = re.compile(rb"^-?[0-9]+$")
SERIES_ID = "ch7_radiance_f64"
MIN_KEPT = 1000  # pinned rule: tables with fewer kept nadir soundings are skipped (no sample)
DROP_KEYS = ("dropped_moving", "dropped_not_on_moon", "dropped_not_nadir", "dropped_af_unknown", "dropped_fill")


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


# ----------------------------------------------------------------- format file
def parse_fmt_text(text):
    cols = []
    for blk in re.findall(r"^\s*OBJECT\s*=\s*COLUMN\s*$(.*?)^\s*END_OBJECT\s*=\s*COLUMN\s*$", text, re.S | re.M):
        d = {}
        for key in ("COLUMN_NUMBER", "NAME", "DATA_TYPE", "START_BYTE", "BYTES"):
            m = re.search(r"^\s*" + key + r"\s*=\s*(\S+)", blk, re.M)
            if not m:
                raise ValueError(f"column block without {key}")
            d[key] = m.group(1)
        cols.append({"number": int(d["COLUMN_NUMBER"]), "name": d["NAME"], "type": d["DATA_TYPE"],
                     "start": int(d["START_BYTE"]), "bytes": int(d["BYTES"])})
    return cols


def check_fmt(path):
    with open(path, "r", encoding="ascii") as fh:
        cols = parse_fmt_text(fh.read())
    if len(cols) != N_COLUMNS or [c["number"] for c in cols] != list(range(1, N_COLUMNS + 1)):
        raise ValueError(f"format file has {len(cols)} columns / bad numbering")
    by = {c["name"]: c for c in cols}
    want = {"af": ("ASCII_INTEGER", 172, 4), "c": ("ASCII_INTEGER", 200, 1), "radiance": ("ASCII_REAL", 241, 10)}
    for n, (t, s, b) in want.items():
        c = by.get(n)
        if not c or (c["type"], c["start"], c["bytes"]) != (t, s, b):
            raise ValueError(f"column {n} is {c}, expected {t} START_BYTE {s} BYTES {b}")
    last = cols[-1]  # qmi, START_BYTE 338, BYTES 3: ends at byte 340; bytes 341-342 are CRLF
    if last["start"] + last["bytes"] - 1 != ROW_BYTES - 2:
        raise ValueError(f"last column ends at {last['start'] + last['bytes'] - 1}, expected {ROW_BYTES - 2}")
    return cols


# ----------------------------------------------------------------- PDS3 label
def parse_label(path):
    with open(path, "r", encoding="ascii", errors="strict") as fh:
        text = fh.read()

    def get(key):
        m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
        if not m:
            raise ValueError(f"label lacks {key}")
        return m.group(1).strip().strip('"')

    return {
        "data_set_id": get("DATA_SET_ID"), "product_id": get("PRODUCT_ID"),
        "uncompressed_name": get("UNCOMPRESSED_FILE_NAME"), "required_bytes": int(get("REQUIRED_STORAGE_BYTES")),
        "row_bytes": int(get("ROW_BYTES")), "rows": int(get("ROWS")), "columns": int(get("COLUMNS")),
        "structure": get("^STRUCTURE"), "header_bytes": int(get("BYTES")),
        "cal_sw": get("LRO:CALIBRATION_SOFTWARE_VER_ID"), "sw": get("SOFTWARE_VERSION_ID"),
        "product_version": get("PRODUCT_VERSION_ID"), "start_time": get("START_TIME"), "stop_time": get("STOP_TIME"),
    }


def check_label_dict(lab, product, src=None):
    want_tab = f"{product}_RDR.TAB"
    p = []
    if lab["data_set_id"] != DATA_SET_ID:
        p.append(f"DATA_SET_ID {lab['data_set_id']}")
    if lab["product_id"].upper() != want_tab or lab["uncompressed_name"].upper() != want_tab:
        p.append(f"PRODUCT_ID {lab['product_id']}")
    if lab["row_bytes"] != ROW_BYTES or lab["columns"] != N_COLUMNS or lab["structure"].upper() != "DLRE_RDR.FMT":
        p.append(f"ROW_BYTES/COLUMNS/^STRUCTURE {lab['row_bytes']}/{lab['columns']}/{lab['structure']}")
    if lab["header_bytes"] != HEADER_BYTES or lab["required_bytes"] != HEADER_BYTES + ROW_BYTES * lab["rows"]:
        p.append(f"header/size {lab['header_bytes']}/{lab['required_bytes']}")
    if (lab["cal_sw"], lab["sw"], lab["product_version"]) != ("4.1", "1.8", "1"):
        p.append(f"versions cal={lab['cal_sw']} sw={lab['sw']} product={lab['product_version']}")
    if src is not None and (str(lab["rows"]) != src["rows"] or str(lab["required_bytes"]) != src["tab_bytes"]):
        p.append(f"ROWS/size {lab['rows']}/{lab['required_bytes']} differ from pin {src['rows']}/{src['tab_bytes']}")
    if p:
        raise ValueError("; ".join(p))


# ----------------------------------------------------------------- table decode
def classify_af(af):
    """Return None for a kept (science) row, else the drop counter key."""
    if af in (-9999, -9998):
        return "dropped_af_unknown"
    if af < 0:
        return "dropped_moving"
    if af // 100 != 1:
        return "dropped_not_on_moon"
    if (af // 10) % 10 not in (1, 2):
        return "dropped_not_nadir"
    return None


def decode_zip(zip_path, product, rows, tab_bytes, emit):
    """Stream the TAB member; call emit(float) for every kept channel-7 row.

    Returns a stats dict."""
    member = f"{product}_RDR.TAB"
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        if len(infos) != 1 or infos[0].filename.upper() != member:
            raise ValueError(f"zip members {[i.filename for i in infos]}, expected only {member}")
        info = infos[0]
        if info.file_size != tab_bytes:
            raise ValueError(f"member is {info.file_size} bytes, expected {tab_bytes}")
        if info.compress_type != zipfile.ZIP_DEFLATED:
            raise ValueError(f"member compression {info.compress_type} is not deflate")
        st = {"table_rows": 0, "ch7_rows": 0, "kept": 0}
        st.update({k: 0 for k in DROP_KEYS})
        with zf.open(info) as fh:
            names = None
            for i in range(HEADER_LINES):
                line = fh.readline()
                if len(line) != ROW_BYTES or not line.startswith(b"#") or not line.endswith(b"\r\n"):
                    raise ValueError(f"header line {i} malformed")
                if b"radiance" in line:
                    names = [n.strip().decode("ascii") for n in line[1:-2].split(b",")]
            if names is None or len(names) != N_COLUMNS:
                raise ValueError(f"column-name line not found or has {len(names or [])} names")
            try:
                i_af, i_c, i_rad = names.index("af"), names.index("c"), names.index("radiance")
            except ValueError as e:
                raise ValueError(f"column-name line lacks {e}")
            for line in fh:
                st["table_rows"] += 1
                if len(line) != ROW_BYTES or line[-2:] != b"\r\n":
                    raise ValueError(f"table row {st['table_rows']}: {len(line)} bytes / not CRLF")
                f = line[:-2].split(b",")
                if len(f) != N_COLUMNS:
                    raise ValueError(f"table row {st['table_rows']}: {len(f)} fields")
                c = f[i_c].strip()
                if c != CHANNEL:
                    if c not in (b"1", b"2", b"3", b"4", b"5", b"6", b"8", b"9"):
                        raise ValueError(f"table row {st['table_rows']}: channel {c!r}")
                    continue
                st["ch7_rows"] += 1
                a = f[i_af].strip()
                if not AF_RE.match(a):
                    raise ValueError(f"table row {st['table_rows']}: af {a!r}")
                why = classify_af(int(a))
                if why:
                    st[why] += 1
                    continue
                r = f[i_rad].strip()
                if not RAD_RE.match(r):
                    if r in (b"-9999", b"-9998"):
                        st["dropped_fill"] += 1
                        continue
                    raise ValueError(f"table row {st['table_rows']}: radiance text {r!r} is not fixed 4-decimal")
                v = float(r)
                if v in FILLS:
                    st["dropped_fill"] += 1
                    continue
                if not -1000.0 <= v <= 1000.0:
                    raise ValueError(f"table row {st['table_rows']}: radiance {v} outside -1000..1000")
                if int(r.replace(b".", b"")) / 10000 != v:
                    raise ValueError(f"table row {st['table_rows']}: {r!r} does not round-trip on the 1e-4 lattice")
                st["kept"] += 1
                emit(v)
    if st["table_rows"] != rows:
        raise ValueError(f"{st['table_rows']} table rows, label says {rows}")
    return st


# ----------------------------------------------------------------- sources
def read_sources(path):
    with open(path, "r", encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]


def source_for(sources, product):
    for s in sources:
        if s["product"] == product:
            return s
    die(f"{product} not pinned in sources.tsv")


def file_md5(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------- commands
def cmd_check_fmt(a):
    try:
        check_fmt(a.fmt)
    except ValueError as e:
        die(f"format file: {e}")
    print("fmt=ok af@172/4 c@200/1 radiance@241/10")


def cmd_check_label(a):
    src = source_for(read_sources(a.sources), a.product)
    try:
        lab = parse_label(a.label)
        check_label_dict(lab, a.product, src)
    except ValueError as e:
        die(f"{a.label}: {e}")
    print(f"label=ok product={a.product} rows={lab['rows']} start={lab['start_time']}")


def cmd_check_zip(a):
    src = source_for(read_sources(a.sources), a.product)
    if str(os.path.getsize(a.zip)) != src["zip_bytes"]:
        die(f"{a.zip}: size {os.path.getsize(a.zip)} != pinned {src['zip_bytes']}")
    md5 = file_md5(a.zip)
    if md5 != src["zip_md5"]:
        die(f"{a.zip}: MD5 {md5} != pinned {src['zip_md5']}")
    lo, hi = [float("inf")], [float("-inf")]

    def emit(v):
        if v < lo[0]:
            lo[0] = v
        if v > hi[0]:
            hi[0] = v
    try:
        st = decode_zip(a.zip, a.product, int(src["rows"]), int(src["tab_bytes"]), emit)
    except (ValueError, zipfile.BadZipFile) as e:
        die(f"{a.zip}: {e}")
    if st["kept"] == 0:
        die(f"{a.zip}: no channel-7 lunar nadir soundings")
    print(f"zip=ok product={a.product} rows={st['table_rows']} ch7={st['ch7_rows']} kept={st['kept']} "
          f"min={lo[0]} max={hi[0]} " + " ".join(f"{k}={st[k]}" for k in DROP_KEYS))


def cmd_build(a):
    sources = read_sources(a.sources)
    out_dir = os.path.join(a.data_root, "samples", a.dataset_id, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    pack = struct.Struct("<d").pack
    f32 = struct.Struct("<f")
    index_rows = []
    tot = {"bytes": 0, "values": 0, "f32_exact": 0}
    drops_total = {k: 0 for k in DROP_KEYS}
    skipped = []
    for name in os.listdir(out_dir):  # no stale samples from earlier builds
        if name.endswith((".f64", ".tmp")):
            os.remove(os.path.join(out_dir, name))
    for src in sources:
        product = src["product"]
        d = os.path.join(a.download_dir, src["rel_dir"])
        lab = parse_label(os.path.join(d, f"{product}_rdr.lbl"))
        check_label_dict(lab, product, src)
        rel = f"samples/{a.dataset_id}/{SERIES_ID}/{product}.f64"
        tmp = os.path.join(a.data_root, rel + ".tmp")
        acc = {"lo": float("inf"), "hi": float("-inf"), "f32": 0, "distinct": set()}
        buf = bytearray()

        def emit(v):
            buf.extend(pack(v))
            if v < acc["lo"]:
                acc["lo"] = v
            if v > acc["hi"]:
                acc["hi"] = v
            acc["distinct"].add(v)
            if f32.unpack(f32.pack(v))[0] == v:
                acc["f32"] += 1
        try:
            st = decode_zip(os.path.join(d, f"{product}_rdr.zip"), product, int(src["rows"]), int(src["tab_bytes"]), emit)
        except (ValueError, zipfile.BadZipFile) as e:
            die(f"{product}: {e}")
        n = st["kept"]
        if n < MIN_KEPT:
            skipped.append(f"{product}:{n}")
            print(f"skip {product} regime={src['regime']} rows={st['table_rows']} ch7={st['ch7_rows']} kept={n} "
                  f"< {MIN_KEPT} (pinned rule, no sample)", flush=True)
            continue
        with open(tmp, "wb") as fh:
            fh.write(buf)
        os.replace(tmp, os.path.join(a.data_root, rel))
        # min/max from the stored float64 values (identical to the parsed doubles).
        lo = struct.unpack("<d", pack(acc["lo"]))[0]
        hi = struct.unpack("<d", pack(acc["hi"]))[0]
        row = {"dataset_id": a.dataset_id, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
               "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
               "sample_size_bytes": n * 8, "value_count": n, "role": "primary",
               "source_product": f"{product}_RDR.TAB", "source_rel_dir": src["rel_dir"], "regime": src["regime"],
               "start_time": lab["start_time"], "stop_time": lab["stop_time"], "min": lo, "max": hi,
               "distinct_values": len(acc["distinct"]), "f32_exact_values": acc["f32"]}
        row.update(st)
        index_rows.append(row)
        tot["bytes"] += n * 8
        tot["values"] += n
        tot["f32_exact"] += acc["f32"]
        for k in DROP_KEYS:
            drops_total[k] += st[k]
        print(f"built {product} regime={src['regime']} rows={st['table_rows']} ch7={st['ch7_rows']} kept={n} "
              f"min={lo} max={hi} distinct={len(acc['distinct'])} " + " ".join(f"{k}={st[k]}" for k in DROP_KEYS),
              flush=True)
    idx_dir = os.path.join(a.data_root, "index", a.dataset_id)
    os.makedirs(idx_dir, exist_ok=True)
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    print(f"build_totals samples={len(index_rows)} values={tot['values']} bytes={tot['bytes']} "
          f"f32_exact_share={tot['f32_exact'] / max(1, tot['values']):.5f} skipped={','.join(skipped)} "
          + " ".join(f"{k}={v}" for k, v in drops_total.items()))


# ----------------------------------------------------------------- self-test
FMT_LAYOUT = [  # (name, type, start, bytes) for the 33 DLRE_RDR.FMT columns
    ("date", "CHARACTER", 2, 11), ("utc", "CHARACTER", 17, 12), ("jdate", "ASCII_REAL", 32, 17),
    ("orbit", "ASCII_INTEGER", 51, 5), ("sundist", "ASCII_REAL", 58, 7), ("sunlat", "ASCII_REAL", 67, 8),
    ("sunlon", "ASCII_REAL", 77, 9), ("sclk", "ASCII_REAL", 88, 16), ("sclat", "ASCII_REAL", 106, 9),
    ("sclon", "ASCII_REAL", 117, 9), ("scrad", "ASCII_REAL", 128, 11), ("scalt", "ASCII_REAL", 141, 11),
    ("el_cmd", "ASCII_REAL", 154, 7), ("az_cmd", "ASCII_REAL", 163, 7), ("af", "ASCII_INTEGER", 172, 4),
    ("orientlat", "ASCII_REAL", 178, 9), ("orientlon", "ASCII_REAL", 189, 9), ("c", "ASCII_INTEGER", 200, 1),
    ("det", "ASCII_INTEGER", 203, 3), ("vlookx", "ASCII_REAL", 208, 9), ("vlooky", "ASCII_REAL", 219, 9),
    ("vlookz", "ASCII_REAL", 230, 9), ("radiance", "ASCII_REAL", 241, 10), ("tb", "ASCII_REAL", 253, 8),
    ("clat", "ASCII_REAL", 263, 9), ("clon", "ASCII_REAL", 274, 9), ("cemis", "ASCII_REAL", 285, 9),
    ("csunzen", "ASCII_REAL", 296, 9), ("csunazi", "ASCII_REAL", 307, 9), ("cloctime", "ASCII_REAL", 318, 8),
    ("qca", "ASCII_INTEGER", 328, 3), ("qge", "ASCII_INTEGER", 333, 3), ("qmi", "ASCII_INTEGER", 338, 3),
]


def synthetic_record(values):
    """values: dict name -> text; others filled with '0'. Mimics the real
    layout: field k right-justified at START_BYTE, ', ' separators, CRLF."""
    buf = bytearray(b" " * ROW_BYTES)
    for k, (name, _t, s, b) in enumerate(FMT_LAYOUT):
        txt = values.get(name, "0").encode().rjust(b)
        assert len(txt) == b, (name, txt)
        buf[s - 1:s - 1 + b] = txt
        if k + 1 < len(FMT_LAYOUT):
            buf[s - 1 + b] = ord(",")
    buf[-2:] = b"\r\n"
    return bytes(buf)


def synthetic_header():
    lines = []
    for _ in range(3):
        lines.append(b"# Header".ljust(ROW_BYTES - 2) + b"\r\n")
    buf = bytearray(b" " * (ROW_BYTES - 2))
    buf[0] = ord("#")
    for k, (name, _t, s, b) in enumerate(FMT_LAYOUT):
        nm = ("vert_lat" if name == "orientlat" else "vert_lon" if name == "orientlon" else name).encode()
        buf[s - 1 + b - len(nm):s - 1 + b] = nm
        if k + 1 < len(FMT_LAYOUT):
            buf[s - 1 + b] = ord(",")
    lines.append(bytes(buf) + b"\r\n")
    return lines


def synthetic_fmt(path):
    out = []
    for k, (n, t, s, b) in enumerate(FMT_LAYOUT, 1):
        out += ["OBJECT                 = COLUMN", f"  COLUMN_NUMBER        = {k}", f"  NAME                 = {n}",
                f"  DATA_TYPE            = {t}", f"  START_BYTE           = {s}", f"  BYTES                = {b}",
                '  DESCRIPTION          = "synthetic"', "END_OBJECT             = COLUMN", ""]
    with open(path, "w") as fh:
        fh.write("\r\n".join(out))


def synthetic_rows(n=4000, seed=11):
    """Return (records, expected_values, expected_drop_counts)."""
    import random
    rng = random.Random(seed)
    recs, want = [], []
    drops = {k: 0 for k in DROP_KEYS}
    # af is a 4-byte field, so the -9999/-9998 constants cannot occur in it;
    # the dropped_af_unknown branch is kept only as a guard.
    afs = [110, 110, 110, 121, 112, -110, -480, 350, 480, 406, 210, 150, 160, 180, 100, 990]
    for i in range(n):
        c = (i % 9) + 1
        af = afs[(i // 9) % len(afs)] if i % 13 else 110
        rad = f"{rng.uniform(-0.07, 25.0):.4f}"
        if c == 7 and i % 211 == 7 and af == 110:
            rad = "-9999.0000"
        recs.append(synthetic_record({"c": str(c), "af": str(af), "radiance": rad, "det": str(i % 21 + 1)}))
        if c != 7:
            continue
        why = classify_af(af)
        if why:
            drops[why] += 1
        elif float(rad) in FILLS:
            drops["dropped_fill"] += 1
        else:
            want.append(float(rad))
    return recs, want, drops


def write_synthetic_zip(path, product, recs):
    data = b"".join(synthetic_header()) + b"".join(recs)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{product}_RDR.TAB", data)
    return len(data)


def cmd_self_test(_a):
    import tempfile
    product = "201501010000"
    with tempfile.TemporaryDirectory(prefix="diviner_rdr_selftest_") as td:
        fmt = os.path.join(td, "dlre_rdr.fmt")
        synthetic_fmt(fmt)
        check_fmt(fmt)
        recs, want, drops = synthetic_rows()
        zp = os.path.join(td, f"{product}_rdr.zip")
        size = write_synthetic_zip(zp, product, recs)
        assert size == HEADER_BYTES + ROW_BYTES * len(recs)
        got = []
        st = decode_zip(zp, product, len(recs), size, got.append)
        assert got == want, "decoded values differ from the synthetic truth"
        assert all(st[k] == drops[k] for k in DROP_KEYS), (st, drops)
        assert st["kept"] == len(want) and all(drops[k] > 0 for k in DROP_KEYS if k != "dropped_af_unknown"), (st, drops)
        # A non-4-decimal radiance in a kept row must be fatal.
        bad = list(recs)
        idx = next(i for i, r in enumerate(bad) if r[199:200] == b"7" and r[171:175] == b" 110")
        bad[idx] = bad[idx][:240] + b"  0.312900" + bad[idx][250:]
        write_synthetic_zip(zp, product, bad)
        try:
            decode_zip(zp, product, len(bad), size, lambda v: None)
            raise AssertionError("5-decimal radiance accepted")
        except ValueError:
            pass
        # Out-of-range radiance must be fatal.
        bad[idx] = bad[idx][:240] + b" 1000.0001" + bad[idx][250:]
        write_synthetic_zip(zp, product, bad)
        try:
            decode_zip(zp, product, len(bad), size, lambda v: None)
            raise AssertionError("out-of-range radiance accepted")
        except ValueError:
            pass
        # Row count mismatch must be fatal.
        write_synthetic_zip(zp, product, recs)
        try:
            decode_zip(zp, product, len(recs) + 1, size, lambda v: None)
            raise AssertionError("row-count mismatch accepted")
        except ValueError:
            pass
    print(f"self-test=ok rows={len(recs)} kept={len(want)} " + " ".join(f"{k}={v}" for k, v in drops.items()))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    s = sub.add_parser("check-fmt")
    s.add_argument("--fmt", required=True)
    s = sub.add_parser("check-label")
    for k in ("sources", "product", "label"):
        s.add_argument("--" + k, required=True)
    s = sub.add_parser("check-zip")
    for k in ("sources", "product", "zip"):
        s.add_argument("--" + k, required=True)
    s = sub.add_parser("build")
    for k in ("sources", "download-dir", "data-root", "dataset-id"):
        s.add_argument("--" + k, required=True)
    a = p.parse_args()
    {"self-test": cmd_self_test, "check-fmt": cmd_check_fmt, "check-label": cmd_check_label,
     "check-zip": cmd_check_zip, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
