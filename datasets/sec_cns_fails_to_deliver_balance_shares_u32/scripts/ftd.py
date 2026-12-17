#!/usr/bin/env python3
"""SEC fails-to-deliver (NSCC CNS) half-month files -> uint32 QUANTITY samples.

Subcommands:
  validate-zip  structural check of one downloaded zip (used by download.sh)
  build         emit one little-endian uint32 sample per half-month file
  verify        independent re-derivation (second parser) + index/manifest checks
  selftest      run both parsers on synthetic members

Pure standard library. Parser A (build) walks lines and splits on '|'.
Parser B (verify) classifies lines with anchored regular expressions over the
whole decoded member. Both apply the same policy:

  * line 1 must be the exact header
    'SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE'
  * 'Trailer record count N' / 'Trailer total quantity of shares S' lines
    are trailer metadata (not data); empty lines are ignored
  * every other line is a data line: it is kept only when it has exactly
    5 pipes and field 3 (QUANTITY (FAILS)) is all ASCII digits; otherwise it
    is skipped and counted (skipped_bad_fieldcount / skipped_bad_quantity)
  * QUANTITY == 0 is dropped and counted (zero_quantity_dropped)
  * QUANTITY >= 2^32 is fatal
  * skipped + dropped above MAX_SKIP_FRACTION of data lines is fatal
  * SETTLEMENT DATE must be 8 digits in the file's calendar month for all
    but MAX_OUT_OF_MONTH_FRACTION of kept rows (else the file is mislabelled)
  * when present and nothing was skipped, trailer record count must equal the
    number of data lines and trailer total must equal the sum of quantities
"""
import argparse
import array
import hashlib
import json
import os
import re
import statistics
import sys
import tomllib
import zipfile

DATASET_ID = "sec_cns_fails_to_deliver_balance_shares_u32"
SERIES_ID = "sec_cns_ftd_quantity_u32"
HEADER = "SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE"
TRAILER_COUNT_RE = re.compile(r"^Trailer record count (\d+)$")
TRAILER_TOTAL_RE = re.compile(r"^Trailer total quantity of shares (\d+)$")
MAX_SKIP_FRACTION = 0.001
MAX_OUT_OF_MONTH_FRACTION = 0.01
U32_LIMIT = 1 << 32
EXPECTED_FIRST = "200907a"
EXPECTED_LAST = "202611b"
EXPECTED_FILES = 418


class Fatal(Exception):
    pass


def expected_periods():
    out = []
    y, m = int(EXPECTED_FIRST[:4]), int(EXPECTED_FIRST[4:6])
    while True:
        for h in "ab":
            k = f"{y:04d}{m:02d}{h}"
            if EXPECTED_FIRST <= k <= EXPECTED_LAST:
                out.append(k)
        if f"{y:04d}{m:02d}" >= EXPECTED_LAST[:6]:
            break
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def load_resources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        if head != ["period", "url", "size_bytes", "member", "last_modified", "sha256"]:
            raise Fatal(f"unexpected resources.tsv header {head}")
        for line in fh:
            if not line.strip():
                continue
            period, url, size, member, lastmod, sha = line.rstrip("\n").split("\t")
            rows.append({"period": period, "url": url, "size": int(size), "member": member,
                         "last_modified": lastmod, "sha256": sha,
                         "zip_name": url.rsplit("/", 1)[1]})
    periods = [r["period"] for r in rows]
    if periods != expected_periods() or len(periods) != EXPECTED_FILES:
        raise Fatal("resources.tsv must list exactly one file per half-month "
                    f"{EXPECTED_FIRST}..{EXPECTED_LAST} in order ({EXPECTED_FILES} files)")
    for r in rows:
        if not re.fullmatch(r"cnsfails" + r["period"] + r"(_\d+)?\.zip", r["zip_name"]):
            raise Fatal(f"zip name {r['zip_name']} does not match period {r['period']}")
    return rows


def read_member(zip_path, period):
    """Return (member_name, decoded latin-1 text). Exactly one member required."""
    with zipfile.ZipFile(zip_path) as zf:
        all_infos = [i for i in zf.infolist() if not i.is_dir()]
        # Ignore macOS resource-fork debris if any archive carries it.
        infos = [i for i in all_infos
                 if not i.filename.startswith("__MACOSX/")
                 and not os.path.basename(i.filename).startswith("._")]
        if len(infos) != len(all_infos):
            print(f"WARNING: {zip_path}: ignored macOS metadata members "
                  f"{[i.filename for i in all_infos if i not in infos]}", file=sys.stderr)
        if len(infos) != 1:
            raise Fatal(f"{zip_path}: expected exactly one member, got {[i.filename for i in infos]}")
        info = infos[0]
        # Upstream member naming is not uniform: 'cnsfail201305a.txt' (201305a),
        # 'SEC Failed To Deliver April 2022 second half.txt' (202204b),
        # 'cnsfails202205b' with no extension (202205b). The member name is
        # therefore informational only; identity is enforced from content (exact
        # header line, settlement dates inside the file's month, trailer count).
        if os.path.basename(info.filename).lower() != f"cnsfails{period}.txt":
            print(f"WARNING: {zip_path}: member {info.filename} is not the canonical "
                  f"cnsfails{period}.txt", file=sys.stderr)
        raw = zf.read(info)  # zipfile checks the CRC-32
    return info.filename, raw.decode("latin-1")


# --------------------------------------------------------------------------
# Parser A (build): line walk + split
# --------------------------------------------------------------------------
def parse_a(text, period):
    lines = text.split("\n")
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER:
        raise Fatal(f"{period}: header mismatch: {lines[0][:120] if lines else ''!r}")
    month = period[:6]
    vals = array.array("I")
    st = {"data_lines": 0, "kept": 0, "zero_quantity_dropped": 0, "skipped_bad_fieldcount": 0,
          "skipped_bad_quantity": 0, "empty_lines": 0, "out_of_month_rows": 0,
          "trailer_record_count": None, "trailer_total_quantity": None,
          "first_date": None, "last_date": None, "date_decreases": 0, "skipped_examples": []}
    prev_date = None
    qty_sum_all = 0
    for ln in lines[1:]:
        if ln == "":
            st["empty_lines"] += 1
            continue
        m = TRAILER_COUNT_RE.match(ln)
        if m:
            st["trailer_record_count"] = int(m.group(1))
            continue
        m = TRAILER_TOTAL_RE.match(ln)
        if m:
            st["trailer_total_quantity"] = int(m.group(1))
            continue
        st["data_lines"] += 1
        f = ln.split("|")
        if len(f) != 6:
            st["skipped_bad_fieldcount"] += 1
            if len(st["skipped_examples"]) < 5:
                st["skipped_examples"].append(ln[:160])
            continue
        q = f[3]
        if not (q.isascii() and q.isdigit()):
            st["skipped_bad_quantity"] += 1
            if len(st["skipped_examples"]) < 5:
                st["skipped_examples"].append(ln[:160])
            continue
        v = int(q)
        qty_sum_all += v
        if v == 0:
            st["zero_quantity_dropped"] += 1
            continue
        if v >= U32_LIMIT:
            raise Fatal(f"{period}: quantity {v} does not fit uint32: {ln[:160]!r}")
        d = f[0]
        if not (len(d) == 8 and d.isascii() and d.isdigit()):
            raise Fatal(f"{period}: malformed settlement date {d!r}")
        if d[:6] != month:
            st["out_of_month_rows"] += 1
        if st["first_date"] is None:
            st["first_date"] = d
        if prev_date is not None and d < prev_date:
            st["date_decreases"] += 1
        prev_date = d
        st["last_date"] = d
        vals.append(v)
    st["kept"] = len(vals)
    check_policy(st, qty_sum_all, period)
    return vals, st


def check_policy(st, qty_sum_all, period):
    dropped = st["zero_quantity_dropped"] + st["skipped_bad_fieldcount"] + st["skipped_bad_quantity"]
    if st["data_lines"] == 0 or st["kept"] == 0:
        raise Fatal(f"{period}: no data rows")
    if dropped > MAX_SKIP_FRACTION * st["data_lines"]:
        raise Fatal(f"{period}: skipped/dropped {dropped} of {st['data_lines']} data lines "
                    f"(> {MAX_SKIP_FRACTION:.1%}); examples {st.get('skipped_examples')}")
    if st["out_of_month_rows"] > MAX_OUT_OF_MONTH_FRACTION * st["kept"]:
        raise Fatal(f"{period}: {st['out_of_month_rows']} of {st['kept']} rows outside month {period[:6]}")
    unparsed = st["skipped_bad_fieldcount"] + st["skipped_bad_quantity"]
    trc, trt = st["trailer_record_count"], st["trailer_total_quantity"]
    if trc is not None and trc != st["data_lines"]:
        raise Fatal(f"{period}: trailer record count {trc} != data lines {st['data_lines']}")
    if trt is not None and unparsed == 0 and trt != qty_sum_all:
        raise Fatal(f"{period}: trailer total {trt} != sum of quantities {qty_sum_all}")


# --------------------------------------------------------------------------
# Parser B (verify): whole-text regex classification
# --------------------------------------------------------------------------
GOOD_RE = re.compile(r"^([^|\r\n]*)\|[^|\r\n]*\|[^|\r\n]*\|([0-9]+)\|[^|\r\n]*\|[^|\r\n]*\r?$", re.M)
LINE_RE = re.compile(r"^(.*?)\r?$", re.M)


def parse_b(text, period):
    nl = text.find("\n")
    first = text if nl < 0 else text[:nl]
    if re.fullmatch(re.escape(HEADER) + r"\r?", first) is None:
        raise Fatal(f"{period}: header mismatch (B)")
    rest = "" if nl < 0 else text[nl + 1:]
    tr_count = [int(x) for x in re.findall(r"^Trailer record count ([0-9]+)\r?$", rest, re.M)]
    tr_total = [int(x) for x in re.findall(r"^Trailer total quantity of shares ([0-9]+)\r?$", rest, re.M)]
    # physical lines after the header; a final terminator does not open a new line
    phys = rest.split("\n")
    if phys and phys[-1] == "":
        phys.pop()
    n_lines = len(phys)
    n_empty = sum(1 for ln in phys if ln in ("", "\r"))
    data_lines = n_lines - n_empty - len(tr_count) - len(tr_total)
    good = [(m.group(1), int(m.group(2))) for m in GOOD_RE.finditer(rest)]
    pipe5 = len(re.findall(r"^(?:[^|\n]*\|){5}[^|\n]*$", rest, re.M))
    zeros = sum(1 for _, v in good if v == 0)
    st = {
        "data_lines": data_lines,
        "zero_quantity_dropped": zeros,
        "skipped_bad_fieldcount": data_lines - pipe5,
        "skipped_bad_quantity": pipe5 - len(good),
        "trailer_record_count": tr_count[-1] if tr_count else None,
        "trailer_total_quantity": tr_total[-1] if tr_total else None,
        "out_of_month_rows": sum(1 for d, v in good if v and d[:6] != period[:6]),
    }
    vals = [v for _, v in good if v != 0]
    for d, v in good:
        if v and not re.fullmatch(r"[0-9]{8}", d):
            raise Fatal(f"{period}: malformed date (B) {d!r}")
    if any(v >= U32_LIMIT for v in vals):
        raise Fatal(f"{period}: value >= 2^32 (B)")
    st["kept"] = len(vals)
    check_policy(st, sum(v for _, v in good), period)
    return vals, st


# --------------------------------------------------------------------------
def cmd_validate_zip(a):
    res = {r["zip_name"]: r for r in load_resources(a.resources)}
    name = os.path.basename(a.zip)
    if name not in res:
        raise Fatal(f"{name} not in resources.tsv")
    r = res[name]
    if os.path.getsize(a.zip) != r["size"]:
        raise Fatal(f"{name}: size {os.path.getsize(a.zip)} != pinned {r['size']}")
    member, text = read_member(a.zip, r["period"])  # structural: fatal
    if not text.lstrip("\ufeff").startswith("SETTLEMENT DATE|"):
        raise Fatal(f"{name}: member {member} does not look like a fails-to-deliver table: "
                    f"{text[:120]!r}")
    try:
        vals, st = parse_a(text, r["period"])
    except Fatal as e:
        # Content policy is enforced strictly by build.sh / verify.sh; at download
        # time a policy deviation is recorded so one anomaly does not abort the run.
        print(f"CONTENT_WARNING {name} period={r['period']} member={member}: {e}")
        if a.warnings_file:
            with open(a.warnings_file, "a", encoding="utf-8") as fh:
                fh.write(f"{name}\t{r['period']}\t{member}\t{e}\n")
        return
    print(f"validated {name} period={r['period']} member={member} kept={st['kept']} "
          f"dates={st['first_date']}..{st['last_date']} trailer_count={st['trailer_record_count']}")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_build(a):
    rows = load_resources(a.resources)
    sdir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin"):
            os.remove(os.path.join(sdir, f))
    index_rows, stats, seen_sha = [], {}, {}
    tot_vals = tot_bytes = 0
    for r in rows:
        zp = os.path.join(a.downloads, r["zip_name"])
        if not os.path.isfile(zp) or os.path.getsize(zp) != r["size"]:
            raise Fatal(f"missing or wrong-size local file {zp}")
        member, text = read_member(zp, r["period"])
        vals, st = parse_a(text, r["period"])
        if sys.byteorder != "little":
            vals.byteswap()
        blob = vals.tobytes()
        if sys.byteorder != "little":
            vals.byteswap()
        out = os.path.join(sdir, f"cnsfails{r['period']}.bin")
        with open(out, "wb") as fh:
            fh.write(blob)
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen_sha:
            raise Fatal(f"{r['period']}: sample identical to {seen_sha[digest]}")
        seen_sha[digest] = r["period"]
        lst = list(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, a.data_root),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(blob), "value_count": len(vals),
            "period": r["period"], "source_url": r["url"], "source_member": member,
            "first_settlement_date": st["first_date"], "last_settlement_date": st["last_date"],
            "data_lines": st["data_lines"], "zero_quantity_dropped": st["zero_quantity_dropped"],
            "skipped_bad_fieldcount": st["skipped_bad_fieldcount"],
            "skipped_bad_quantity": st["skipped_bad_quantity"],
            "out_of_month_rows": st["out_of_month_rows"],
            "min": min(lst), "max": max(lst), "median": statistics.median_low(lst),
            "distinct_values": len(set(lst)), "frac_above_u16": round(sum(1 for v in lst if v > 65535) / len(lst), 6),
            "sha256": digest,
        }
        index_rows.append(row)
        stats[r["period"]] = st
        tot_vals += len(vals)
        tot_bytes += len(blob)
        print(f"{r['period']} kept={len(vals)} zeros={st['zero_quantity_dropped']} "
              f"skip_nf={st['skipped_bad_fieldcount']} skip_q={st['skipped_bad_quantity']} "
              f"oom={st['out_of_month_rows']} dates={st['first_date']}..{st['last_date']} "
              f"min={row['min']} med={row['median']} max={row['max']}")
    with open(a.index, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    agg = {k: sum(s[k] for s in stats.values()) for k in
           ("data_lines", "kept", "zero_quantity_dropped", "skipped_bad_fieldcount",
            "skipped_bad_quantity", "out_of_month_rows", "empty_lines", "date_decreases")}
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump({"totals": agg, "samples": len(index_rows), "values": tot_vals, "bytes": tot_bytes,
                   "per_file": stats}, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={tot_vals} bytes={tot_bytes} totals={json.dumps(agg, sort_keys=True)}")


def cmd_verify(a):
    rows = load_resources(a.resources)
    idx = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    if len(idx) != len(rows):
        raise Fatal(f"index rows {len(idx)} != resources {len(rows)}")
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise Fatal("manifest must declare exactly one primary series " + SERIES_ID)
    s = series[0]
    if (s["numeric_kind"], s["bit_width"], s["endianness"]) != ("uint", 32, "little"):
        raise Fatal("manifest dtype mismatch")
    tot_vals = tot_bytes = 0
    above16 = 0
    sizes = []
    shas = set()
    on_disk = {f for f in os.listdir(os.path.join(a.samples_dir, SERIES_ID)) if f.endswith(".bin")}
    if len(on_disk) != len(rows):
        raise Fatal(f"{len(on_disk)} .bin files on disk, expected {len(rows)}")
    for r, row in zip(rows, idx):
        if row["period"] != r["period"] or row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            raise Fatal(f"index order/identity mismatch at {r['period']}")
        for k, v in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if row[k] != v:
                raise Fatal(f"{r['period']}: index {k}={row[k]!r}")
        zp = os.path.join(a.downloads, r["zip_name"])
        if os.path.getsize(zp) != r["size"]:
            raise Fatal(f"{zp}: size mismatch")
        if r["sha256"] not in ("", "-") and sha256_file(zp) != r["sha256"]:
            raise Fatal(f"{zp}: sha256 mismatch")
        _, text = read_member(zp, r["period"])
        vals, st = parse_b(text, r["period"])
        expect = array.array("I", vals)
        if sys.byteorder != "little":
            expect.byteswap()
        blob = expect.tobytes()
        path = os.path.join(a.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            got = fh.read()
        if got != blob:
            raise Fatal(f"{r['period']}: sample bytes differ from independent re-derivation")
        if len(got) != row["sample_size_bytes"] or len(vals) != row["value_count"] or len(got) != 4 * len(vals):
            raise Fatal(f"{r['period']}: size/count mismatch")
        for k in ("zero_quantity_dropped", "skipped_bad_fieldcount", "skipped_bad_quantity",
                  "out_of_month_rows", "data_lines"):
            if st[k] != row[k]:
                raise Fatal(f"{r['period']}: {k} B={st[k]} index={row[k]}")
        if hashlib.sha256(got).hexdigest() != row["sha256"]:
            raise Fatal(f"{r['period']}: sample sha256 mismatch")
        if row["sha256"] in shas:
            raise Fatal(f"{r['period']}: duplicate sample content")
        shas.add(row["sha256"])
        mn, mx, md = min(vals), max(vals), statistics.median_low(vals)
        dist = len(set(vals))
        if (mn, mx, md, dist) != (row["min"], row["max"], row["median"], row["distinct_values"]):
            raise Fatal(f"{r['period']}: min/max/median/distinct mismatch")
        if mn < 1 or mx >= U32_LIMIT:
            raise Fatal(f"{r['period']}: value outside [1, 2^32)")
        if len(vals) < 1000 or dist < 100 or mn == mx:
            raise Fatal(f"{r['period']}: degenerate sample (n={len(vals)} distinct={dist})")
        a16 = sum(1 for v in vals if v > 65535)
        if a16 == 0:
            raise Fatal(f"{r['period']}: no value above 65535 (hollow 32-bit sample)")
        above16 += a16
        tot_vals += len(vals)
        tot_bytes += len(got)
        sizes.append(len(vals))
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != tot_bytes:
        raise Fatal(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                    f"!= realized {len(rows)}/{tot_bytes}")
    if statistics.median(sizes) < 1000 or tot_vals < 10000:
        raise Fatal("below acceptance floor")
    print(f"verify ok samples={len(rows)} values={tot_vals} bytes={tot_bytes} "
          f"median_values={statistics.median(sizes)} frac_above_u16={above16 / tot_vals:.4f}")


def cmd_selftest(_a):
    hdr = HEADER
    rows = [f"20240102|{i:09d}|SYM{i}|{q}|DESC {i}|1.{i:02d}" for i, q in
            enumerate([5, 70000, 1, 4294967295, 123456789] * 300)]
    bad = ["20240103|X|Y|12a|D|1.0", "20240103|X|Y|9|D|E|1.0", "20240103|X|Y|0|D|1.0"]
    total = sum(int(r.split("|")[3]) for r in rows)
    for eol in ("\r\n", "\n"):
        # clean file with trailer
        txt = eol.join([hdr] + rows + [f"Trailer record count {len(rows)}",
                                         f"Trailer total quantity of shares {total}"]) + eol
        va, sa = parse_a(txt, "202401a")
        vb, sb = parse_b(txt, "202401a")
        assert list(va) == vb and len(vb) == len(rows), "clean parse mismatch"
        assert sa["trailer_record_count"] == sb["trailer_record_count"] == len(rows)
        # dirty file within skip budget needs >= 3000 rows
        big = rows * 3
        txt2 = eol.join([hdr] + big[:10] + bad + big[10:] + [f"Trailer record count {len(big) + 3}"]) + eol
        va, sa = parse_a(txt2, "202401a")
        vb, sb = parse_b(txt2, "202401a")
        assert list(va) == vb and len(vb) == len(big)
        for k in ("zero_quantity_dropped", "skipped_bad_fieldcount", "skipped_bad_quantity", "data_lines"):
            assert sa[k] == sb[k], (k, sa[k], sb[k])
        assert (sa["zero_quantity_dropped"], sa["skipped_bad_fieldcount"], sa["skipped_bad_quantity"]) == (1, 1, 1)
        # too many skips must fail
        txt3 = eol.join([hdr] + rows[:100] + bad) + eol
        for p in (parse_a, parse_b):
            try:
                p(txt3, "202401a")
                raise AssertionError("skip threshold not enforced")
            except Fatal:
                pass
        # overflow must fail
        txt4 = eol.join([hdr] + rows + ["20240102|X|Y|4294967296|D|1.0"]) + eol
        for p in (parse_a, parse_b):
            try:
                p(txt4, "202401a")
                raise AssertionError("overflow not caught")
            except Fatal:
                pass
        # wrong trailer must fail
        txt5 = eol.join([hdr] + rows + ["Trailer record count 7"]) + eol
        for p in (parse_a, parse_b):
            try:
                p(txt5, "202401a")
                raise AssertionError("trailer mismatch not caught")
            except Fatal:
                pass
    assert len(expected_periods()) == EXPECTED_FILES
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate-zip"); p.add_argument("--resources", required=True); p.add_argument("--zip", required=True)
    p.add_argument("--warnings-file", default=None)
    p = sub.add_parser("build")
    for k in ("--resources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(k, required=True)
    p = sub.add_parser("verify")
    for k in ("--resources", "--downloads", "--samples-dir", "--index", "--manifest", "--data-root"):
        p.add_argument(k, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    try:
        {"validate-zip": cmd_validate_zip, "build": cmd_build, "verify": cmd_verify,
         "selftest": cmd_selftest}[a.cmd](a)
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
