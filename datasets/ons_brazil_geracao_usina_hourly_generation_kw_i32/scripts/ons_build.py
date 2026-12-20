"""Build int32 kW samples from the ONS GERACAO_USINA-2 monthly parquet files.

One sample per monthly file (natural record), values in source row order
(din_instante-major, then ONS's subsystem/state/plant order):

  * rows of the small-plant aggregate groups (cod_modalidadeoperacao
    'Pequenas Usinas (Tipo III)' / 'Pequenas Usinas (MMGD)', id_ons 'PQU_*')
    are excluded: ONS documents their values as generation forecasts, not
    verified generation;
  * rows of individually listed 'TIPO III' plants are excluded for the same
    reason: ONS's package notes say 'usinas Tipo III, que nao possuem
    relacionamento com o ONS, e os dados sao referentes a previsoes de
    geracao' (from 2023 they carry month-constant fills or all zeros);
  * any cod_modalidadeoperacao outside the observed set is fatal;
  * rows whose val_geracao is null or the empty string are missing and are
    dropped (whole plant-months that ONS did not publish);
  * every remaining val_geracao string (MWmed, decimal text such as
    '185.99600000' or '0E-8') is parsed exactly with decimal.Decimal and
    multiplied by 1000; a value off the 0.001 MW (= 1 kW) lattice, outside
    int32, or above the physical bound is fatal;
  * values are written as little-endian int32 kW.
"""

from __future__ import annotations

import argparse
import array
import collections
import decimal
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ons_pq  # noqa: E402

DATASET_ID = "ons_brazil_geracao_usina_hourly_generation_kw_i32"
SERIES_ID = "ons_geracao_usina_hourly_kw_i32"
GROUP_MODALITIES = {"Pequenas Usinas (Tipo III)", "Pequenas Usinas (MMGD)"}
TIPO3_MODALITY = "TIPO III"
KEPT_MODALITIES = {"TIPO I", "TIPO II-A", "TIPO II-B", "TIPO II-C", "Conjunto de Usinas"}
KNOWN_MODALITIES = KEPT_MODALITIES | GROUP_MODALITIES | {TIPO3_MODALITY}
MAX_ABS_KW = 20_000_000  # 20 GW: above Itaipu's 14 GW, the largest SIN plant
NUMBER_RE = re.compile(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")
CTX = decimal.Context(prec=60, traps=[decimal.InvalidOperation, decimal.Inexact, decimal.Overflow])


class BuildError(ValueError):
    pass


class OffLatticeError(BuildError):
    pass


# Months whose files contain values with a 4th decimal (0.1 kW resolution),
# found by scanning all 48 files (2026-12-20): 2022_05 (23 values, two wind
# Conjuntos), 2023_12 (263 values, ~2 hours of hydro plants), 2025_09 (27
# values, two wind Conjuntos and a thermal plant). They are excluded whole
# rather than rounded; in every other month an off-lattice value is fatal, and
# a listed month that turns out to be on-lattice is fatal too.
OFF_LATTICE_MONTHS = {"2022_05": 23, "2023_12": 263, "2025_09": 27}


def to_kw(raw: bytes) -> int:
    """Exact MWmed decimal text -> integer kW; anything off-lattice is fatal."""
    text = raw.decode("ascii")
    if not NUMBER_RE.match(text):
        raise BuildError(f"unparseable val_geracao {raw!r}")
    d = CTX.create_decimal(text)
    k = CTX.scaleb(d, 3)
    if k != k.to_integral_value(context=CTX):
        raise OffLatticeError(f"val_geracao {raw!r} is not on the 0.001 MW lattice")
    kw = int(k)
    if abs(kw) > MAX_ABS_KW:
        raise BuildError(f"val_geracao {raw!r} exceeds the physical bound")
    return kw


def read_sources(path):
    out = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                out.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return out


def count_off_lattice(vals):
    """Number of non-group, non-empty values that are not whole kW."""
    n = 0
    for v in vals:
        try:
            to_kw(v)
        except OffLatticeError:
            n += 1
    return n


def build_month(path, ym, min_values=100_000, min_distinct=1000):
    """Decode one monthly file; return (array('i') of kW, stats dict)."""
    year, month = int(ym[:4]), int(ym[5:7])
    fh, info, cols = ons_pq.open_month(path)
    rows = info["num_rows"]
    with fh:
        stamps = list(ons_pq.iter_int96_column(fh, cols["din_instante"]))
        modal = ons_pq.read_strings(fh, cols["cod_modalidadeoperacao"])
        ids = ons_pq.read_strings(fh, cols["id_ons"])
        vals = ons_pq.read_strings(fh, cols["val_geracao"])
    if not (len(stamps) == len(modal) == len(ids) == len(vals) == rows):
        raise BuildError(f"{ym}: column lengths disagree")
    # row order is din_instante-major and covers exactly the month's hours
    hours = ons_pq.month_hours(year, month)
    distinct = []
    prev = None
    for raw in stamps:
        if raw is None:
            raise BuildError(f"{ym}: null din_instante")
        if raw != prev:
            distinct.append(ons_pq.int96_to_datetime(raw))
            prev = raw
    if distinct != hours:
        raise BuildError(f"{ym}: din_instante runs are not the {len(hours)} hours of the month in order")
    if ym in OFF_LATTICE_MONTHS:
        kept = [
            v for m, i, v in zip(modal, ids, vals)
            if not i.startswith(b"PQU_") and m != TIPO3_MODALITY.encode() and v
        ]
        n_off = count_off_lattice(kept)
        if n_off != OFF_LATTICE_MONTHS[ym]:
            raise BuildError(f"{ym}: expected {OFF_LATTICE_MONTHS[ym]} off-lattice values, found {n_off}")
        raise OffLatticeError(f"{ym}: {n_off} values off the 1 kW lattice; month excluded")
    out = array.array("i")
    excluded = tipo3 = missing = 0
    forms = collections.Counter()
    for m, i, v in zip(modal, ids, vals):
        if m is None or i is None:
            raise BuildError(f"{ym}: null modality or id_ons")
        ms = m.decode("utf-8")
        if ms not in KNOWN_MODALITIES:
            raise BuildError(f"{ym}: unknown cod_modalidadeoperacao {ms!r}")
        is_group = ms in GROUP_MODALITIES
        if is_group != i.startswith(b"PQU_"):
            raise BuildError(f"{ym}: modality {ms!r} disagrees with id_ons {i!r}")
        if is_group:
            excluded += 1
            continue
        if ms == TIPO3_MODALITY:
            tipo3 += 1
            continue
        if v is None or v == b"":
            missing += 1
            continue
        forms[re.sub(rb"\d+", b"9", v).decode()] += 1
        out.append(to_kw(v))
    if sys.byteorder != "little":
        out.byteswap()
    n = len(out)
    if n < min_values:
        raise BuildError(f"{ym}: only {n} values kept")
    counts = collections.Counter(out)
    top = counts.most_common(1)[0]
    if len(counts) < min_distinct or top[1] > 0.8 * n:
        raise BuildError(f"{ym}: degenerate sample (distinct={len(counts)}, top={top})")
    stats = {
        "month": ym,
        "source_rows": rows,
        "hours": len(hours),
        "excluded_group_rows": excluded,
        "excluded_tipo3_rows": tipo3,
        "missing_rows": missing,
        "value_count": n,
        "zero_count": counts.get(0, 0),
        "negative_count": sum(c for k, c in counts.items() if k < 0),
        "above_u16_count": sum(c for k, c in counts.items() if k > 65535),
        "distinct_count": len(counts),
        "min": min(out),
        "max": max(out),
        "value_forms": dict(forms),
    }
    return out, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    if os.path.isdir(sample_dir):
        for name in os.listdir(sample_dir):
            if name.endswith(".bin"):
                os.remove(os.path.join(sample_dir, name))
    os.makedirs(sample_dir, exist_ok=True)

    rows = []
    months = []
    excluded_months = []
    for src in read_sources(args.sources):
        ym = src["month"]
        path = os.path.join(dl, os.path.basename(src["key"]))
        if not os.path.isfile(path):
            raise BuildError(f"missing download {path}; run download.sh")
        try:
            values, stats = build_month(path, ym)
        except OffLatticeError as exc:
            if ym not in OFF_LATTICE_MONTHS:
                raise
            print(f"{ym} excluded: {exc}", flush=True)
            excluded_months.append({"month": ym, "off_lattice_values": OFF_LATTICE_MONTHS[ym]})
            continue
        payload = values.tobytes()
        name = f"GERACAO_USINA-2_{ym}.bin"
        with open(os.path.join(sample_dir, name), "wb") as fh:
            fh.write(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "source_file": os.path.basename(src["key"]),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update({k: v for k, v in stats.items() if k != "value_forms"})
        rows.append(row)
        months.append(stats)
        print(
            f"{ym} rows={stats['source_rows']} kept={stats['value_count']} excluded_groups={stats['excluded_group_rows']} "
            f"excluded_tipo3={stats['excluded_tipo3_rows']} "
            f"missing={stats['missing_rows']} zeros={stats['zero_count']} neg={stats['negative_count']} "
            f">u16={stats['above_u16_count']} min={stats['min']} max={stats['max']} forms={stats['value_forms']}",
            flush=True,
        )
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": total_values,
        "zero_fraction": sum(r["zero_count"] for r in rows) / total_values,
        "above_u16_fraction": sum(r["above_u16_count"] for r in rows) / total_values,
        "negative_count": sum(r["negative_count"] for r in rows),
        "excluded_group_rows": sum(r["excluded_group_rows"] for r in rows),
        "excluded_tipo3_rows": sum(r["excluded_tipo3_rows"] for r in rows),
        "missing_rows": sum(r["missing_rows"] for r in rows),
        "min": min(r["min"] for r in rows),
        "max": max(r["max"] for r in rows),
        "months": months,
        "excluded_off_lattice_months": excluded_months,
    }
    with open(os.path.join(filt_dir, "build_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "months"}, sort_keys=True))


if __name__ == "__main__":
    main()
