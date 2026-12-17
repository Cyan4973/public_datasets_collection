#!/usr/bin/env python3
"""Self-test both parsers on a synthetic run-folder tar.gz: 110 cycles (one
member gzip-compressed, members out of order), AppleDouble decoys, .stats /
.filter / .locs siblings, a pax long-name header, and a RunInfo.xml.
Usage: selftest.py WORKDIR
"""
from __future__ import annotations

import gzip
import io
import random
import struct
import sys
import tarfile
import tomllib  # noqa: F401  (verify needs it; fail early if absent)
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bcl_build  # noqa: E402
import bcl_verify  # noqa: E402

RUN = bcl_build.RUN_ID
RUNINFO = (
    '<?xml version="1.0"?>\n<RunInfo Version="2"><Run Id="%s" Number="222">'
    "<Flowcell>000000000-K9H97</Flowcell><Instrument>M11111</Instrument><Date>220422</Date>"
    '<Reads><Read Number="1" NumCycles="110" IsIndexedRead="N" /></Reads>'
    '<FlowcellLayout LaneCount="1" SurfaceCount="2" SwathCount="1" TileCount="19" /></Run></RunInfo>\n' % RUN
).encode()


def add(tf: tarfile.TarFile, name: str, data: bytes) -> None:
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    tf.addfile(ti, io.BytesIO(data))


def main(work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    n = 5000
    payloads = {}
    for c in range(1, 111):
        payloads[c] = bytes(0 if rng.random() < 0.01 else (rng.randint(2, 41) << 2) | rng.randint(0, 3) for _ in range(n))
    tar_path = work / "synthetic.tar.gz"
    order = list(range(1, 111))
    rng.shuffle(order)
    with tarfile.open(tar_path, "w:gz", format=tarfile.PAX_FORMAT) as tf:
        add(tf, f"{RUN}/RunInfo.xml", RUNINFO)
        add(tf, f"{RUN}/Data/Intensities/L001/s_1_1101.locs", b"\x01" * 100)
        add(tf, f"{RUN}/Data/Intensities/BaseCalls/L001/s_1_1101.filter", b"\x00" * 100)
        for c in order:
            d = f"{RUN}/Data/Intensities/BaseCalls/L001/C{c}.1"
            raw = struct.pack("<I", n) + payloads[c]
            if c == 37:
                add(tf, f"{d}/s_1_1101.bcl.gz", gzip.compress(raw))
            else:
                add(tf, f"{d}/s_1_1101.bcl", raw)
            add(tf, f"{d}/._s_1_1101.bcl", b"\x00\x05\x16\x07" + b"\x00" * 60)
            add(tf, f"{d}/s_1_1101.stats", b"\x00" * 112)
        # pax long-name decoy (path > 100 chars) that must be ignored
        add(tf, f"{RUN}/Data/" + "x" * 120 + "/s_1_1101.bcl", struct.pack("<I", 1) + b"\x09")
    runinfo = work / "RunInfo.xml"
    runinfo.write_bytes(RUNINFO)
    data_root = work / "data"
    samples = data_root / "samples" / bcl_build.DATASET_ID
    index = data_root / "index" / bcl_build.DATASET_ID
    filt = data_root / "filtered" / bcl_build.DATASET_ID
    bcl_build.build(tar_path, runinfo, samples, index, filt, data_root)
    for c in range(1, 111):
        got = (samples / bcl_build.SERIES_ID / f"C{c:03d}_s_1_1101.bin").read_bytes()
        assert got == payloads[c], f"build mismatch at cycle {c}"
    manifest = work / "manifest.toml"
    manifest.write_text(
        f'[[series]]\nid = "{bcl_build.SERIES_ID}"\nsample_count = 110\ntotal_size_bytes = {110 * n}\n', encoding="utf-8"
    )
    bcl_verify.main(tar_path, runinfo, index / "samples.jsonl", manifest, data_root)

    # Negative tests: header mismatch and a missing cycle must fail.
    bad = work / "bad.tar.gz"
    with tarfile.open(bad, "w:gz") as tf:
        for c in range(1, 111):
            raw = struct.pack("<I", n + (1 if c == 5 else 0)) + payloads[c]
            add(tf, f"{RUN}/Data/Intensities/BaseCalls/L001/C{c}.1/s_1_1101.bcl", raw)
    try:
        bcl_build.build(bad, runinfo, samples, index, filt, data_root)
    except ValueError as e:
        assert "header cluster count" in str(e)
    else:
        raise AssertionError("header mismatch not detected")
    miss = work / "miss.tar.gz"
    with tarfile.open(miss, "w:gz") as tf:
        for c in range(1, 110):
            add(tf, f"{RUN}/Data/Intensities/BaseCalls/L001/C{c}.1/s_1_1101.bcl", struct.pack("<I", n) + payloads[c])
    try:
        bcl_build.build(miss, runinfo, samples, index, filt, data_root)
    except SystemExit as e:
        assert "missing=[110]" in str(e)
    else:
        raise AssertionError("missing cycle not detected")
    print("selftest=ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
