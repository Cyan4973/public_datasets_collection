#!/usr/bin/env python3
"""Probe (not part of download/build): which receiver channel do LAS WDP packets carry?

Usage: python3 probe_channel.py F.pls F.wvs F.las F.wdp   (inflated members of one tile zip:
  *_pulse/T_x_y/F_*.pls|.wvs and *_las/T_x_y/F_*.las|.wdp)
Parses the PulseWaves 0.3 pulse descriptors and every pulse's sampling segments
(reference / returning low-power ch 1 / returning high-power ch 0, 8 bits per
sample), hashes each segment, and looks up every distinct LAS waveform packet
(narrowed to 8 bit) among them. Results recorded in README.md (2026-11-30):
F_150326_132905_T_316000_232500: 180,772/180,772 packets = low-power segments;
F_150326_145809_T_315500_233500: 159,268/159,268 packets = low-power segments.
"""

import struct, sys, collections, hashlib

pls = open(sys.argv[1], "rb").read()
wvs = open(sys.argv[2], "rb").read()
las = open(sys.argv[3], "rb").read()
wdp = open(sys.argv[4], "rb").read()
assert pls[:15] == b"PulseWavesPulse"
o = 16 + 4 + 4 + 16 + 64 + 64 + 2 + 2 + 1 + 1
hsize, off_pulse, npulse, pfmt, pattr, psize, pcomp, _res, nvlr, navlr = struct.unpack_from("<HqqIIIIqIi", pls, o)
print("hdr", hsize, off_pulse, npulse, pfmt, pattr, psize, pcomp, nvlr, navlr)
descs = {}
tables = {}
def parse_vlr(uid, rid, body, desc):
    if uid == b"PulseWaves_Spec" and 200001 <= rid < 200255:
        size, _, oc, nextra, nsamp, su, comp, scan = struct.unpack_from("<IIiHHfII", body, 0)
        cdesc = body[size - 64:size].rstrip(b"\0")
        p = size
        samplings = []
        for i in range(nsamp):
            ssize = struct.unpack_from("<I", body, p)[0]
            (_, _, typ, ch, _, bdur, sdur, odur, bnseg, bnsmp, nseg, nsmpl, bps, lut, ssu, scomp) = struct.unpack_from(
                "<IIBBBBffBBHIHHfI", body, p)
            sd = body[p + ssize - 64:p + ssize].rstrip(b"\0")
            samplings.append(dict(type=typ, ch=ch, bdur=bdur, bnseg=bnseg, bnsmp=bnsmp, nseg=nseg, nsmpl=nsmpl, bps=bps, lut=lut, desc=sd))
            p += ssize
        descs[rid - 200000] = (cdesc, nextra, samplings)
    else:
        print("VLR", uid, rid, len(body), desc)
p = hsize
for i in range(nvlr):
    uid = pls[p:p + 16].rstrip(b"\0"); rid, _, rl = struct.unpack_from("<IIq", pls, p + 16)
    desc = pls[p + 32:p + 96].rstrip(b"\0")
    parse_vlr(uid, rid, pls[p + 96:p + 96 + rl], desc)
    p += 96 + rl
for k, (cd, ne, ss) in sorted(descs.items()):
    print(k, cd, ne, [(s["type"], s["ch"], s["bdur"], s["bnseg"], s["bnsmp"], s["nseg"], s["nsmpl"], s["bps"], s["lut"], s["desc"]) for s in ss])
# pulses
seg_by_hash = {}
chan_samples = collections.defaultdict(int)
desc_count = collections.Counter()
for i in range(npulse):
    q = off_pulse + i * psize
    t, ow = struct.unpack_from("<qq", pls, q)
    dbits = struct.unpack_from("<H", pls, q + 8 + 8 + 24 + 4)[0]
    di = dbits & 0xFF
    desc_count[di] += 1
    cd, ne, ss = descs[di]
    w = ow + ne
    for s in ss:
        nseg = s["nseg"]
        if s["bnseg"]:
            nseg = wvs[w] if s["bnseg"] == 8 else struct.unpack_from("<H", wvs, w)[0]
            w += s["bnseg"] // 8
        for k in range(nseg):
            if s["bdur"]:
                w += s["bdur"] // 8
            n = s["nsmpl"]
            if s["bnsmp"]:
                n = wvs[w] if s["bnsmp"] == 8 else struct.unpack_from("<H", wvs, w)[0]
                w += s["bnsmp"] // 8
            assert s["bps"] == 8
            seg = wvs[w:w + n]
            w += n
            label = (s["type"], s["ch"])
            chan_samples[label] += n
            seg_by_hash.setdefault(hashlib.md5(seg).digest(), set()).add(label)
print("pulse descriptors", desc_count)
print("samples per (type,channel)", dict(chan_samples))
# match LAS packets
off_points = struct.unpack_from("<I", las, 96)[0]; npts = struct.unpack_from("<I", las, 107)[0]
seen = set(); match = collections.Counter()
for i in range(npts):
    q = off_points + i * 57
    di, bo, ps = struct.unpack_from("<BQI", las, q + 28)
    if bo in seen: continue
    seen.add(bo)
    vals = struct.unpack_from("<%dH" % (ps // 2), wdp, bo)
    lab = seg_by_hash.get(hashlib.md5(bytes(vals)).digest())
    match[(di, tuple(sorted(lab)) if lab else None)] += 1
print("LAS packet -> WVS segment label", match)
