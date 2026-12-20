"""Independent verifier for ons_brazil_geracao_usina_hourly_generation_kw_i32.

Re-derives every sample from the local downloads with a separate code path
and byte-compares it with the built sample:

  * parquet columns are located with minipq.describe directly (not ons_pq),
    only cod_modalidadeoperacao, id_ons and val_geracao are decoded;
  * the small-plant aggregate groups are excluded by their id_ons prefix
    'PQU_' (the build excludes by cod_modalidadeoperacao and asserts the two
    agree); individually listed 'TIPO III' plants (ONS: no relationship with
    ONS, data are generation forecasts) are excluded by modality, and their
    row count is checked against the index field excluded_tipo3_rows;
  * decimal text is parsed by hand (integer mantissa and power-of-ten shift),
    not with decimal.Decimal as in the build; the same missing-value policy
    applies (null / empty val_geracao dropped, off-lattice fatal).

It also re-derives the 2025_02 sample from the official semicolon CSV of the
same month (a different serialization of the same table), which checks the
parquet decoder end to end, checks the index and manifest totals, and rejects
constant, zero-dominated, low-cardinality or duplicate samples.
"""

from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import os
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "ons_brazil_geracao_usina_hourly_generation_kw_i32"
SERIES_ID = "ons_geracao_usina_hourly_kw_i32"
CSV_CHECK_MONTH = "2025_02"
CSV_CHECK_FILE = "GERACAO_USINA-2_2025_02.csv"
REQUIRED_INDEX = [
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count",
]


class VerifyError(ValueError):
    pass


class OffLatticeError(VerifyError):
    pass


# Months the build excludes because some values carry a 4th decimal (0.1 kW);
# verify independently confirms each listed month is off-lattice and absent
# from the index, and that every other month is on-lattice and present.
OFF_LATTICE_MONTHS = ("2022_05", "2023_12", "2025_09")


def kw_from_text(s: str) -> int:
    """Hand-rolled exact parse of decimal text (optionally with exponent) to kW."""
    neg = s[:1] == "-"
    body = s[1:] if s[:1] in "+-" else s
    mant, sep, exp_s = body.replace("e", "E").partition("E")
    exp = 0
    if sep:
        e = exp_s[1:] if exp_s[:1] in "+-" else exp_s
        if not e.isascii() or not e.isdigit():
            raise VerifyError(f"bad exponent in {s!r}")
        exp = int(exp_s)
    ip, dot, fp = mant.partition(".")
    if not ip or not (ip + fp).isascii() or not (ip + fp).isdigit() or (dot and not fp):
        raise VerifyError(f"bad number {s!r}")
    digits = int(ip + fp)
    shift = 3 + exp - len(fp)
    if shift >= 0:
        kw = digits * 10**shift
    else:
        kw, rem = divmod(digits, 10**-shift)
        if rem:
            raise OffLatticeError(f"{s!r} is off the 0.001 MW lattice")
    kw = -kw if neg else kw
    if not -(2**31) <= kw < 2**31:
        raise VerifyError(f"{s!r} outside int32")
    return kw


def derive_month_parquet(path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - (1 << 20)))
        meta, _ = minipq.read_footer(fh.read(), size)
        info = minipq.describe(meta)
        if len(info["row_groups"]) != 1:
            raise VerifyError(f"{path}: expected one row group")
        cols = {c["path"]: c for c in info["row_groups"][0]["columns"]}
        mods = list(minipq.iter_byte_array_column(fh, cols["cod_modalidadeoperacao"], 1))
        ids = list(minipq.iter_byte_array_column(fh, cols["id_ons"], 1))
        vals = list(minipq.iter_byte_array_column(fh, cols["val_geracao"], 1))
    if not (len(mods) == len(ids) == len(vals) == info["num_rows"]):
        raise VerifyError(f"{path}: column lengths disagree")
    out = array.array("i")
    tipo3 = 0
    for m, i, v in zip(mods, ids, vals):
        if i is None or m is None:
            raise VerifyError(f"{path}: null id_ons or modality")
        if i[:4] == b"PQU_":
            continue
        if m == b"TIPO III":
            tipo3 += 1
            continue
        if not v:  # None or b"": missing, dropped
            continue
        out.append(kw_from_text(v.decode("ascii")))
    return out, tipo3


def derive_month_csv(path):
    out = array.array("i")
    with open(path, "rb") as fh:
        header = fh.readline().rstrip(b"\r\n").decode("utf-8-sig").split(";")
        i_id, i_val = header.index("id_ons"), header.index("val_geracao")
        i_mod = header.index("cod_modalidadeoperacao")
        for line in fh:
            line = line.rstrip(b"\r\n")
            if not line:
                continue
            f = line.split(b";")
            if len(f) != len(header):
                raise VerifyError(f"{path}: row with {len(f)} fields")
            if f[i_id].startswith(b"PQU_") or f[i_mod] == b"TIPO III" or not f[i_val]:
                continue
            out.append(kw_from_text(f[i_val].decode("ascii")))
    return out


def read_sources(path):
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]


def to_le_bytes(arr):
    a = array.array("i", arr)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def check_sample(arr, row):
    n = len(arr)
    counts = collections.Counter(arr)
    top_val, top_n = counts.most_common(1)[0]
    problems = []
    if n < 100_000:
        problems.append(f"only {n} values")
    if len(counts) < 1000:
        problems.append(f"only {len(counts)} distinct values")
    if top_n > 0.8 * n:
        problems.append(f"value {top_val} fills {top_n / n:.1%}")
    expect = {
        "value_count": n,
        "min": min(arr),
        "max": max(arr),
        "zero_count": counts.get(0, 0),
        "negative_count": sum(c for k, c in counts.items() if k < 0),
        "distinct_count": len(counts),
    }
    for k, v in expect.items():
        if row.get(k) != v:
            problems.append(f"index {k}={row.get(k)} but re-derived {v}")
    return problems, expect


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    with open(args.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise VerifyError("manifest must declare exactly the one primary series")
    series = series[0]

    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path) as fh:
        rows = [json.loads(ln) for ln in fh if ln.strip()]
    by_file = {r["source_file"]: r for r in rows}
    sources = read_sources(args.sources)
    used = [s for s in sources if s["month"] not in OFF_LATTICE_MONTHS]
    if len(used) != len(sources) - len(OFF_LATTICE_MONTHS):
        raise VerifyError("an excluded month is missing from sources.tsv")
    if len(rows) != len(used) or len(by_file) != len(rows):
        raise VerifyError(f"index has {len(rows)} rows for {len(used)} used sources")

    failures = []
    digests = {}
    derived_by_month = {}
    tipo3_total = 0
    for src in sources:
        name = os.path.basename(src["key"])
        row = by_file.get(name)
        if src["month"] in OFF_LATTICE_MONTHS:
            if row is not None:
                failures.append(f"{name}: excluded month has an index row")
            try:
                derive_month_parquet(os.path.join(dl, name))
            except OffLatticeError as exc:
                print(f"{src['month']} excluded (off-lattice confirmed: {exc})", flush=True)
            else:
                failures.append(f"{name}: listed as off-lattice but every value is whole kW")
            continue
        if row is None:
            failures.append(f"{name}: no index row")
            continue
        for k in REQUIRED_INDEX:
            if k not in row:
                failures.append(f"{name}: index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != (
            DATASET_ID, SERIES_ID, "int", 32, "little", 4
        ):
            failures.append(f"{name}: wrong index typing {row}")
        derived, tipo3 = derive_month_parquet(os.path.join(dl, name))
        if row.get("excluded_tipo3_rows") != tipo3:
            failures.append(f"{name}: index excluded_tipo3_rows={row.get('excluded_tipo3_rows')} but verifier counts {tipo3}")
        tipo3_total += tipo3
        derived_by_month[src["month"]] = derived
        payload = to_le_bytes(derived)
        sample_path = os.path.join(root, row["sample_path"])
        with open(sample_path, "rb") as fh:
            stored = fh.read()
        if stored != payload:
            failures.append(f"{name}: stored sample differs from re-derived values")
        if row["sample_size_bytes"] != len(stored) or row["value_count"] * 4 != len(stored):
            failures.append(f"{name}: index size fields disagree with file ({len(stored)} bytes)")
        digest = hashlib.sha256(stored).hexdigest()
        if row.get("sha256") != digest:
            failures.append(f"{name}: index sha256 mismatch")
        if digest in digests:
            failures.append(f"{name}: byte-identical to {digests[digest]}")
        digests[digest] = name
        problems, facts = check_sample(derived, row)
        failures += [f"{name}: {p}" for p in problems]
        print(f"{src['month']} values={facts['value_count']} zeros={facts['zero_count']} neg={facts['negative_count']} "
              f"distinct={facts['distinct_count']} tipo3_excluded={tipo3} min={facts['min']} max={facts['max']} {'OK' if not problems else 'FAIL'}", flush=True)

    # cross-serialization check: the CSV of one month must give the same values
    csv_path = os.path.join(dl, CSV_CHECK_FILE)
    from_csv = derive_month_csv(csv_path)
    if from_csv != derived_by_month.get(CSV_CHECK_MONTH):
        failures.append(f"{CSV_CHECK_MONTH}: CSV-derived values differ from parquet-derived values")
    else:
        print(f"csv cross-check {CSV_CHECK_MONTH}: {len(from_csv)} values identical to parquet decode")

    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    if series["sample_count"] != len(rows):
        failures.append(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        failures.append(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if series["numeric_kind"] != "int" or series["bit_width"] != 32 or series["role"] != "primary":
        failures.append("manifest series typing mismatch")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if total_values < 10_000 or median < 1_000 or total_bytes > 1_000_000_000:
        failures.append(f"floor/cap violated: values={total_values} median={median} bytes={total_bytes}")
    if failures:
        for f in failures:
            print("FAIL", f)
        raise SystemExit(1)
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median} "
          f"excluded_tipo3_rows={tipo3_total}")


if __name__ == "__main__":
    main()
