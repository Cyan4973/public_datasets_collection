#!/usr/bin/env python3
"""BCB SICOR rural-credit operations -> VL_PARC_CREDITO int64 centavos.

Subcommands:
  selftest                  synthetic multi-member gzip + token parser checks
  check-meta                CKAN package_show license + BCB page listing checks
  validate                  full semantic validation of one downloaded year
  build                     emit one int64 LE sample per DT_EMISSAO month

Pure standard library. Values are parsed exactly from text (no float).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import sys
import zlib
from array import array
from collections import Counter

DATASET_ID = "bcb_sicor_rural_credit_operation_parcel_value_centavos_i64"
SERIES_ID = "vl_parc_credito_centavos_i64"
YEARS = list(range(2013, 2027))
FIRST_MONTH = 201301
LAST_MONTH = 202611          # 2026-12 is the open month at pinning time
OPEN_MONTH = 202612
WINDOW = [y * 100 + m for y in YEARS for m in range(1, 13) if FIRST_MONTH <= y * 100 + m <= LAST_MONTH]
HEADER = (
    b"#REF_BACEN;NU_ORDEM;CNPJ_IF;DT_EMISSAO;DT_VENCIMENTO;CD_INST_CREDITO;CD_CATEG_EMITENTE;"
    b"CD_FONTE_RECURSO;CNPJ_AGENTE_INVEST;CD_ESTADO;CD_REF_BACEN_INVESTIMENTO;CD_TIPO_SEGURO;"
    b"CD_EMPREENDIMENTO;CD_PROGRAMA;CD_TIPO_ENCARG_FINANC;CD_TIPO_IRRIGACAO;CD_TIPO_AGRICULTURA;"
    b"CD_FASE_CICLO_PRODUCAO;CD_TIPO_CULTIVO;CD_TIPO_INTGR_CONSOR;CD_TIPO_GRAO_SEMENTE;"
    b"VL_ALIQ_PROAGRO;VL_JUROS;VL_PRESTACAO_INVESTIMENTO;VL_PREV_PROD;VL_QUANTIDADE;"
    b"VL_RECEITA_BRUTA_ESPERADA;VL_PARC_CREDITO;VL_REC_PROPRIO;VL_PERC_RISCO_STN;"
    b"VL_PERC_RISCO_FUNDO_CONST;VL_REC_PROPRIO_SRV;VL_AREA_FINANC;CD_SUBPROGRAMA;"
    b"VL_PRODUTIV_OBTIDA;DT_FIM_COLHEITA;DT_FIM_PLANTIO;DT_INIC_COLHEITA;DT_INIC_PLANTIO;"
    b"VL_JUROS_ENC_FINAN_POSFIX;VL_PERC_CUSTO_EFET_TOTAL;CD_CONTRATO_STN;CD_CNPJ_CADASTRANTE;"
    b"VL_AREA_INFORMADA;CD_CICLO_CULTIVAR;CD_TIPO_SOLO;PC_BONUS_CAR"
)
NCOLS = 47
SEPS = NCOLS - 1
IDX_DT = 3
IDX_VL = 27
assert HEADER.split(b";")[IDX_DT] == b"DT_EMISSAO" and HEADER.split(b";")[IDX_VL] == b"VL_PARC_CREDITO"
assert HEADER.count(b";") == SEPS
AMT_RE = re.compile(rb"^-?\d{1,17}(\.\d{1,2})?$")
DATE_RE = re.compile(rb"^(\d\d)/(\d\d)/(\d{4})$")
MAX_EMPTY_FRAC = 0.01        # empty VL_PARC_CREDITO rows dropped; fatal above 1% of a file
MAX_OUT_OF_WINDOW_FRAC = 0.01  # DT_EMISSAO outside 2013-01..2026-12; fatal above 1% of a file
CHUNK = 1 << 24


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


# --------------------------------------------------------------------------
# resources / parsing

def load_resources(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        lines = [l.rstrip("\n") for l in fh if l.strip()]
    cols = lines[0].split("\t")
    want = ["year", "url", "size", "last_modified", "etag", "sha256_uncompressed", "gzip_crc32", "gzip_isize_mod32"]
    if cols != want:
        die(f"resources.tsv columns {cols} != {want}")
    rows = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    if [int(r["year"]) for r in rows] != YEARS:
        die("resources.tsv must list every year 2013..2026 in order")
    return rows


def cents(tok: bytes) -> int:
    """Exact signed centavos from a 2-decimal BRL token; raises on anything else."""
    if not AMT_RE.match(tok):
        raise ValueError(f"malformed VL_PARC_CREDITO token {tok!r}")
    neg = tok[:1] == b"-"
    body = tok[1:] if neg else tok
    if b"." in body:
        reais, frac = body.split(b".")
    else:
        reais, frac = body, b""
    v = int(reais) * 100 + int(frac.ljust(2, b"0"))
    return -v if neg else v


def month_of(tok: bytes) -> int:
    m = DATE_RE.match(tok)
    if not m:
        raise ValueError(f"malformed DT_EMISSAO {tok!r}")
    dd, mm, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        raise ValueError(f"invalid DT_EMISSAO {tok!r}")
    return yyyy * 100 + mm


def iter_lines(path: str, hasher, crc_box: list):
    """Stream decompressed lines (without b'\\n') of a (multi-member) gzip file,
    feeding every decompressed byte to hasher and a running CRC-32/length."""
    rest = b""
    with gzip.open(path, "rb") as fh:
        while True:
            buf = fh.read(CHUNK)
            if not buf:
                break
            hasher.update(buf)
            crc_box[0] = zlib.crc32(buf, crc_box[0])
            crc_box[1] += len(buf)
            buf = rest + buf
            lines = buf.split(b"\n")
            rest = lines.pop()
            yield from lines
    if rest:
        raise ValueError("decompressed payload does not end with a newline")


def scan_year(path: str, res: dict, on_value=None, min_rows: int = 100000) -> dict:
    """Full pass over one yearly file with every semantic check. Calls
    on_value(month, centavos) for each kept row, in file order."""
    year = int(res["year"])
    h = hashlib.sha256()
    crc = [0, 0]
    st = Counter()
    months = Counter()
    first = True
    for lineno, line in enumerate(iter_lines(path, h, crc), 1):
        if first:
            first = False
            if line != HEADER:
                die(f"{year}: header changed: {line[:200]!r}")
            continue
        if line.count(b";") != SEPS:
            die(f"{year}: line {lineno} has {line.count(b';') + 1} fields, expected {NCOLS}")
        f = line.split(b";", IDX_VL + 1)
        try:
            mon = month_of(f[IDX_DT])
        except ValueError as e:
            die(f"{year}: line {lineno}: {e}")
        tok = f[IDX_VL]
        st["rows"] += 1
        if tok == b"":
            st["empty"] += 1
            continue
        try:
            v = cents(tok)
        except ValueError as e:
            die(f"{year}: line {lineno}: {e}")
        if mon // 100 != year:
            st["dt_other_year"] += 1
        if mon == OPEN_MONTH:
            st["excluded_open_month"] += 1
            continue
        if not (FIRST_MONTH <= mon <= LAST_MONTH):
            st["excluded_out_of_window"] += 1
            continue
        st["kept"] += 1
        if v == 0:
            st["zero"] += 1
        elif v < 0:
            st["negative"] += 1
        months[mon] += 1
        if on_value is not None:
            on_value(mon, v)
    if first:
        die(f"{year}: empty payload")
    if h.hexdigest() != res["sha256_uncompressed"]:
        die(f"{year}: decompressed sha256 {h.hexdigest()} != pinned/published {res['sha256_uncompressed']}")
    if crc[0] != int(res["gzip_crc32"]) or crc[1] % (1 << 32) != int(res["gzip_isize_mod32"]):
        die(f"{year}: decompressed crc32/isize {crc[0]}/{crc[1] % (1 << 32)} != pinned "
            f"{res['gzip_crc32']}/{res['gzip_isize_mod32']}")
    rows = st["rows"]
    if rows < min_rows:
        die(f"{year}: only {rows} rows")
    if st["empty"] > MAX_EMPTY_FRAC * rows:
        die(f"{year}: {st['empty']} empty VL_PARC_CREDITO of {rows} rows exceeds {MAX_EMPTY_FRAC:.0%}")
    if st["excluded_out_of_window"] > MAX_OUT_OF_WINDOW_FRAC * rows:
        die(f"{year}: {st['excluded_out_of_window']} rows dated outside 2013-01..2026-12")
    out = dict(st)
    out["decompressed_bytes"] = crc[1]
    out["decompressed_sha256"] = h.hexdigest()
    out["months"] = {str(k): months[k] for k in sorted(months)}
    return out


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# --------------------------------------------------------------------------
# commands

def cmd_check_meta(a) -> int:
    with open(a.package, encoding="utf-8") as fh:
        pkg = json.load(fh)
    r = pkg.get("result") or {}
    if not pkg.get("success") or r.get("name") != "matrizdadoscreditorural":
        die("CKAN package_show did not return matrizdadoscreditorural")
    if r.get("license_id") != "odc-odbl":
        die(f"license_id is {r.get('license_id')!r}, expected 'odc-odbl'")
    if "SICOR" not in (r.get("notes") or ""):
        die("package notes no longer name SICOR as the source database")
    with open(a.page, encoding="utf-8") as fh:
        page = fh.read()
    for y in YEARS:
        if f"/htms/sicor/DadosBrutos/SICOR_OPERACAO_BASICA_ESTADO_{y}.gz" not in page:
            die(f"BCB page no longer lists SICOR_OPERACAO_BASICA_ESTADO_{y}.gz")
    print(f"meta ok: license_id={r['license_id']} license_title={r.get('license_title')!r}; "
          f"BCB page lists all {len(YEARS)} yearly files")
    return 0


def cmd_validate(a) -> int:
    res = {r["year"]: r for r in load_resources(a.resources)}[str(a.year)]
    size = os.path.getsize(a.gz)
    if size != int(res["size"]):
        die(f"{a.year}: size {size} != pinned {res['size']}")
    st = scan_year(a.gz, res)
    prov = {"dataset_id": DATASET_ID, "year": int(a.year), "url": res["url"], "size": size,
            "gz_sha256": sha256_file(a.gz), "served_last_modified": a.last_modified,
            "served_etag": a.etag, "pinned_last_modified": res["last_modified"], "stats": st}
    os.makedirs(os.path.dirname(a.provenance), exist_ok=True)
    with open(a.provenance + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(prov, fh, indent=1, sort_keys=True)
    os.replace(a.provenance + ".tmp", a.provenance)
    print(f"{a.year}: rows={st['rows']} kept={st.get('kept', 0)} empty={st.get('empty', 0)} "
          f"zero={st.get('zero', 0)} neg={st.get('negative', 0)} dt_other_year={st.get('dt_other_year', 0)} "
          f"open_month={st.get('excluded_open_month', 0)} out_of_window={st.get('excluded_out_of_window', 0)} "
          f"gz_sha256={prov['gz_sha256']}", flush=True)
    return 0


def sample_stats(vals: array) -> dict:
    c = Counter(vals)
    top_v, top_n = c.most_common(1)[0]
    return {"min": min(vals), "max": max(vals), "zeros": c.get(0, 0),
            "negatives": sum(1 for v in vals if v < 0), "distinct": len(c),
            "top_value": top_v, "top_value_fraction": round(top_n / len(vals), 6),
            "abs_ge_2_31": sum(1 for v in vals if abs(v) >= 1 << 31),
            "abs_ge_2_32": sum(1 for v in vals if abs(v) >= 1 << 32)}


def cmd_build(a) -> int:
    if sys.byteorder != "little":
        die("this build writes native array('q') bytes and requires a little-endian host")
    resources = load_resources(a.resources)
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    contrib: dict[int, dict[int, int]] = {m: {} for m in WINDOW}
    file_stats = {}
    for res in resources:
        year = int(res["year"])
        gz = os.path.join(a.downloads, f"SICOR_OPERACAO_BASICA_ESTADO_{year}.gz")
        prov_path = os.path.join(a.downloads, "provenance", f"{year}.json")
        if not os.path.exists(gz) or not os.path.exists(prov_path):
            die(f"{year}: missing download or provenance (run download.sh)")
        with open(prov_path, encoding="utf-8") as fh:
            prov = json.load(fh)
        if os.path.getsize(gz) != int(res["size"]) or sha256_file(gz) != prov["gz_sha256"]:
            die(f"{year}: local gz differs from its validated provenance record")
        buckets: dict[int, array] = {}

        def put(mon: int, v: int, _b=buckets) -> None:
            arr = _b.get(mon)
            if arr is None:
                arr = _b[mon] = array("q")
            arr.append(v)

        st = scan_year(gz, res, put)
        file_stats[year] = st
        for mon in sorted(buckets):
            with open(os.path.join(out_dir, f"{mon // 100:04d}-{mon % 100:02d}.bin"), "ab") as fh:
                buckets[mon].tofile(fh)
            contrib[mon][year] = len(buckets[mon])
        print(f"{year}: rows={st['rows']} kept={st.get('kept', 0)} empty={st.get('empty', 0)} "
              f"zero={st.get('zero', 0)} neg={st.get('negative', 0)} dt_other_year={st.get('dt_other_year', 0)} "
              f"open_month={st.get('excluded_open_month', 0)} out_of_window={st.get('excluded_out_of_window', 0)}",
              flush=True)
    rows = []
    for mon in WINDOW:
        path = os.path.join(out_dir, f"{mon // 100:04d}-{mon % 100:02d}.bin")
        if not os.path.exists(path):
            die(f"month {mon} has no rows")
        with open(path, "rb") as fh:
            data = fh.read()
        vals = array("q")
        vals.frombytes(data)
        if len(vals) < 1000:
            die(f"month {mon} has only {len(vals)} values")
        ss = sample_stats(vals)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, a.data_root),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(vals),
            "emission_month": f"{mon // 100:04d}-{mon % 100:02d}",
            "source_year_counts": {str(y): n for y, n in sorted(contrib[mon].items())},
            "sha256": hashlib.sha256(data).hexdigest(), **ss,
        })
        print(f"{mon}: values={len(vals)} min={ss['min']} max={ss['max']} zero={ss['zeros']} "
              f"neg={ss['negatives']} distinct={ss['distinct']} top={ss['top_value']}@{ss['top_value_fraction']} "
              f"abs>=2^32={ss['abs_ge_2_32']} src={contrib[mon]}", flush=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats + ".tmp", "w", encoding="utf-8") as fh:
        json.dump({str(k): v for k, v in file_stats.items()}, fh, indent=1, sort_keys=True)
    os.replace(a.stats + ".tmp", a.stats)
    tot_v = sum(r["value_count"] for r in rows)
    tot_b = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} total_values={tot_v} total_bytes={tot_b} "
          f"empty_dropped={sum(s.get('empty', 0) for s in file_stats.values())} "
          f"open_month_excluded={sum(s.get('excluded_open_month', 0) for s in file_stats.values())} "
          f"out_of_window_excluded={sum(s.get('excluded_out_of_window', 0) for s in file_stats.values())} "
          f"dt_other_year={sum(s.get('dt_other_year', 0) for s in file_stats.values())}")
    return 0


def cmd_selftest(_a) -> int:
    good = {b"0.00": 0, b"-0.50": -50, b"12.3": 1230, b"7": 700, b"6000.00": 600000,
            b"200000000.00": 20000000000, b"0.01": 1, b"-0.01": -1, b"-12.05": -1205}
    for tok, want in good.items():
        if cents(tok) != want:
            die(f"selftest cents({tok!r}) = {cents(tok)} != {want}")
    for tok in [b"", b"1.234", b"1,00", b"abc", b"1e5", b"--1", b".5", b"1.", b" 1.00", b"+1.00"]:
        try:
            cents(tok)
        except ValueError:
            continue
        die(f"selftest accepted bad token {tok!r}")
    assert month_of(b"02/01/2013") == 201301 and month_of(b"31/12/2026") == 202612
    for tok in [b"2013-01-02", b"02/13/2013", b"", b"2/1/2013"]:
        try:
            month_of(tok)
        except ValueError:
            continue
        die(f"selftest accepted bad date {tok!r}")

    def row(dt: str, vl: str) -> bytes:
        f = [b"1"] * NCOLS
        f[IDX_DT] = dt.encode()
        f[IDX_VL] = vl.encode()
        return b";".join(f)

    body = [row("05/02/2025", "6000.00"), row("03/01/2025", "12.5"), row("28/12/2024", "100.00"),
            row("10/02/2025", ""), row("01/02/2025", "0.00")]
    payload = HEADER + b"\n" + b"\n".join(body) + b"\n"
    # two gzip members to exercise multi-member streaming
    half = len(payload) // 2
    gz = gzip.compress(payload[:half]) + gzip.compress(payload[half:])
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "t.gz")
        with open(p, "wb") as fh:
            fh.write(gz)
        res = {"year": "2025", "sha256_uncompressed": hashlib.sha256(payload).hexdigest(),
               "gzip_crc32": str(zlib.crc32(payload)), "gzip_isize_mod32": str(len(payload))}
        got = []
        global MAX_EMPTY_FRAC
        saved, MAX_EMPTY_FRAC = MAX_EMPTY_FRAC, 1.0
        try:
            st = scan_year(p, res, lambda m, v: got.append((m, v)), min_rows=0)
        finally:
            MAX_EMPTY_FRAC = saved
        want = [(202502, 600000), (202501, 1250), (202412, 10000), (202502, 0)]
        if got != want:
            die(f"selftest scan {got} != {want}")
        if (st.get("empty"), st.get("dt_other_year"), st.get("zero"), st.get("kept")) != (1, 1, 1, 4):
            die(f"selftest stats {st}")
        # a tampered payload must be rejected by the digest pin
        import subprocess
        r = subprocess.run([sys.executable, "-I", "-B", "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); import sicor; "
                            "sicor.MAX_EMPTY_FRAC = 1.0; sicor.scan_year(sys.argv[2], "
                            "{'year':'2025','sha256_uncompressed':'0'*64,'gzip_crc32':'0','gzip_isize_mod32':'0'}, min_rows=0)",
                            os.path.dirname(os.path.abspath(__file__)), p], capture_output=True)
        if r.returncode == 0:
            die("selftest: digest mismatch was not fatal")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-meta")
    p.add_argument("--package", required=True)
    p.add_argument("--page", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--resources", required=True)
    p.add_argument("--year", required=True, type=int)
    p.add_argument("--gz", required=True)
    p.add_argument("--provenance", required=True)
    p.add_argument("--last-modified", default="")
    p.add_argument("--etag", default="")
    p = sub.add_parser("build")
    for k in ["resources", "downloads", "samples-dir", "index", "stats", "data-root"]:
        p.add_argument(f"--{k}", required=True)
    a = ap.parse_args()
    return {"selftest": cmd_selftest, "check-meta": cmd_check_meta,
            "validate": cmd_validate, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
