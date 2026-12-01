#!/usr/bin/env python3
"""Synthetic end-to-end and negative-path self-test for the MWR recipe.

Builds a fake DATA_DIR with 12 small EDR CSVs + PDS3 labels laid out like
the real archive (1275-byte header, 147 fields, CRLF), runs the build and
the independent verifier, and checks drop/withhold accounting, exact sample
bytes and that malformed inputs are fatal.
"""
import hashlib
import json
import os
import random
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mwr_edr  # noqa: E402

DATASET_ID = mwr_edr.DATASET_ID
HEADER = (
    "t_ephem_time,t_utc_doy,pktType,pktCnt,fswVer,ScienceVer,SensorVer,DumpError,DumpMemory,UploadEnabled"
    ",LogBufFull,BootState,R6Power,R5Power,R4Power,R3Power,R2Power,R1Power,IdleMode,ForcedSide,SensorSynt"
    "h,ReceiverSynth,DiagMode,LogIdle,CRCInROM,SCTimeSec,SCTimeSubSec,ClksSinceSCTime,CRC,Resets,MissedSC"
    "Time,ReceiverStatus,SeqNumber,SeqIndex,CmdsRecvd,CmdsExec,CmdsReject,LastSCMsgRecvd,LastMsgTime,Rece"
    "ntErr,ErrorCnt,CDU_P5V,LNA_P7V,LNA_N5V,ND_P15V,VFC_P12V,VFC_N12V,HKU_P12V,HKU_N12V,HKU1_VCAL_A,HKU1_"
    "VCAL_B,HKU2_VCAL_A,HKU2_VCAL_B,HKU1_RTD_CAL_LO,HKU1_RTD_CAL_HI,HKU1_PRT_CAL_LO,HKU1_PRT_CAL_HI,HKU2_"
    "RTD_CAL_LO,HKU2_RTD_CAL_HI,HKU2_PRT_CAL_LO,HKU2_PRT_CAL_HI,PDUR_A,PDUR_B,HKU_1,HKU_2,CDU,PDUD,R1T1,R"
    "1T2,R1T3,R1T4,INT_RFTL1T1,INT_RFTL1T2,RFTL1T1,RFTL1T2,RFTL1T3,A1T1,A1T2,A1T3,A1T4,R2T1,R2T2,R2T3,R2T"
    "4,INT_RFTL2T1,INT_RFTL2T2,RFTL2T1,RFTL2T2,RFTL2T3,A2T1,A2T2,A2T3,R3T1,R3T2,R3T3,R3T4,INT_RFTL3T1,INT"
    "_RFTL3T2,RFTL3T1,RFTL3T2,RFTL3T3,A3T1,A3T2,A3T3,R4T1,R4T2,R4T3,R4T4,INT_RFTL4T1,INT_RFTL4T2,RFTL4T1,"
    "RFTL4T2,RFTL4T3,RFTL4T4,A4T1,A4T2,A4T3,R5T1,R5T2,R5T3,R5T4,INT_RFTL5T1,INT_RFTL5T2,RFTL5T1,RFTL5T2,R"
    "FTL5T3,A5T1,A5T2,R6T1,R6T2,R6T3,R6T4,INT_RFTL6T1,INT_RFTL6T2,RFTL6T1,RFTL6T2,RFTL6T3,A6T1,RecvrConfi"
    "g,R1_1Count,R1_2Count,R2_1Count,R2_2Count,R3Count,R4Count,R5Count,R6Count")
NROWS = 1200
NFILES = 12


def check(cond, msg):
    if not cond:
        sys.exit("SELFTEST FAIL: " + msg)


CSV_COUNT_COLS = ["R1_1Count", "R1_2Count", "R2_1Count", "R2_2Count",
                  "R3Count", "R4Count", "R5Count", "R6Count"]  # fields 140-147


def make_csv(rng, overflow=False, blank_row=None, pkt2_row=None):
    names = HEADER.split(",")
    assert len(names) == 147 and len(HEADER) + 2 == 1275
    lines = [HEADER]
    expect = [[] for _ in range(8)]
    t = 680133669.651
    for i in range(NROWS):
        row = [""] * 147
        row[0] = "%.3f" % t
        row[1] = "2021-202T10:00:00.468"
        row[2] = "2" if i == pkt2_row else "0"
        row[3] = str(9422 + i)
        row[138] = str((0, 1, 0, 8, 0, 2)[i % 6])
        counts = [10000 + rng.randrange(0, 50000) for _ in range(8)]
        if i == 0:
            counts[0], counts[1] = 0, 65535  # edges of the uint16 range
        if overflow and i == 7:
            counts[0] = 65536  # R1_1Count over the uint16 range -> sample withheld
        if i == 11:
            counts[6] = 70000  # R5Count is not a series; its overflow must be ignored
        for k in range(8):
            row[139 + k] = str(counts[k])
        if i == blank_row:
            row[139 + 3] = ""
        if row[2] == "0" and i != blank_row:
            for k in range(8):
                expect[k].append(counts[k])
        lines.append(",".join(row))
        t += 0.1
    return ("\r\n".join(lines) + "\r\n").encode("ascii"), expect


def label(name, md5, rows):
    return ('PDS_VERSION_ID = "PDS3"\r\nRECORD_BYTES = 1275\r\nFILE_RECORDS = %d\r\n'
            'MD5_CHECKSUM = "%s"\r\nDATA_SET_ID = "JNO-J-MWR-2-EDR-V2.0"\r\n'
            'PRODUCT_ID = "%s"\r\n^HEADER = ("%s",1)\r\nOBJECT = HEADER\r\nBYTES = 1275\r\n'
            'END_OBJECT = HEADER\r\nOBJECT = SPREADSHEET\r\nROWS = %d\r\nROW_BYTES = 322\r\n'
            'FIELDS = 147\r\nFIELD_DELIMITER = "COMMA"\r\n^STRUCTURE = "MWR_EDR_V04.FMT"\r\n'
            'END_OBJECT = SPREADSHEET\r\nEND\r\n' % (rows + 1, md5, name, name, rows))


def write_manifest(path, totals):
    parts = []
    for sid, _ in mwr_edr.SERIES:
        c, b = totals.get(sid, (0, 0))
        parts.append('[[series]]\nid = "%s"\nrole = "primary"\nnumeric_kind = "uint"\n'
                     'bit_width = 16\nsample_count = %d\ntotal_size_bytes = %d\n' % (sid, c, b))
    open(path, "w").write("\n".join(parts))


def run(args, expect_ok=True):
    p = subprocess.run([sys.executable, *args], capture_output=True, text=True)
    if expect_ok and p.returncode != 0:
        sys.exit("SELFTEST FAIL: %s\n%s%s" % (args, p.stdout[-2000:], p.stderr[-2000:]))
    if not expect_ok and p.returncode == 0:
        sys.exit("SELFTEST FAIL: expected failure for %s" % args)
    return p


def main():
    rng = random.Random(7)
    with tempfile.TemporaryDirectory(prefix="mwr_selftest_") as tmp:
        root = os.path.join(tmp, "data")
        dl = os.path.join(root, "downloads", DATASET_ID)
        os.makedirs(os.path.join(dl, "csv"))
        os.makedirs(os.path.join(dl, "lbl"))
        inv = os.path.join(tmp, "files.tsv")
        expected = {}
        with open(inv, "w") as fo:
            fo.write("dir\tfile\torbit\tpass_index\tpass_files\thour_position\t"
                     "size_bytes\tmd5\trows\tstart_time\n")
            for j in range(NFILES):
                name = "MWR%02dDR2021202%02d0000_R36000_V02.CSV" % (j + 1, j)
                data, exp = make_csv(rng, overflow=(j == 3), blank_row=(5 if j == 1 else None),
                                     pkt2_row=(9 if j == 2 else None))
                md5 = hashlib.md5(data).hexdigest()
                open(os.path.join(dl, "csv", name), "wb").write(data)
                open(os.path.join(dl, "lbl", name[:-4] + ".LBL"), "w").write(label(name, md5, NROWS))
                fo.write("2021/2021202\t%s\t%d\t%d\t8\t%d\t%d\t%s\t%d\t2021-07-21T%02d:00:00.418\n"
                         % (name, j + 1, j, j % 8, len(data), md5, NROWS, j))
                expected[name] = exp
        tool = os.path.join(HERE, "mwr_edr.py")
        run([tool, "check-downloads", "--inventory", inv, "--downloads", dl])
        run([tool, "build", "--inventory", inv, "--data-root", root])
        rows = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
        nser = len(mwr_edr.SERIES)
        check(nser == 7 and "R5Count" not in [c for _, c in mwr_edr.SERIES], "series list")
        check(len(rows) == NFILES * nser - 1, "expected one withheld sample, got %d rows" % len(rows))
        totals = {}
        for r in rows:
            col = dict(mwr_edr.SERIES)[r["series_id"]]
            k = CSV_COUNT_COLS.index(col)
            exp = expected[r["source_file"]][k]
            raw = open(os.path.join(root, r["sample_path"]), "rb").read()
            check(raw == struct.pack("<%dH" % len(exp), *exp), "sample bytes %s" % r["sample_path"])
            check(r["value_count"] == len(exp) and r["sample_size_bytes"] == 2 * len(exp), "counts")
            t = totals.setdefault(r["series_id"], [0, 0])
            t[0] += 1
            t[1] += len(raw)
        r1 = [r for r in rows if r["source_file"].startswith("MWR02")][0]
        check(r1["dropped_blank_count_rows"] == 1 and r1["value_count"] == NROWS - 1, "blank drop")
        r2 = [r for r in rows if r["source_file"].startswith("MWR03")][0]
        check(r2["dropped_non_science_rows"] == 1, "pktType drop")
        st = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
        check(len(st["withheld_samples"]) == 1 and st["withheld_samples"][0]["series_id"]
              == "juno_mwr_r1_low_gain_counts_u16", "withheld record")
        man = os.path.join(tmp, "manifest.toml")
        write_manifest(man, totals)
        verifier = os.path.join(HERE, "verify_mwr.py")
        run([verifier, "--inventory", inv, "--data-root", root, "--manifest", man])

        # Negative paths.
        bad_man = os.path.join(tmp, "bad_manifest.toml")
        write_manifest(bad_man, {k: (v[0], v[1] + 2) for k, v in totals.items()})
        run([verifier, "--inventory", inv, "--data-root", root, "--manifest", bad_man], expect_ok=False)
        victim = os.path.join(root, rows[0]["sample_path"])
        good = open(victim, "rb").read()
        open(victim, "wb").write(good[:-2] + bytes([good[-2] ^ 1, good[-1]]))
        run([verifier, "--inventory", inv, "--data-root", root, "--manifest", man], expect_ok=False)
        open(victim, "wb").write(good)
        data, _ = make_csv(rng)
        lines = data.split(b"\r\n")
        for bad, why in [
            (data[:-2], "missing final CRLF"),
            (data[:data.rindex(b"\r\n", 0, len(data) - 2) + 2], "short row count"),
            (b"\r\n".join(lines[:4] + [lines[4] + b","] + lines[5:]), "extra field"),
            (b"\r\n".join([lines[0] + b"X"] + lines[1:]), "header length"),
        ]:
            try:
                mwr_edr.parse_edr(bad, NROWS)
                sys.exit("SELFTEST FAIL: parse accepted input with %s" % why)
            except mwr_edr.EdrError:
                pass
        bad = data.split(b"\r\n")
        f = bad[3].split(b",")
        f[143] = b"12a4"
        bad[3] = b",".join(f)
        try:
            mwr_edr.parse_edr(b"\r\n".join(bad), NROWS)
            sys.exit("SELFTEST FAIL: non-integer count accepted")
        except mwr_edr.EdrError:
            pass
    print("selftest ok")


if __name__ == "__main__":
    main()
