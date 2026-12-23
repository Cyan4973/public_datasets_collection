#!/usr/bin/env python3
"""Synthetic self-test of the label parsers (build and verify paths) and the
product slicing/validation logic. Writes only into the current directory
(build.sh runs it inside a fresh mktemp -d)."""
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import lrs_label as L  # noqa: E402
import lrs_ss as S  # noqa: E402
import verify_lrs as V  # noqa: E402

PID = "LRS_SWH_RV20_20080121004958"


def make_label(ns=12000, lines=3, pmax=-75.0, pmin=-201.5, rec=None, ptr=42, mode="SDR-W"):
    rec = ns if rec is None else rec
    fr = 41 + lines
    t = f'''PDS_VERSION_ID = "PDS3"
RECORD_TYPE = FIXED_LENGTH
FILE_NAME = "{PID}.img"
^CONTAINER = ("{PID}.img", 1)
^IMAGE = ("{PID}.img", {ptr})
DATA_SET_ID = "SLN-L-LRS-5-SNDR-SS-HIGH-V2.0"
PRODUCT_ID = "{PID}"
START_TIME = 2008-01-21T00:49:58
STOP_TIME = 2008-01-21T00:59:58

RECORD_BYTES = {rec}
FILE_RECORDS = {fr}

SPECTRUM_SAMPLES = 1024
INSTRUMENT_MODE_ID = "{mode}"
START_SUB_SPACECRAFT_LATITUDE = -64.565
STOP_SUB_SPACECRAFT_LATITUDE = -85.069
START_SUB_SPACECRAFT_LONGITUDE = 97.357
STOP_SUB_SPACECRAFT_LONGITUDE = 268.088

OBJECT = CONTAINER
  NAME = HEADER
  INTERCHANGE_FORMAT = BINARY
  START_BYTE = 1
  BYTES = 41
  COLUMNS = 6
  REPETITIONS = {ns}
  DESCRIPTION = "
    The HEADER container represents the format of {ns}
    repeating groups of attributes in this data product."
  OBJECT = COLUMN
    NAME = OBSERVATION_TIME
    DATA_TYPE = CHARACTER
    START_BYTE = 1
    BYTES = 23
  END_OBJECT = COLUMN
  OBJECT = COLUMN
    NAME = DELAY
    DATA_TYPE = IEEE_REAL
    START_BYTE = 24
    BYTES = 4
    UNIT = "micro-sec"
  END_OBJECT = COLUMN
END_OBJECT = CONTAINER
OBJECT = IMAGE
  BAND_STORAGE_TYPE = "BAND_SEQUENTIAL"
  BANDS = 1
  LINE_SAMPLES = {ns}
  LINES = {lines}
  SAMPLE_BITS = 8
  SAMPLE_TYPE = LSB_UNSIGNED_INTEGER
  UNIT = "N/A"
  NOTE = "
    Echo power <dBW/m^2> = (255-DN)*(Pmax-Pmin)/255+Pmin
    where Pmax = {pmax:.3f}, Pmin = {pmin:.3f}
  "
END_OBJECT = IMAGE
END
'''
    return t.replace("\n", "\r\n").encode("latin-1")


def make_img(ns=12000, lines=3, blank_every=0, bad_time_at=None):
    hdr = bytearray()
    for i in range(ns):
        if blank_every and i % blank_every == 5:
            hdr += b" " * 41
            continue
        ms = 197 + i * 50
        sec = 58 + ms // 1000
        mm = 49 + sec // 60
        ts = f"2008-01-21T00:{mm:02d}:{sec % 60:02d}.{ms % 1000:03d}".encode()
        if bad_time_at == i:
            ts = b"2008-01-22T00:00:00.000"
        hdr += ts + struct.pack("<fH4f", 1.5, 0, -64.0, 97.0, 120.0, 0.0)[:18]
    assert len(hdr) == 41 * ns
    img = bytes((r * 37 + c * 11 + (c // 7)) % 256 for r in range(lines) for c in range(ns))
    return bytes(hdr) + img, img


def row_for(lbl, imgfile, lines=3, pmax=-75.0, pmin=-201.5):
    return {"day": "20080121", "product_id": PID, "lbl_size": len(lbl),
            "lbl_sha256": hashlib.sha256(lbl).hexdigest(), "img_size": len(imgfile),
            "img_etag": "abc-123", "img_last_modified": "", "lines": lines, "line_samples": 12000,
            "pmax": pmax, "pmin": pmin, "start_time": "", "stop_time": "", "start_lat": "", "stop_lat": ""}


def expect(cond, msg):
    if not cond:
        raise SystemExit(f"SELFTEST FAIL: {msg}")


def main():
    # 1. positive case, both parsers agree, slice exact
    lbl = make_label()
    filebytes, img = make_img(blank_every=1000)
    info = L.label_info(lbl.decode("latin-1"))
    expect(L.selection_failures(info) == [], f"good label rejected: {L.selection_failures(info)}")
    v = V.read_label(lbl.decode("latin-1"))
    expect((v["lines"], v["ns"], v["record_bytes"], v["img_rec"], v["reps"], v["hdr_bytes"], v["pmax"], v["pmin"])
           == (info["lines"], info["line_samples"], info["record_bytes"], info["image_record"],
               info["header_repetitions"], info["header_bytes"], info["pmax"], info["pmin"]),
           "verify parser disagrees with build parser")
    expect(S.image_slice(filebytes, info) == img, "image slice mismatch")
    valid, blank, err = S.header_table_stats(filebytes, info)
    expect(err is None and blank == 12 and valid == 12000 - 12, f"header stats {valid} {blank} {err}")
    open("p.lbl", "wb").write(lbl)
    open("p.img", "wb").write(filebytes)
    open("p.hdr", "w").write("HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 200\r\n"
                             "content-length: 1\r\netag: \"abc-123\"\r\n\r\n")
    row = row_for(lbl, filebytes)
    info2, err = S.check_lbl(row, "p.lbl")
    expect(err is None, f"check_lbl: {err}")
    expect(S.check_img(row, info2, "p.img", "p.hdr") is None, "check_img positive")
    # 2. negatives
    for kw, why in [({"ns": 8080}, "line_samples"), ({"pmin": -210.0}, "pmin"), ({"pmax": -90.0}, "pmax"),
                    ({"ptr": 43}, "image_record"), ({"mode": "SDR-A"}, "mode")]:
        bad = L.selection_failures(L.label_info(make_label(**kw).decode("latin-1")))
        expect(any(b.startswith(why) for b in bad), f"negative {kw} not rejected: {bad}")
    expect(S.check_img(row, info2, "p.img", None) is None, "check_img without headers")
    open("t.img", "wb").write(filebytes[:-1])
    expect(S.check_img(row, info2, "t.img", None) is not None, "truncated img accepted")
    open("e.hdr", "w").write("HTTP/2 200\r\netag: \"zzz\"\r\n\r\n")
    expect(S.check_img(row, info2, "p.img", "e.hdr") is not None, "wrong ETag accepted")
    fb2, _ = make_img(bad_time_at=777)
    open("b.img", "wb").write(fb2)
    expect(S.check_img(row, info2, "b.img", None) is not None, "out-of-window header time accepted")
    const = filebytes[:41 * 12000] + b"\xff" * (3 * 12000)
    open("c.img", "wb").write(const)
    expect(S.check_img(row, info2, "c.img", None) is not None, "constant image accepted")
    open("x.lbl", "wb").write(lbl + b" ")
    expect(S.check_lbl(row, "x.lbl")[1] is not None, "label size change accepted")
    for f in os.listdir("."):
        os.remove(f)
    print("selftest ok: label parsers agree, slicing exact, 5 regime negatives + 6 payload negatives rejected")


if __name__ == "__main__":
    main()
