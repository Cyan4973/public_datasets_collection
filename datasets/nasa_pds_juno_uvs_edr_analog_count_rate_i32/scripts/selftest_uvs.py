#!/usr/bin/env python3
"""Synthetic end-to-end self-test of uvs_edr.py and verify_uvs.py.

Builds three fake products (FITS header record + '>di' rows, PDS3-like
label, inventory row) in a temporary directory, runs check-label,
check-slice, build and the independent verifier, checks the samples
byte-exactly, and asserts that tampered inputs are rejected.
"""
import contextlib
import hashlib
import io
import os
import random
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
import uvs_edr  # noqa: E402

RECORD = 2880


def card(key, value, comment=""):
    if isinstance(value, str):
        v = f"'{value:<8}'"
        body = f"{key:<8}= {v:<20}"
    else:
        body = f"{key:<8}= {value:>20}"
    if comment:
        body += f" / {comment}"
    return f"{body:<80}"[:80]


def fits_header(rows, tform2="J", extra=()):
    cards = [
        card("XTENSION", "BINTABLE", "Extension 5: Analog Count Rates"), card("BITPIX", 8), card("NAXIS", 2),
        card("NAXIS1", 12), card("NAXIS2", rows), card("PCOUNT", 0), card("GCOUNT", 1), card("TFIELDS", 2),
        card("EXTNAME", "Analog Count Rates"), card("EXTVER", 1), card("TTYPE1", "SCLK_TIME"),
        card("TTYPE2", "COUNT_RATE"), card("TFORM1", "D"), card("TFORM2", tform2), *extra, f"{'END':<80}",
    ]
    text = "".join(cards)
    return (text + " " * (RECORD - len(text))).encode("ascii")


def label(product, header_record, rows):
    fit = product + ".FIT"
    return (
        "PDS_VERSION_ID = PDS3\r\n"
        f'FILE_NAME = "{fit}"\r\nRECORD_BYTES = 2880 /* FITS standard record length */\r\n'
        f'^ANALOG_COUNT_RATE_HEADER =\r\n  ("{fit}", {header_record})\r\n'
        f'^ANALOG_COUNT_RATE_TABLE =\r\n  ("{fit}", {header_record + 1})\r\n'
        f'PRODUCT_ID = "{fit}"\r\n'
        "OBJECT = ANALOG_COUNT_RATE_TABLE\r\n  ROWS = %d\r\n  COLUMNS = 2\r\n  ROW_BYTES = 12\r\n"
        '  OBJECT = COLUMN\r\n    NAME = "SCLK_TIME"\r\n  END_OBJECT = COLUMN\r\n'
        '  OBJECT = COLUMN\r\n    NAME = "COUNT_RATE"\r\n  END_OBJECT = COLUMN\r\n'
        "END_OBJECT = ANALOG_COUNT_RATE_TABLE\r\nEND\r\n" % rows
    ).encode("ascii")


def make_product(rng, perijove, rows, peak):
    sclk0 = 500000000 + perijove * 1000000
    product = f"UVS_ENG_{sclk0}_2020001_P{perijove:02d}OBS_V01"
    vals = []
    for i in range(rows):
        phase = (i % 300) / 300.0
        base = int(peak * max(0.0, 1.0 - abs(phase - 0.5) * 4))
        vals.append(min(655350, max(0, base + 10 * rng.randint(0, 50))) // 10 * 10)
    times = [sclk0 - 2.0 + 0.1 * i for i in range(rows)]
    times[rows // 2 + 1] += 3.0  # one irregular step
    for j in range(rows // 2 + 2, rows):
        times[j] += 3.0
    if perijove == 4:  # leading no-data rows (NaN SCLK, count 0) as in the real P70 product
        times[:5] = [float("nan")] * 5
        vals[:5] = [0] * 5
    table = b"".join(struct.pack(">di", t, v) for t, v in zip(times, vals))
    if perijove == 4:
        vals = vals[5:]
    return product, vals, table


def write_case(base, products):
    recipe = os.path.join(base, "recipe")
    root = os.path.join(base, "data")
    ds = uvs_edr.DATASET_ID
    os.makedirs(os.path.join(recipe), exist_ok=True)
    os.makedirs(os.path.join(root, "downloads", ds, "lbl"), exist_ok=True)
    os.makedirs(os.path.join(root, "downloads", ds, "slices"), exist_ok=True)
    head = ["orbit_dir", "product", "perijove", "analog_header_record", "analog_table_record", "rows",
            "slice_bytes", "label_bytes", "label_sha256", "fits_md5_full_file", "start_time", "stop_time",
            "probe_table_sha256"]
    lines = ["\t".join(head)]
    for k, (product, perijove, rows, table, hdr) in enumerate(products):
        hrec = 100 + k
        lab = label(product, hrec, rows)
        open(os.path.join(root, "downloads", ds, "lbl", product + ".LBL"), "wb").write(lab)
        open(os.path.join(root, "downloads", ds, "slices", product + ".analog.bin"), "wb").write(hdr + table)
        probe = hashlib.sha256(table).hexdigest() if k == 0 else "-"
        lines.append("\t".join([f"ORBIT-{perijove:02d}", product, f"{perijove:02d}", str(hrec), str(hrec + 1),
                                str(rows), str(RECORD + 12 * rows), str(len(lab)), hashlib.sha256(lab).hexdigest(),
                                "0" * 32, "2020-001T00:00:00", "2020-001T01:00:00", probe]))
    open(os.path.join(recipe, "files.tsv"), "w").write("\n".join(lines) + "\n")
    return recipe, root


def run_main(args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = uvs_edr.main(args)
    return rc, buf.getvalue()


def manifest(recipe, count, size):
    open(os.path.join(recipe, "manifest.toml"), "w").write(
        f'dataset_id = "{uvs_edr.DATASET_ID}"\n[[series]]\nid = "{uvs_edr.SERIES_ID}"\n'
        f"sample_count = {count}\ntotal_size_bytes = {size}\n")


def verify(recipe, root):
    return subprocess.run([sys.executable, "-I", os.path.join(HERE, "verify_uvs.py"), "--recipe", recipe,
                           "--data-root", root, "--max-withheld-fraction", "0.5"],
                          capture_output=True, text=True)


def main():
    rng = random.Random(7)
    p1, v1, t1 = make_product(rng, 3, 3000, 400000)
    p2, v2, t2 = make_product(rng, 4, 2500, 650000)
    p3, v3, t3 = make_product(rng, 5, 2000, 30000)  # never leaves uint16 -> withheld
    assert max(v3) <= 65535 and max(v1) > 65535 and max(v2) > 65535
    with tempfile.TemporaryDirectory() as base:
        prods = [(p1, 3, 3000, t1, fits_header(3000)), (p2, 4, 2500, t2, fits_header(2500)),
                 (p3, 5, 2000, t3, fits_header(2000))]
        recipe, root = write_case(base, prods)
        inv = os.path.join(recipe, "files.tsv")
        dl = os.path.join(root, "downloads", uvs_edr.DATASET_ID)
        for p in (p1, p2, p3):
            rc, out = run_main(["check-label", "--inventory", inv, "--label", os.path.join(dl, "lbl", p + ".LBL"), "--product", p])
            assert rc == 0, out
            rc, out = run_main(["check-slice", "--inventory", inv, "--slice", os.path.join(dl, "slices", p + ".analog.bin"), "--product", p])
            assert rc == 0, out
        rc, out = run_main(["check-downloads", "--inventory", inv, "--downloads", dl])
        assert rc == 0, out
        rc, out = run_main(["build", "--inventory", inv, "--data-root", root, "--max-withheld-fraction", "0.5"])
        assert rc == 0, out
        assert "WITHHELD " + p3 in out, out
        sdir = os.path.join(root, "samples", uvs_edr.DATASET_ID, uvs_edr.SERIES_ID)
        assert sorted(os.listdir(sdir)) == sorted([p1 + ".i32", p2 + ".i32"])
        assert open(os.path.join(sdir, p1 + ".i32"), "rb").read() == struct.pack(f"<{len(v1)}i", *v1)
        assert open(os.path.join(sdir, p2 + ".i32"), "rb").read() == struct.pack(f"<{len(v2)}i", *v2)
        size = 4 * (len(v1) + len(v2))
        manifest(recipe, 2, size)
        r = verify(recipe, root)
        assert r.returncode == 0, r.stdout + r.stderr
        manifest(recipe, 2, size + 4)
        assert verify(recipe, root).returncode != 0, "verify accepted wrong manifest total"
        manifest(recipe, 2, size)
        # tampered sample must fail verify
        path = os.path.join(sdir, p2 + ".i32")
        good = open(path, "rb").read()
        open(path, "wb").write(good[:-4] + struct.pack("<i", 12340))
        assert verify(recipe, root).returncode != 0, "verify accepted tampered sample"
        open(path, "wb").write(good)
        # stray sample must fail verify
        open(os.path.join(sdir, "stray.i32"), "wb").write(b"\0" * 4000)
        assert verify(recipe, root).returncode != 0, "verify accepted stray file"
        os.remove(os.path.join(sdir, "stray.i32"))
        assert verify(recipe, root).returncode == 0

    negatives = {
        "tform": lambda: [(p1, 3, 3000, t1, fits_header(3000, tform2="E"))],
        "tzero": lambda: [(p1, 3, 3000, t1, fits_header(3000, extra=[card("TZERO2", 2147483648)]))],
        "naxis2": lambda: [(p1, 3, 3000, t1, fits_header(2999))],
        "probe_sha": lambda: [(p1, 3, 3000, t1[:-4] + struct.pack(">i", 10), fits_header(3000))],
        "misaligned": lambda: [(p2, 4, 2500, t1[:12 * 2500], fits_header(2500))],
        "shifted": lambda: [(p1, 3, 3000, t1[6:] + b"\0" * 6, fits_header(3000))],
    }
    for name, factory in negatives.items():
        with tempfile.TemporaryDirectory() as base:
            recipe, root = write_case(base, factory())
            inv = os.path.join(recipe, "files.tsv")
            dl = os.path.join(root, "downloads", uvs_edr.DATASET_ID)
            prod = factory()[0][0]
            if name == "probe_sha":
                # pin the sha of the untampered table, then present the tampered one
                lines = open(inv).read().splitlines()
                parts = lines[1].split("\t")
                parts[12] = hashlib.sha256(t1).hexdigest()
                lines[1] = "\t".join(parts)
                open(inv, "w").write("\n".join(lines) + "\n")
            rc, out = run_main(["check-slice", "--inventory", inv, "--slice", os.path.join(dl, "slices", prod + ".analog.bin"), "--product", prod])
            assert rc != 0, f"negative case {name} was accepted: {out}"
    # label tamper
    with tempfile.TemporaryDirectory() as base:
        recipe, root = write_case(base, [(p1, 3, 3000, t1, fits_header(3000))])
        inv = os.path.join(recipe, "files.tsv")
        lp = os.path.join(root, "downloads", uvs_edr.DATASET_ID, "lbl", p1 + ".LBL")
        data = open(lp, "rb").read()
        open(lp, "wb").write(data.replace(b"ROWS = 3000", b"ROWS = 3001"))
        rc, out = run_main(["check-label", "--inventory", inv, "--label", lp, "--product", p1])
        assert rc != 0, "tampered label accepted"
    print("selftest ok")


if __name__ == "__main__":
    main()
