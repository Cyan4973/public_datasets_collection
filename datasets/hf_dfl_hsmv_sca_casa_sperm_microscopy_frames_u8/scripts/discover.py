#!/usr/bin/env python3
"""Author-time discovery for the HSMV sys-casa 200x clip list (run by discover.sh).

  select  OUT  : read OUT/tree/sub-*.json (HF tree API, pinned revision) and
                 OUT/side/*.json sidecars; assert 140 .avi of 1,179,674,112
                 bytes and 140 sidecars; keep Magnification == '200' SCA clips;
                 write OUT/selected.tsv
  idx1    OUT  : parse OUT/hdr/<clip>.bin, write OUT/idx1_requests.tsv
  pin     OUT RECIPE_DIR : parse headers + idx1, write RECIPE_DIR/clips.tsv
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hsmv_avi as H  # noqa: E402

COLS = ["clip_id", "path", "lfs_sha256", "size", "subject", "session", "run", "prep_type", "dilution",
        "experiment_date", "first_frame", "idx1_pos", "frame_225_offset", "frame_675_offset",
        "frame_225_sha256", "frame_675_sha256"]


def clip_id(path):
    base = os.path.basename(path)
    assert base.startswith("sys-casa_") and base.endswith("_video.avi"), base
    return base[len("sys-casa_"):-len("_video.avi")]


def select(out):
    avi, sides = {}, {}
    for f in sorted(glob.glob(os.path.join(out, "tree", "sub-*.json"))):
        for x in json.load(open(f)):
            if x["path"].endswith(".avi"):
                avi[x["path"]] = x
            elif x["path"].endswith("_video.json"):
                sides[x["path"]] = x
    assert len(avi) == 140, len(avi)
    assert len(sides) == 140, len(sides)
    assert all(x["size"] == H.FILE_SIZE and x["lfs"]["size"] == H.FILE_SIZE for x in avi.values())
    rows = []
    mags = {}
    for p in sorted(avi):
        sp = p[:-len("_video.avi")] + "_video.json"
        d = json.load(open(os.path.join(out, "side", os.path.basename(sp))))
        mags[d["Magnification"]] = mags.get(d["Magnification"], 0) + 1
        assert d["System"] == "casa" and d["ManufacturersModelName"] == "Sperm Class Analyzer (SCA)", p
        if d["Magnification"] != "200":
            continue
        cid = clip_id(p)
        assert cid == "sub-%s_ses-%s_run-%s" % (d["SubjectID"], d["Session"], d["Run"]), (cid, d)
        rows.append([cid, p, avi[p]["lfs"]["oid"], str(H.FILE_SIZE), d["SubjectID"], d["Session"], d["Run"],
                     d["Type"], d["Dilution"], d["ExperimentDate"]])
    print("magnification counts:", mags, "selected:", len(rows), file=sys.stderr)
    with open(os.path.join(out, "selected.tsv"), "w") as fh:
        for r in rows:
            fh.write("\t".join(r) + "\n")


def read_selected(out):
    return [line.rstrip("\n").split("\t") for line in open(os.path.join(out, "selected.tsv"))]


def idx1(out):
    with open(os.path.join(out, "idx1_requests.tsv"), "w") as fh:
        for r in read_selected(out):
            info = H.parse_header(open(os.path.join(out, "hdr", r[0] + ".bin"), "rb").read())
            fh.write("%s\t%s\t%d\t%d\n" % (r[0], r[1], info["idx1_pos"], H.FILE_SIZE - 1))


def pin(out, recipe_dir):
    lines = ["\t".join(COLS)]
    for r in read_selected(out):
        info = H.parse_header(open(os.path.join(out, "hdr", r[0] + ".bin"), "rb").read())
        assert info["bottom_up"], r[0]
        frames, n = H.parse_idx1(open(os.path.join(out, "idx1", r[0] + ".bin"), "rb").read(), info["movi_fourcc"])
        assert info["idx1_pos"] + n == info["riff_end"], r[0]
        offs = []
        for k in H.FRAME_INDICES:
            assert frames[k] == info["first_frame"] + k * H.CHUNK_BYTES, (r[0], k)
            offs.append(str(frames[k]))
        lines.append("\t".join(r + [str(info["first_frame"]), str(info["idx1_pos"])] + offs + ["-", "-"]))
    with open(os.path.join(recipe_dir, "clips.tsv"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("pinned clips:", len(lines) - 1, file=sys.stderr)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "select":
        select(sys.argv[2])
    elif cmd == "idx1":
        idx1(sys.argv[2])
    elif cmd == "pin":
        pin(sys.argv[2], sys.argv[3])
    else:
        sys.exit("unknown command")
