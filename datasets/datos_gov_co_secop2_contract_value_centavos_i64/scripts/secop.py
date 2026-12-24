#!/usr/bin/env python3
"""SECOP II (datos.gov.co jbjy-vk9h) helper: download-side validation and build.

Pure standard library, no networking (download.sh fetches with curl).

Subcommands
  selftest                       synthetic checks of the parser / converter
  check-meta --view F            license + schema evidence from /api/views/jbjy-vk9h.json
  count --file F                 print N from a SODA [{"n": "N"}] count response
  page-rows --file F             validate one CSV page, print its data-row count
  assemble ...                   validate pages of one month, write month CSV + provenance
  check-cached --csv F --provenance P   exit 0 if a cached month matches its provenance
  build ...                      emit int64 centavos samples + samples.jsonl
"""
import argparse
import array
import csv
import hashlib
import io
import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation

DATASET_ID = "datos_gov_co_secop2_contract_value_centavos_i64"
SERIES_ID = "valor_del_contrato_centavos_i64"
HEADER = ["id_contrato", "fecha_de_firma", "valor_del_contrato"]
HEADER_LINE = b'"id_contrato","fecha_de_firma","valor_del_contrato"\n'
VALUE_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}$")
ID_RE = re.compile(r"^[A-Za-z0-9._\-]+$")
INT64_MIN = -(1 << 63)
INT64_MAX = (1 << 63) - 1
MIN_MONTH_ROWS = 1000


class Fatal(Exception):
    pass


class Drift(Exception):
    """Server count changed or disagrees with the fetched rows (retryable)."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_months(resources):
    months = []
    with open(resources, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    if not lines or not lines[0].startswith("month\t"):
        raise Fatal(f"bad resources header in {resources}")
    for line in lines[1:]:
        if not line.strip():
            continue
        month, pinned = line.split("\t")
        if not re.match(r"^[0-9]{4}-[0-9]{2}$", month):
            raise Fatal(f"bad month {month!r}")
        months.append((month, int(pinned)))
    return months


def to_centavos(token):
    """Exact COP -> centavos. Returns (int or None, reason)."""
    if not VALUE_RE.match(token):
        raise Fatal(f"malformed valor_del_contrato token {token!r}")
    try:
        d = Decimal(token)
    except InvalidOperation as exc:
        raise Fatal(f"undecodable value {token!r}") from exc
    c = d * 100
    if c != c.to_integral_value():
        return None, "subcentavo"
    v = int(c)
    if v < INT64_MIN or v > INT64_MAX:
        return None, "overflow"
    return v, "ok"


def parse_rows(data, month=None):
    """Parse a CSV byte payload (with header). Yields (id, ts, value_token)."""
    if not data.startswith(HEADER_LINE):
        raise Fatal("CSV header mismatch: %r" % data[:80])
    text = data.decode("utf-8")
    if not text.endswith("\n"):
        raise Fatal("CSV payload not newline-terminated (truncated?)")
    rdr = csv.reader(io.StringIO(text, newline=""))
    hdr = next(rdr)
    if hdr != HEADER:
        raise Fatal(f"header {hdr}")
    prev_ts = ""
    for row in rdr:
        if len(row) != 3:
            raise Fatal(f"row with {len(row)} fields: {row!r}")
        rid, ts, val = row
        if not ID_RE.match(rid):
            raise Fatal(f"bad id_contrato {rid!r}")
        if not TS_RE.match(ts):
            raise Fatal(f"bad fecha_de_firma {ts!r} for {rid}")
        if month is not None and ts[:7] != month:
            raise Fatal(f"row {rid} fecha_de_firma {ts} outside month {month}")
        if ts < prev_ts:
            raise Fatal(f"order violation at {rid}: {ts} < {prev_ts}")
        prev_ts = ts
        if val == "":
            raise Fatal(f"empty valor_del_contrato for {rid}")
        yield rid, ts, val


# ----------------------------------------------------------------- commands

def cmd_selftest(_args):
    assert to_centavos("12000000") == (1200000000, "ok")
    assert to_centavos("6462933.33") == (646293333, "ok")
    assert to_centavos("0") == (0, "ok")
    assert to_centavos("12.300") == (1230, "ok")
    assert to_centavos("9899999.982") == (None, "subcentavo")
    assert to_centavos("440120345894223556") == (None, "overflow")
    assert to_centavos("92233720368547758.07") == (INT64_MAX, "ok")
    assert to_centavos("92233720368547758.08") == (None, "overflow")
    assert to_centavos("-5.5") == (-550, "ok")
    for bad in ("1e7", "", "1,000", " 5", "abc", "5."):
        try:
            to_centavos(bad)
        except Fatal:
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")
    payload = HEADER_LINE + (
        b'"CO1.PCCNTR.1","2020-01-01T00:00:00.000","15000000"\n'
        b'"CO1.PCCNTR.2","2020-01-01T00:00:00.000","1.25"\n'
        b'"CO1.PCCNTR.3","2020-01-31T23:59:59.999","3.141"\n'
    )
    rows = list(parse_rows(payload, "2020-01"))
    assert [r[2] for r in rows] == ["15000000", "1.25", "3.141"], rows
    for bad in (
        payload.replace(b"2020-01-31", b"2020-02-01"),       # outside month
        payload.replace(b"2020-01-31T23", b"2020-01-31 23"),  # timestamp format
        payload[:-1],                                     # truncated
        payload.replace(b'"3.141"', b'""'),                  # empty value
        payload.replace(b'"valor_del_contrato"', b'"valor"'),  # header
    ):
        try:
            list(parse_rows(bad, "2020-01"))
        except Fatal:
            pass
        else:
            raise AssertionError("accepted bad payload")
    # order violation
    bad = HEADER_LINE + (
        b'"A","2020-01-02T00:00:00.000","1"\n'
        b'"B","2020-01-01T00:00:00.000","1"\n'
    )
    try:
        list(parse_rows(bad, "2020-01"))
    except Fatal:
        pass
    else:
        raise AssertionError("accepted order violation")
    a = array.array("q", [1, -2, INT64_MAX])
    if sys.byteorder != "little":
        a.byteswap()
    assert a.tobytes()[:8] == b"\x01" + b"\x00" * 7
    print("selftest ok")


def cmd_check_meta(args):
    with open(args.view, encoding="utf-8") as fh:
        view = json.load(fh)
    if view.get("id") != "jbjy-vk9h":
        raise Fatal(f"view id {view.get('id')!r}")
    if view.get("licenseId") != "CC_40_BY_SA":
        raise Fatal(f"licenseId {view.get('licenseId')!r} != CC_40_BY_SA")
    lic = view.get("license") or {}
    if "by-sa/4.0" not in (lic.get("termsLink") or ""):
        raise Fatal(f"license termsLink {lic.get('termsLink')!r}")
    cols = {c.get("fieldName"): c.get("dataTypeName") for c in view.get("columns", [])}
    want = {"id_contrato": "text", "fecha_de_firma": "calendar_date", "valor_del_contrato": "number"}
    for k, t in want.items():
        if cols.get(k) != t:
            raise Fatal(f"column {k} type {cols.get(k)!r} != {t}")
    print(f"meta ok: licenseId={view['licenseId']} name={lic.get('name')!r} "
          f"attribution={view.get('attribution')!r} rowsUpdatedAt={view.get('rowsUpdatedAt')}")


def cmd_count(args):
    with open(args.file, encoding="utf-8") as fh:
        d = json.load(fh)
    if not (isinstance(d, list) and len(d) == 1 and "n" in d[0]):
        raise Fatal(f"unexpected count payload {d!r}")
    print(int(d[0]["n"]))


def cmd_page_rows(args):
    with open(args.file, "rb") as fh:
        data = fh.read()
    n = sum(1 for _ in parse_rows(data, args.month))
    print(n)


def cmd_assemble(args):
    pages = sorted(os.path.join(args.pages, f) for f in os.listdir(args.pages) if f.endswith(".csv"))
    if not pages:
        raise Fatal("no pages")
    seen = set()
    body = [HEADER_LINE]
    n = 0
    prev_ts = ""
    for p in pages:
        with open(p, "rb") as fh:
            data = fh.read()
        for rid, ts, val in parse_rows(data, args.month):
            if rid in seen:
                raise Drift(f"duplicate id_contrato {rid} across pages (live table shifted)")
            seen.add(rid)
            if ts < prev_ts:
                raise Drift(f"cross-page order violation at {rid}")
            prev_ts = ts
            to_centavos(val)  # format check (fatal on malformed)
            n += 1
        body.append(data[len(HEADER_LINE):])
    cb, ca = args.count_before, args.count_after
    if not (n == cb == ca):
        raise Drift(f"month {args.month}: fetched={n} count_before={cb} count_after={ca}")
    if n < MIN_MONTH_ROWS:
        raise Fatal(f"month {args.month} has {n} rows < {MIN_MONTH_ROWS}")
    tmp = args.out + ".tmp"
    with open(tmp, "wb") as fh:
        for b in body:
            fh.write(b)
    os.replace(tmp, args.out)
    prov = {
        "dataset_id": DATASET_ID,
        "month": args.month,
        "server_count": cb,
        "fetched_rows": n,
        "pinned_authoring_count": args.pinned,
        "pages": len(pages),
        "bytes": os.path.getsize(args.out),
        "sha256": sha256_file(args.out),
        "fetched_at_utc": args.fetched_at,
        "truth_last_modified": args.truth_last_modified,
        "query": args.query,
    }
    with open(args.provenance + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(prov, fh, indent=1, sort_keys=True)
    os.replace(args.provenance + ".tmp", args.provenance)
    drift = n - args.pinned
    print(f"month={args.month} rows={n} server_count={cb} pinned={args.pinned} drift={drift:+d} "
          f"pages={len(pages)} bytes={prov['bytes']} sha256={prov['sha256']}")


def load_provenance(csv_path, prov_path, month=None):
    with open(prov_path, encoding="utf-8") as fh:
        prov = json.load(fh)
    if month is not None and prov.get("month") != month:
        raise Fatal(f"provenance month {prov.get('month')} != {month}")
    if os.path.getsize(csv_path) != prov["bytes"]:
        raise Fatal(f"{csv_path}: size differs from provenance")
    if sha256_file(csv_path) != prov["sha256"]:
        raise Fatal(f"{csv_path}: sha256 differs from provenance")
    if prov["fetched_rows"] != prov["server_count"]:
        raise Fatal(f"{csv_path}: provenance fetched_rows != server_count")
    return prov


def cmd_check_cached(args):
    try:
        load_provenance(args.csv, args.provenance)
    except (Fatal, OSError, ValueError, KeyError) as exc:
        print(f"cache invalid: {exc}")
        return 1
    return 0


def cmd_build(args):
    months = read_months(args.resources)
    sdir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    tot = {"rows": 0, "kept": 0, "subcentavo": 0, "overflow": 0, "zeros": 0, "fractional_kept": 0}
    per_month = []
    with open(args.index + ".tmp", "w", encoding="utf-8") as idx:
        for month, pinned in months:
            stem = "secop2_" + month.replace("-", "")
            csv_path = os.path.join(args.downloads, "months", stem + ".csv")
            prov_path = os.path.join(args.downloads, "provenance", month + ".json")
            prov = load_provenance(csv_path, prov_path, month)
            with open(csv_path, "rb") as fh:
                data = fh.read()
            vals = array.array("q")
            st = {"rows": 0, "kept": 0, "subcentavo": 0, "overflow": 0, "zeros": 0, "fractional_kept": 0}
            dropped_ids = []
            seen = set()
            for rid, _ts, tok in parse_rows(data, month):
                if rid in seen:
                    raise Fatal(f"duplicate id {rid} in {month}")
                seen.add(rid)
                st["rows"] += 1
                v, why = to_centavos(tok)
                if v is None:
                    st[why] += 1
                    dropped_ids.append((rid, tok, why))
                    continue
                st["kept"] += 1
                if v == 0:
                    st["zeros"] += 1
                if v % 100:
                    st["fractional_kept"] += 1
                vals.append(v)
            if st["rows"] != prov["fetched_rows"]:
                raise Fatal(f"{month}: parsed {st['rows']} rows, provenance says {prov['fetched_rows']}")
            if st["kept"] < MIN_MONTH_ROWS:
                raise Fatal(f"{month}: only {st['kept']} values")
            lo, hi = min(vals), max(vals)
            if lo == hi:
                raise Fatal(f"{month}: constant sample")
            if sys.byteorder != "little":
                vals.byteswap()
            out = os.path.join(sdir, stem + ".bin")
            with open(out, "wb") as fh:
                fh.write(vals.tobytes())
            rel = os.path.relpath(out, args.data_root)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": 8 * st["kept"],
                "value_count": st["kept"],
                "signing_month": month,
                "source_rows": st["rows"],
                "dropped_subcentavo": st["subcentavo"],
                "dropped_int64_overflow": st["overflow"],
                "zero_values": st["zeros"],
                "min": lo,
                "max": hi,
                "source_sha256": prov["sha256"],
            }
            idx.write(json.dumps(row, sort_keys=True) + "\n")
            for k in tot:
                tot[k] += st[k]
            per_month.append({"month": month, **st, "dropped": dropped_ids})
            print(f"{month}: rows={st['rows']} kept={st['kept']} subcentavo={st['subcentavo']} "
                  f"overflow={st['overflow']} zeros={st['zeros']} min={lo} max={hi}")
    os.replace(args.index + ".tmp", args.index)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump({"totals": tot, "months": per_month}, fh, indent=1)
    zshare = tot["zeros"] / tot["kept"]
    print(f"TOTAL samples={len(months)} rows={tot['rows']} kept={tot['kept']} "
          f"bytes={8 * tot['kept']} dropped_subcentavo={tot['subcentavo']} "
          f"dropped_overflow={tot['overflow']} zeros={tot['zeros']} ({zshare:.4%}) "
          f"fractional_kept={tot['fractional_kept']} ({tot['fractional_kept'] / tot['kept']:.4%})")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-meta"); p.add_argument("--view", required=True)
    p = sub.add_parser("count"); p.add_argument("--file", required=True)
    p = sub.add_parser("page-rows"); p.add_argument("--file", required=True); p.add_argument("--month")
    p = sub.add_parser("assemble")
    for a in ("--month", "--pages", "--out", "--provenance", "--fetched-at", "--truth-last-modified", "--query"):
        p.add_argument(a, required=True)
    for a in ("--count-before", "--count-after", "--pinned"):
        p.add_argument(a, type=int, required=True)
    p = sub.add_parser("check-cached"); p.add_argument("--csv", required=True); p.add_argument("--provenance", required=True)
    p = sub.add_parser("build")
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    fn = {
        "selftest": cmd_selftest, "check-meta": cmd_check_meta, "count": cmd_count,
        "page-rows": cmd_page_rows, "assemble": cmd_assemble, "check-cached": cmd_check_cached,
        "build": cmd_build,
    }[args.cmd]
    try:
        rc = fn(args)
    except Drift as exc:
        print(f"DRIFT: {exc}", file=sys.stderr)
        return 3
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 2
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
