#!/usr/bin/env python3
"""Synthetic self-test for sru.py and verify_sru.py decoders (no network).

Builds a fake SRU EDR (PDS3 label + 512x512 BITPIX 16 FITS with the fixed
2,044-pixel zero readout border, a ~550 DN bias and a few hits, including a
32767 value) and checks byte-exact little-endian output from BOTH decoders, plus
negative cases (BZERO, BITPIX 32, NAXIS1 256, truncated/padded file, bad MD5,
label out of scope: TDI_ON YES, RATIONALE Stars, ^IMAGE offset, scaling).
"""
import hashlib
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sru  # noqa: E402
import verify_sru  # noqa: E402


def card(key, value, comment=""):
    s = f"{key:<8}= {value:>20}"
    if comment:
        s += f" / {comment}"
    return s.ljust(80)[:80]


def make_fits(pixels, extra_cards=(), bitpix=16, naxis1=512, pad_delta=0):
    cards = [card("SIMPLE", "T"), card("BITPIX", str(bitpix)), card("NAXIS", "2"),
             card("NAXIS1", str(naxis1)), card("NAXIS2", "512"), card("EXTEND", "T")]
    cards += [card(k, v) for k, v in extra_cards]
    cards.append("END".ljust(80))
    hdr = "".join(cards).encode("ascii")
    hdr += b" " * (-len(hdr) % 2880)
    data = struct.pack(">%dh" % len(pixels), *pixels)
    data += b"\0" * (-len(data) % 2880)
    blob = hdr + data
    if pad_delta > 0:
        blob += b"\0" * pad_delta
    elif pad_delta < 0:
        blob = blob[:pad_delta]
    return blob


def make_label(product, md5, **over):
    v = {
        "TARGET_NAME": '"DARK SKY"', "RATIONALE_DESC": '"Radiation"', "JNO:TDI_ON": '"NO"',
        "IMAGE_OFFSET": "2881", "SCALING_FACTOR": '"1.0"',
    }
    v.update(over)
    return f"""PDS_VERSION_ID          = PDS3
RECORD_TYPE         = FIXED_LENGTH
^HEADER               =    ("{product}.FIT", 1 <BYTES>)
^IMAGE                =    ("{product}.FIT", {v['IMAGE_OFFSET']} <BYTES>)
DATA_SET_ID                 = "JNO-J-SRU-EDR-2-L0-V1.0"
INSTRUMENT_NAME             = "STELLAR REFERENCE UNIT"
STANDARD_DATA_PRODUCT_ID    = "SRU_EDR"
RECORD_BYTES                = 532800
MD5_CHECKSUM                = "{md5}"
FILE_NAME                       = "{product}.FIT"
TARGET_NAME                     = {v['TARGET_NAME']}
PRODUCT_ID                      = "{product}"
START_TIME                      = 2022-05-22T18:00:25.917
RATIONALE_DESC                  = {v['RATIONALE_DESC']}
ORBIT_NUMBER                    = 42
EXPOSURE_DURATION               = 0.01 <s>
JNO:TDI_ON                      = {v['JNO:TDI_ON']}
OBJECT = IMAGE
    INTERCHANGE_FORMAT  = BINARY
    LINES               = 512
    LINE_SAMPLES        = 512
    SAMPLE_BITS         = 16
    SAMPLE_TYPE         = "MSB_INTEGER"
    OFFSET              = "0"
    SCALING_FACTOR      = {v['SCALING_FACTOR']}
END_OBJECT              = IMAGE
END
""".replace("\n", "\r\n").encode("ascii")


def expect_fail(fn, what):
    try:
        fn()
    except (SystemExit, ValueError, AssertionError):
        return
    raise AssertionError(f"negative case not rejected: {what}")


def main():
    rng = random.Random(7)
    px = []
    for y in range(512):
        for x in range(512):
            if x < 2 or y >= 510:
                px.append(0)
            else:
                v = 550 + rng.randint(-6, 6)
                if rng.random() < 0.01:
                    v += rng.randint(50, 20000)
                px.append(v)
    px[3 * 512 + 7] = 32767
    product = "SRU_1_2022142T180025_42_V01"
    with tempfile.TemporaryDirectory() as td:
        fit = make_fits(px)
        assert len(fit) == 529920, len(fit)
        fmd5 = hashlib.md5(fit).hexdigest()
        lbl = make_label(product, fmd5)
        row = {"product_id": product, "rel_dir": "DATA/SRU_EDR/JUPITER/ORBIT_42", "orbit": "42",
               "start_time": "2022-05-22T18:00:25.917", "exposure_s": "0.01",
               "label_md5": hashlib.md5(lbl).hexdigest(), "fit_md5": fmd5}
        fp, lp = os.path.join(td, product + ".FIT"), os.path.join(td, product + ".LBL")
        open(fp, "wb").write(fit)
        open(lp, "wb").write(lbl)
        sru.check_label(row, lp)
        data = sru.check_fit(row, fp)
        a = sru.decode_frame(data)
        want = struct.pack("<%dh" % len(px), *px)
        assert sru.le_bytes(a) == want, "sru decode mismatch"
        assert sru.border_zero(a) == sru.BORDER_PIXELS == 2044
        st = sru.frame_stats(a)
        assert st["max"] == 32767 and st["min"] == 0 and st["negative_count"] == 0
        assert st["zero_count"] == 2044
        # independent verifier path
        assert verify_sru.decode_independent(fit) == want, "verify decode mismatch"
        assert verify_sru.label_fit_md5(lbl.decode("ascii")) == fmd5

        def write_and_check(blob, label_over=None, rowmod=None):
            r = dict(row)
            if rowmod:
                r.update(rowmod)
            open(fp, "wb").write(blob)
            r["fit_md5"] = hashlib.md5(blob).hexdigest()
            lb = make_label(product, r["fit_md5"], **(label_over or {}))
            open(lp, "wb").write(lb)
            r["label_md5"] = hashlib.md5(lb).hexdigest()
            sru.check_label(r, lp)
            sru.check_fit(r, fp)

        write_and_check(fit)  # positive control through the helper
        expect_fail(lambda: write_and_check(make_fits(px, [("BZERO", "32768")])), "BZERO")
        expect_fail(lambda: write_and_check(make_fits(px, [("BSCALE", "2.0")])), "BSCALE")
        expect_fail(lambda: write_and_check(make_fits(px, bitpix=32)), "BITPIX 32")
        expect_fail(lambda: write_and_check(make_fits(px[:256 * 512], naxis1=256)), "NAXIS1 256")
        expect_fail(lambda: write_and_check(make_fits(px, pad_delta=2880)), "extra record")
        expect_fail(lambda: write_and_check(make_fits(px, pad_delta=-100)), "truncated")
        expect_fail(lambda: write_and_check(fit, {"JNO:TDI_ON": '"YES"'}), "TDI on")
        expect_fail(lambda: write_and_check(fit, {"RATIONALE_DESC": '"Stars"'}), "Stars")
        expect_fail(lambda: write_and_check(fit, {"TARGET_NAME": '"JUPITER"'}), "Jupiter")
        expect_fail(lambda: write_and_check(fit, {"IMAGE_OFFSET": "5761"}), "image offset")
        expect_fail(lambda: write_and_check(fit, {"SCALING_FACTOR": '"2.0"'}), "scaling")
        # bad pinned MD5s
        open(fp, "wb").write(fit)
        open(lp, "wb").write(lbl)
        expect_fail(lambda: sru.check_fit(dict(row, fit_md5="0" * 32), fp), "fit md5")
        expect_fail(lambda: sru.check_label(dict(row, label_md5="0" * 32), lp), "label md5")
        expect_fail(lambda: sru.check_label(dict(row, exposure_s="1"), lp), "exposure")
        # nonzero padding is rejected
        bad = bytearray(fit)
        bad[-1] = 1
        expect_fail(lambda: write_and_check(bytes(bad)), "nonzero padding")
    print("selftest_sru: ok")


if __name__ == "__main__":
    main()
