#!/usr/bin/env python3
"""Synthetic self-test: write a tiny HDF5 file with the PILArNet `point` layout
(superblock v3, v2 root OHDR with lookup3 checksums, v1 dataset header, vlen<float32>,
two-level chunk B-tree, a GCOL shared by two events plus a free-space object, partial
last chunk) and check that h5vlen.py and verify_pilarnet.py decode it exactly and that
a filter pipeline and a corrupted checksum are rejected."""
import struct, random, sys, os, tempfile, shutil
from pathlib import Path
S=str(Path(__file__).resolve().parent)
WORK=tempfile.mkdtemp(prefix="pilarnet_selftest_")
os.chdir(WORK)
sys.path.insert(0,S)
import h5vlen as H

random.seed(7)
buf = bytearray(b"\0"*4096)  # reserve space for superblock + root header
def put(b):
    a = len(buf); buf.extend(b);
    while len(buf)%8: buf.append(0)
    return a

NEV, CH = 10, 4  # 10 events, chunks of 4 -> 3 chunks (last partial)
events = []
for i in range(NEV):
    n = random.randint(3, 40)
    vals=[]
    for _ in range(n):
        vals += [random.randint(0,767),random.randint(0,767),random.randint(0,767),random.random()*9,random.random()*9,random.random()*1000,random.randint(1,100000),random.random()*90]
    events.append(struct.pack(f"<{len(vals)}f",*vals))
# GCOLs: events 2 and 3 share one collection; add a free-space object at end of shared one
refs = {}
def gcol(objs, extra_free=0):
    body = bytearray()
    for idx, data in objs:
        body += struct.pack("<HHIQ", idx, 1, 0, len(data)) + data + b"\0"*(-len(data)%8)
    if extra_free:
        body += struct.pack("<HHIQ", 0, 0, 0, extra_free) + b"\0"*extra_free
    size = 16 + len(body)
    return b"GCOL" + bytes([1,0,0,0]) + struct.pack("<Q", size) + body
for i in range(NEV):
    if i == 3: continue
    if i == 2:
        a = put(gcol([(1,events[2]),(2,events[3])], extra_free=32)); refs[2]=(a,1); refs[3]=(a,2)
    else:
        a = put(gcol([(1,events[i])])); refs[i]=(a,1)
chunks=[]
for c0 in range(0,NEV,CH):
    raw=b""
    for i in range(c0, c0+CH):
        if i < NEV: raw += struct.pack("<IQI", len(events[i])//4, refs[i][0], refs[i][1])
        else: raw += b"\0"*16
    chunks.append((c0, put(raw), len(raw)))
def tree(level, entries):  # entries: (offset, size, child)
    b = b"TREE" + bytes([1, level]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", 2**64-1, 2**64-1)
    for off, size, child in entries:
        b += struct.pack("<IIQQ", size, 0, off, 0) + struct.pack("<Q", child)
    b += struct.pack("<IIQQ", 0, 0, NEV, 0)
    return b
leaf1 = put(tree(0, [(c[0], c[2], c[1]) for c in chunks[:2]]))
leaf2 = put(tree(0, [(c[0], c[2], c[1]) for c in chunks[2:]]))
btree = put(tree(1, [(0, chunks[0][2], leaf1), (8, chunks[2][2], leaf2)]))
# v1 object header for 'point'
def msg(t, data, flags=0):
    data += b"\0"*(-len(data)%8)
    return struct.pack("<HHB3x", t, len(data), flags) + data
dspace = bytes([1,1,1,0,0,0,0,0]) + struct.pack("<QQ", NEV, 2**64-1)
base = bytes([0x11, 0x20, 0x1f, 0]) + struct.pack("<I", 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
dtype = bytes([0x19, 0, 0, 0]) + struct.pack("<I", 16) + base
layout = bytes([3, 2, 2]) + struct.pack("<Q", btree) + struct.pack("<II", CH, 16)
body = msg(1, dspace) + msg(3, dtype, 1) + msg(5, bytes([2,3,0,1,0,0,0,0])) + msg(8, layout)
point = put(struct.pack("<BBHII", 1, 0, 4, 1, len(body)) + b"\0"*4 + body)
# root group: v2 OHDR with link info, group info, link
def m2(t, data): return bytes([t]) + struct.pack("<H", len(data)) + b"\0" + data
linfo = bytes([0,0]) + struct.pack("<QQ", 2**64-1, 2**64-1)
link = bytes([1, 0, 5]) + b"point" + struct.pack("<Q", point)
link2 = bytes([1, 0, 7]) + b"cluster" + struct.pack("<Q", 12345)
msgs = m2(2, linfo) + m2(10, b"\0\0") + m2(6, link2) + m2(6, link)
oh = b"OHDR" + bytes([2, 0x00]) + bytes([len(msgs)]) + msgs
oh += struct.pack("<I", H.lookup3(oh))
buf[48:48+len(oh)] = oh
sb = H.HDF5_SIGNATURE + bytes([3, 8, 8, 0]) + struct.pack("<4Q", 0, 2**64-1, len(buf), 48)
sb += struct.pack("<I", H.lookup3(sb))
buf[0:48] = sb
open("synth.h5","wb").write(buf)

# --- h5vlen reader (split into two sparse segments to exercise SparseFile) ---
cut = point
open("synth.a","wb").write(buf[:cut]); open("synth.b","wb").write(buf[cut:])
f = H.SparseFile([(0,"synth.a"),(cut,"synth.b")])
info = H.open_vlen_dataset(f, "point")
assert info["dims"] == [NEV] and info["layout"]["chunk_dims"] == [CH,16], info
assert [c[0] for c in info["chunks"]] == [0,4,8], info["chunks"]
heap = H.GlobalHeap(f); got=[]
for off, csize, fm, addr in info["chunks"]:
    for j,(L,ga,gi) in enumerate(H.chunk_refs(f, addr, csize)):
        if off+j >= NEV: continue
        d = heap.read(ga, gi); assert len(d) == 4*L; got.append(d)
assert got == events, "h5vlen mismatch"
# reject a filter pipeline / compressed variant
bad = bytearray(buf);
i = bad.find(struct.pack("<HHB3x", 8, 24, 0)); assert i > 0
bad[i:i+2] = struct.pack("<H", 0x0B); open("bad.h5","wb").write(bad)
try:
    H.open_vlen_dataset(H.SparseFile([(0,"bad.h5")]), "point"); raise SystemExit("filter not rejected")
except H.H5Error as e: print("rejected as expected:", e)
# corrupt checksum
bad = bytearray(buf); bad[60] ^= 1; open("bad2.h5","wb").write(bad)
try:
    H.open_vlen_dataset(H.SparseFile([(0,"bad2.h5")]), "point"); raise SystemExit("checksum not rejected")
except H.H5Error as e: print("rejected as expected:", e)

# --- verify's independent walker (single level B-tree required: build a flat variant) ---
class FakeBlob:
    def at(self, off, n): return bytes(buf2[off:off+n])
buf2 = bytearray(buf)
flat = tree(0, [(c[0], c[2], c[1]) for c in chunks])
fa = len(buf2); buf2 += flat
# patch layout btree address
li = buf2.find(bytes([3,2,2]) + struct.pack("<Q", btree)); buf2[li+3:li+11] = struct.pack("<Q", fa)
# verify hard-codes chunk dims (2088,16) and 66,800 events: patch those checks by monkeypatching
src = open(S+"/verify_pilarnet.py").read().replace("(2088, 16)", f"({CH}, 16)").replace("66_800", str(NEV)).replace("33_408", str(CH*16))
ns = {"__name__":"v"}; exec(compile(src, "v", "exec"), ns)
refs0 = ns["locate_refs"](FakeBlob())
assert len(refs0) == CH
for j,(L,ga,gi) in enumerate(refs0):
    assert ns["heap_object"](FakeBlob(), ga, gi) == events[j]
f.close()
shutil.rmtree(WORK)
print("synthetic self-test OK:", NEV, "events,", len(buf), "bytes")
