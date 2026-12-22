#!/usr/bin/env python3
"""MSL CheMin EEA (ChmnEnergyAll, APID 153) energy histograms: discovery,
payload validation and build. Pure standard library.

Subcommands
  listings  index.tab -> TSV of sol directory listing URLs (discovery)
  discover  index.tab + volume MD5 manifest + sol listings -> sources.tsv,
            excluded.tsv (all CHEMIN_EEA products; non-16,684-byte .dat excluded)
  check     validate downloaded .dat/.lbl pairs against sources.tsv
  build     decode histograms into samples + samples.jsonl + build_summary.json
"""
import argparse
import csv
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemin_eea_energy_histogram_counts_u32"
SERIES_ID = "chemin_eea_all_event_energy_histogram_u32"
BASE = "https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/"
RECORD_BYTES = 16684
HK_BYTES = 300
CHANNELS = 4096
HIST_BYTES = CHANNELS * 4  # 16,384

# Quality / regime policy (build and verify; thresholds documented in README):
#  - near-empty frame: total counts < MIN_TOTAL (tube off / empty readout)
#  - fewer than MIN_DISTINCT distinct channel values
#  - non-standard onboard processing mode: the low-energy pedestal (channels
#    0..PEDESTAL_CHANNELS-1) holds < MIN_PEDESTAL_SHARE of all counts (the
#    sol-27 checkout frames have no pedestal and a peak near channel 480)
#  - truncated energy axis: highest non-zero channel < MIN_LAST_NONZERO
#    (re-processed products binned to ~1,200 channels)
MIN_TOTAL = 1_000_000
MIN_DISTINCT = 3
PEDESTAL_CHANNELS = 128
MIN_PEDESTAL_SHARE = 0.5
MIN_LAST_NONZERO = 2048

NAME_RE = re.compile(r"cm[ab]_\d{9}eea\d{11}ch\d{5}m\d")
LISTING_RE = re.compile(r'\s(\d+)\s+<A HREF="[^"]*/(cm[ab]_[0-9a-z]+\.(?:dat|lbl))">', re.I)
SOURCE_FIELDS = ["ordinal", "sol", "sclk", "product_id", "sequence_id", "release_id",
                 "dat_url", "dat_bytes", "dat_md5", "lbl_url", "lbl_bytes", "lbl_md5"]


# --------------------------------------------------------------------------
# ODL label parsing (top-level keywords + OBJECT blocks)
# --------------------------------------------------------------------------
def parse_label(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    stmts = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if re.match(r"^\s*(\^?[A-Za-z][A-Za-z0-9_:]*)\s*=", line) or line.strip() == "END":
            stmts.append(line.strip())
        elif stmts:
            stmts[-1] += " " + line.strip()
        else:
            raise ValueError("label starts with a continuation line")
    top, objects, stack, group_depth = {}, [], [], 0
    for s in stmts:
        if s == "END":
            break
        k, v = s.split("=", 1)
        k, v = k.strip(), " ".join(v.split())
        if k == "OBJECT":
            stack.append((v, {}))
        elif k == "END_OBJECT":
            if not stack:
                raise ValueError("unbalanced END_OBJECT")
            objects.append(stack.pop())
        elif k == "GROUP":
            group_depth += 1
        elif k == "END_GROUP":
            group_depth -= 1
        elif stack:
            stack[-1][1][k] = v
        elif group_depth == 0:
            if k in top:
                raise ValueError(f"duplicate keyword {k}")
            top[k] = v
    if stack or group_depth:
        raise ValueError("unbalanced OBJECT/GROUP")
    return top, objects


def unq(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return v.strip()


def check_label(text, product_id):
    """Return a dict of label facts or raise ValueError.

    Known label quirk: ^HISTOGRAM reads ("<file>.DAT",16384<BYTES>), i.e. the
    histogram size instead of its 1-based start byte (301). The histogram
    offset is therefore taken from the layout: RECORD_BYTES 16684 = the
    300-byte HOUSEKEEPING_TABLE row + HISTOGRAM BYTES 16384, with the
    housekeeping table at record 1 (byte 1).
    """
    top, objects = parse_label(text)

    def want(key, value):
        got = unq(top.get(key, ""))
        if got != value:
            raise ValueError(f"{key}={got!r} expected {value!r}")

    want("PDS_VERSION_ID", "PDS3")
    want("RECORD_TYPE", "FIXED_LENGTH")
    want("RECORD_BYTES", str(RECORD_BYTES))
    want("FILE_RECORDS", "1")
    want("DATA_SET_ID", "MSL-M-CHEMIN-2-EDR-V1.0")
    want("INSTRUMENT_ID", "CHEMIN")
    want("PRODUCT_TYPE", "CHEMIN_EEA")
    want("PRODUCT_ID", product_id.upper())
    want("APPLICATION_PROCESS_ID", "153")
    want("APPLICATION_PROCESS_NAME", "ChmnEnergyAll")
    want("MSL:PRODUCT_COMPLETION_STATUS", "COMPLETE_CHECKSUM_PASS")
    want("MSL:TELEMETRY_SOURCE_SIZE", str(RECORD_BYTES))
    dat_file = product_id.upper() + ".DAT"
    hk = top.get("^HOUSEKEEPING_TABLE", "").replace(" ", "")
    hp = top.get("^HISTOGRAM", "").replace(" ", "")
    if hk != f'("{dat_file}",1)':
        raise ValueError(f"^HOUSEKEEPING_TABLE={hk!r}")
    if hp not in (f'("{dat_file}",{HIST_BYTES}<BYTES>)', f'("{dat_file}",{HK_BYTES + 1}<BYTES>)'):
        raise ValueError(f"^HISTOGRAM={hp!r}")
    names = sorted(n for n, _ in objects)
    if names != ["HISTOGRAM", "HOUSEKEEPING_TABLE"]:
        raise ValueError(f"objects {names}")
    obj = dict(objects)
    h = obj["HOUSEKEEPING_TABLE"]
    if (unq(h.get("ROWS", "")), unq(h.get("ROW_BYTES", "")), unq(h.get("INTERCHANGE_FORMAT", ""))) != ("1", str(HK_BYTES), "BINARY"):
        raise ValueError("housekeeping table layout")
    g = obj["HISTOGRAM"]
    got = tuple(unq(g.get(k, "")) for k in ("ITEMS", "DATA_TYPE", "ITEM_BYTES", "BYTES", "INTERCHANGE_FORMAT"))
    if got != (str(CHANNELS), "MSB_UNSIGNED_INTEGER", "4", str(HIST_BYTES), "BINARY"):
        raise ValueError(f"histogram layout {got}")
    if HK_BYTES + HIST_BYTES != RECORD_BYTES:
        raise ValueError("layout arithmetic")
    return {
        "sol": int(unq(top["PLANET_DAY_NUMBER"])),
        "sclk": unq(top["SPACECRAFT_CLOCK_START_COUNT"]),
        "sequence_id": unq(top["SEQUENCE_ID"]),
        "release_id": unq(top["RELEASE_ID"]),
        "start_time": unq(top["START_TIME"]),
        "histogram_pointer": hp,
    }


# --------------------------------------------------------------------------
# Histogram decode
# --------------------------------------------------------------------------
def decode(raw):
    if len(raw) != RECORD_BYTES:
        raise ValueError(f"product size {len(raw)} != {RECORD_BYTES}")
    if raw[:64].lstrip().lower().startswith((b"<html", b"<!doctype")):
        raise ValueError("HTML error page")
    hk = raw[:HK_BYTES]
    values = struct.unpack(f">{CHANNELS}I", raw[HK_BYTES:HK_BYTES + HIST_BYTES])
    meta = {
        "hk_time": struct.unpack(">I", hk[192:196])[0],
        "hk_raw_frame_number": struct.unpack(">H", hk[218:220])[0],
        "hk_sample_wheel_position": struct.unpack(">H", hk[208:210])[0],
        "hk_config_bits_p1": struct.unpack(">H", hk[2:4])[0],
        "hk_config_bits_p24": struct.unpack(">H", hk[48:50])[0],
        "hk_ccd_integration_s": struct.unpack(">H", hk[56:58])[0],
    }
    return values, meta


def hist_stats(values):
    total = sum(values)
    nz = [i for i, x in enumerate(values) if x]
    return {
        "total_counts": total,
        "pedestal_share": round(sum(values[:PEDESTAL_CHANNELS]) / total, 6) if total else 0.0,
        "last_nonzero_channel": nz[-1] if nz else -1,
        "zero_channels": CHANNELS - len(nz),
        "distinct_values": len(set(values)),
        "channels_above_u16": sum(1 for x in values if x > 0xFFFF),
        "min": min(values), "max": max(values),
        "argmax": values.index(max(values)),
    }


def quality_reason(st):
    if st["total_counts"] < MIN_TOTAL:
        return f"near-empty: total_counts {st['total_counts']} < {MIN_TOTAL}"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"distinct_values {st['distinct_values']} < {MIN_DISTINCT}"
    if st["pedestal_share"] < MIN_PEDESTAL_SHARE:
        return (f"non-standard processing mode: channels 0-{PEDESTAL_CHANNELS - 1} hold "
                f"{st['pedestal_share']:.4f} < {MIN_PEDESTAL_SHARE} of counts")
    if st["last_nonzero_channel"] < MIN_LAST_NONZERO:
        return (f"truncated energy axis: last non-zero channel {st['last_nonzero_channel']} "
                f"< {MIN_LAST_NONZERO}")
    return None


# --------------------------------------------------------------------------
# Discovery helpers
# --------------------------------------------------------------------------
def read_index(path):
    rows = []
    with open(path, encoding="ascii", newline="") as f:
        for line in f:
            rows.append([x.strip() for x in next(csv.reader([line]))])
    return rows


def read_md5(path):
    md = {}
    with open(path, encoding="ascii") as f:
        for line in f:
            if not line.strip():
                continue
            h, p = line.split(None, 1)
            md[p.strip().replace("\\", "/").lower()] = h.lower()
    return md


def eea_rows(index_path):
    out = []
    for r in read_index(index_path):
        if r[7] != "CHEMIN_EEA":
            continue
        if r[1] != "MSL-M-CHEMIN-2-EDR-V1.0" or r[3] != "CHEMIN" or r[21] != "153":
            raise SystemExit(f"unexpected index row {r[:8]} apid={r[21]}")
        rel = (r[4] + r[5]).lower()
        name = Path(rel).stem
        if not NAME_RE.fullmatch(name) or name != r[8].lower():
            raise SystemExit(f"unexpected product name {rel}")
        sol = int(r[12])
        if rel != f"data/sol{sol:05d}/{name}.lbl":
            raise SystemExit(f"path/sol mismatch {rel}")
        out.append({"sol": sol, "sclk": r[16], "product_id": name, "sequence_id": r[18],
                    "release_id": r[6], "rel_stem": rel[:-4]})
    return out


def cmd_listings(a):
    for sol in sorted({x["sol"] for x in eea_rows(a.index)}):
        print(f"sol{sol:05d}\t{BASE}data/sol{sol:05d}/")


def cmd_discover(a):
    rows = eea_rows(a.index)
    md = read_md5(a.md5)
    sizes = {}
    for p in Path(a.listing_dir).glob("sol*.html"):
        for m in LISTING_RE.finditer(p.read_text(encoding="latin-1")):
            sizes[f"data/{p.stem}/{m.group(2).lower()}"] = int(m.group(1))
    out, excluded = [], []
    for x in rows:
        dat, lbl = x["rel_stem"] + ".dat", x["rel_stem"] + ".lbl"
        try:
            dat_md5, lbl_md5 = md["mslcmn_0xxx/" + dat], md["mslcmn_0xxx/" + lbl]
            dat_bytes, lbl_bytes = sizes[dat], sizes[lbl]
        except KeyError as e:
            raise SystemExit(f"missing from MD5 manifest or listing: {e}")
        rec = dict(x, dat_url=BASE + dat, dat_bytes=dat_bytes, dat_md5=dat_md5,
                   lbl_url=BASE + lbl, lbl_bytes=lbl_bytes, lbl_md5=lbl_md5)
        if dat_bytes != RECORD_BYTES:
            excluded.append(dict(rec, reason=f"archived .dat is {dat_bytes} bytes, not {RECORD_BYTES} (truncated product)"))
            continue
        if not 1000 < lbl_bytes < 100000:
            raise SystemExit(f"odd label size {lbl}")
        out.append(rec)
    out.sort(key=lambda r: (r["sol"], float(r["sclk"]), r["product_id"]))
    if len({r["product_id"] for r in out}) != len(out) or len({r["sclk"] for r in out}) != len(out):
        raise SystemExit("duplicate products or SCLKs")
    for i, r in enumerate(out, 1):
        r["ordinal"] = i
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SOURCE_FIELDS, delimiter="\t", lineterminator="\n",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    with open(a.excluded, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["sol", "product_id", "dat_url", "dat_bytes", "dat_md5", "reason"],
                           delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(excluded)
    total = sum(r["dat_bytes"] + r["lbl_bytes"] for r in out)
    print(f"eea_index_rows={len(rows)} pinned={len(out)} excluded={len(excluded)} "
          f"sols={len({r['sol'] for r in out})} dat_bytes={sum(r['dat_bytes'] for r in out)} "
          f"lbl_bytes={sum(r['lbl_bytes'] for r in out)} total_bytes={total}", file=sys.stderr)


def load_tsv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


# --------------------------------------------------------------------------
# Download validation and build
# --------------------------------------------------------------------------
def local_name(url):
    return url.rsplit("/", 1)[1]


def check_pair(ddir, r):
    lraw = (ddir / local_name(r["lbl_url"])).read_bytes()
    draw = (ddir / local_name(r["dat_url"])).read_bytes()
    if len(lraw) != int(r["lbl_bytes"]) or hashlib.md5(lraw).hexdigest() != r["lbl_md5"]:
        raise ValueError("label size/md5")
    if len(draw) != int(r["dat_bytes"]) or hashlib.md5(draw).hexdigest() != r["dat_md5"]:
        raise ValueError("data size/md5")
    facts = check_label(lraw.decode("ascii"), r["product_id"])
    if facts["sol"] != int(r["sol"]) or facts["sequence_id"] != r["sequence_id"]:
        raise ValueError("label sol/sequence disagree with sources.tsv")
    if abs(float(facts["sclk"]) - float(r["sclk"])) > 1.0:
        raise ValueError(f"label SCLK {facts['sclk']} disagrees with index {r['sclk']}")
    values, meta = decode(draw)
    return facts, values, meta


def cmd_check(a):
    ddir = Path(a.download_dir)
    rows = load_tsv(a.sources)
    for r in rows:
        try:
            check_pair(ddir, r)
        except (ValueError, OSError, UnicodeDecodeError, KeyError) as e:
            raise SystemExit(f"{r['product_id']}: {e}")
    print(f"validated_products={len(rows)} dat_bytes={sum(int(r['dat_bytes']) for r in rows)}")


def cmd_build(a):
    ddir = Path(a.download_dir)
    sdir = Path(a.samples_dir)
    root = Path(a.data_root).resolve()
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.u32"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    rows = load_tsv(a.sources)
    index, records, dropped, seen, seen_key = [], [], [], {}, {}
    for r in rows:
        try:
            facts, values, meta = check_pair(ddir, r)
        except (ValueError, OSError, UnicodeDecodeError, KeyError) as e:
            raise SystemExit(f"{r['product_id']}: {e}")
        st = hist_stats(values)
        why = quality_reason(st)
        payload = struct.pack(f"<{CHANNELS}I", *values)
        digest = hashlib.sha256(payload).hexdigest()
        # Housekeeping acquisition key (CHMN_EDR_HOUSEKEEPING.FMT): TIME (BE
        # uint32, bytes 192:196) and RAW_FRAME_NUMBER (BE uint16, bytes 218:220).
        acq_key = (meta["hk_time"], meta["hk_raw_frame_number"])
        if not why and digest in seen:
            why = f"duplicate histogram payload of {seen[digest]} (re-downlink)"
        if not why and acq_key in seen_key:
            why = ("re-processed/re-downlinked minor frame: same housekeeping TIME and "
                   f"RAW_FRAME_NUMBER {list(acq_key)} as {seen_key[acq_key]}")
        rec = dict(product_id=r["product_id"].upper(), sol=int(r["sol"]), sclk=facts["sclk"],
                   start_time=facts["start_time"], sequence_id=r["sequence_id"],
                   release_id=facts["release_id"], **meta, **st)
        if why:
            dropped.append({"product_id": r["product_id"].upper(), "sol": int(r["sol"]), "reason": why,
                            "total_counts": st["total_counts"], "pedestal_share": st["pedestal_share"],
                            "last_nonzero_channel": st["last_nonzero_channel"],
                            "hk_key": list(acq_key)})
            print(f"dropped {r['product_id']}: {why}")
            continue
        out = sdir / f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product_id']}.u32"
        out.write_bytes(payload)
        seen[digest] = r["product_id"].upper()
        seen_key[acq_key] = r["product_id"].upper()
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(root)),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": HIST_BYTES, "value_count": CHANNELS,
            "shape": [CHANNELS], "axes": ["energy_channel"],
            "product_id": r["product_id"].upper(), "sol": int(r["sol"]), "sclk": facts["sclk"],
            "sequence_id": r["sequence_id"], "min": st["min"], "max": st["max"],
            "sha256": digest,
        })
        records.append(rec)
    with open(a.index, "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")

    def q(key):
        v = sorted(x[key] for x in records)
        return [v[0], v[len(v) // 20], v[len(v) // 2], v[(19 * len(v)) // 20], v[-1]] if v else None

    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "pinned": len(rows),
        "emitted": len(index), "dropped_count": len(dropped), "dropped": dropped,
        "total_bytes": len(index) * HIST_BYTES,
        "sols": len({x["sol"] for x in records}),
        "sol_range": [min(x["sol"] for x in records), max(x["sol"] for x in records)] if records else None,
        "quantiles_min_p5_median_p95_max": {k: q(k) for k in (
            "total_counts", "pedestal_share", "last_nonzero_channel", "zero_channels",
            "distinct_values", "channels_above_u16", "max")},
        "records": records,
    }
    Path(a.stats).write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"emitted={len(index)} dropped={len(dropped)} bytes={len(index) * HIST_BYTES} "
          f"sols={summary['sols']} sol_range={summary['sol_range']}")
    for k, v in summary["quantiles_min_p5_median_p95_max"].items():
        print(f"  {k}: {v}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("listings"); p.add_argument("--index", required=True)
    p = sub.add_parser("discover")
    for k in ("--index", "--md5", "--listing-dir", "--out", "--excluded"):
        p.add_argument(k, required=True)
    p = sub.add_parser("check"); p.add_argument("--sources", required=True); p.add_argument("--download-dir", required=True)
    p = sub.add_parser("build")
    for k in ("--sources", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(k, required=True)
    a = ap.parse_args()
    {"listings": cmd_listings, "discover": cmd_discover, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
