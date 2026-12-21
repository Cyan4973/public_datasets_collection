"""Build: one raw uint8 J1939 code trace per field session and series."""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tumosan_convert as C  # noqa: E402
import tumosan_pins as P  # noqa: E402
import tumosan_zip as Z  # noqa: E402

DATA_ROOT = os.environ["DATA_ROOT"]
DOWNLOAD_DIR = os.environ["DOWNLOAD_DIR"]
SAMPLES_DIR = os.environ["SAMPLES_DIR"]
INDEX_DIR = os.environ["INDEX_DIR"]
FILTER_DIR = os.environ["FILTER_DIR"]


def stats(codes):
    c = collections.Counter(codes)
    modal_code, modal_n = c.most_common(1)[0]
    runs = 1 + sum(1 for i in range(1, len(codes)) if codes[i] != codes[i - 1])
    return dict(min=min(codes), max=max(codes), distinct=len(c),
                modal_code=modal_code, modal_fraction=round(modal_n / len(codes), 6),
                mean_run_length=round(len(codes) / runs, 4))


def degenerate(series_id, st):
    if st["distinct"] < P.MIN_DISTINCT[series_id]:
        return "only %d distinct codes" % st["distinct"]
    if st["modal_fraction"] > P.MAX_MODAL_FRACTION:
        return "modal code covers %.3f of the trace" % st["modal_fraction"]
    return None


def main():
    zpath = os.path.join(DOWNLOAD_DIR, P.ZIP_NAME)
    with open(zpath, "rb") as f:
        buf = f.read()
    if len(buf) != P.ZIP_SIZE:
        sys.exit("zip size %d != %d" % (len(buf), P.ZIP_SIZE))
    entries, _cd_off, _cd_size = Z.read_central_directory(buf)
    Z.check_pins(entries, P.all_members())

    dbc_name = P.PREFIX + "tumosan_1_8_8_3.dbc"
    dbc = Z.read_member(buf, entries[dbc_name], dbc_name).decode("latin-1")
    dbc_lines = [ln.strip() for ln in dbc.splitlines()]
    for sig, line in P.DBC_LINES.items():
        if dbc_lines.count(line) != 1:
            sys.exit("DBC definition of %s changed (expected %r)" % (sig, line))

    for sid in P.SERIES:
        d = os.path.join(SAMPLES_DIR, sid)
        os.makedirs(d, exist_ok=True)
        for fn in os.listdir(d):
            os.remove(os.path.join(d, fn))

    rows_out, per_field, seen = [], {}, {}
    for fid in sorted(P.FIELDS):
        crc, cs, us, off, nrows, impl = P.FIELDS[fid]
        name = P.field_member(fid)
        text = Z.read_member(buf, entries[name], name).decode("utf-8")
        try:
            cols = C.parse_table(text, P.HEADER, nrows, P.KEYPAD[impl])
        except C.ConvertError as e:
            sys.exit("FIELD_%d: %s" % (fid, e))
        per_field[fid] = {"rows": nrows, "implement": impl}
        for sid, col in P.SERIES.items():
            codes = bytes(cols[col])
            st = stats(codes)
            bad = degenerate(sid, st)
            if bad:
                sys.exit("FIELD_%d %s degenerate: %s" % (fid, sid, bad))
            if codes in seen:
                sys.exit("FIELD_%d %s duplicates %s" % (fid, sid, seen[codes]))
            seen[codes] = "FIELD_%d %s" % (fid, sid)
            rel = os.path.join("samples", P.DATASET_ID, sid, P.sample_name(fid))
            with open(os.path.join(DATA_ROOT, rel), "wb") as f:
                f.write(codes)
            per_field[fid][sid] = st
            rows_out.append(dict(
                dataset_id=P.DATASET_ID, series_id=sid, sample_path=rel,
                numeric_kind="uint", bit_width=8, endianness="little",
                element_size_bytes=1, sample_size_bytes=len(codes),
                value_count=len(codes), source_member=name.rsplit("/", 1)[-1],
                source_column=col, field_id=fid, implement=impl,
                sample_period_ms=100, **st))
            print("FIELD_%d %s values=%d min=%d max=%d distinct=%d modal=%.3f run=%.2f" % (
                fid, sid, len(codes), st["min"], st["max"], st["distinct"],
                st["modal_fraction"], st["mean_run_length"]))

    total_rows = sum(v["rows"] for v in per_field.values())
    if total_rows != P.TOTAL_ROWS:
        sys.exit("total rows %d != %d" % (total_rows, P.TOTAL_ROWS))
    with open(os.path.join(INDEX_DIR, "samples.jsonl"), "w") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(FILTER_DIR, "ingest_stats.json"), "w") as f:
        json.dump({"fields": per_field, "total_rows": total_rows,
                   "samples": len(rows_out),
                   "total_bytes": sum(r["sample_size_bytes"] for r in rows_out)},
                  f, indent=1, sort_keys=True)
    print("samples=%d total_bytes=%d" % (len(rows_out), sum(r["sample_size_bytes"] for r in rows_out)))


if __name__ == "__main__":
    main()
