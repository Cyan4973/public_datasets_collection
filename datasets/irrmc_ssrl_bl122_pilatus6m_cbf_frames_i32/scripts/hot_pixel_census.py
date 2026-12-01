#!/usr/bin/env python3
"""Hot-pixel census of the built frames (documentation only; build/verify do not run it).

Usage: python3 scripts/hot_pixel_census.py [DATA_DIR] [index.jsonl]

Definitions (as quoted in README.md / manifest.toml):
- a detector position is *recurring* if its value exceeds 32,767 in two or more of the 29 frames
  (unmasked hot/defective pixel at a fixed position);
- a high pixel that is not at a recurring position is *frame-unique*;
- a pixel is *spot-like* if any of its 8 neighbours is at least 2% of its value.
"""
import os
import json, sys, array
from collections import Counter
R=sys.argv[1] if len(sys.argv)>1 else '.data'
IDX=sys.argv[2] if len(sys.argv)>2 else os.path.join(R,'index/irrmc_ssrl_bl122_pilatus6m_cbf_frames_i32/samples.jsonl')
rows=[json.loads(l) for l in open(IDX)]
H,W=2527,2463
frames={}
for r in rows:
    a=array.array('i'); a.frombytes(open(os.path.join(R,r['sample_path']),'rb').read())
    assert sys.byteorder=='little' and len(a)==H*W
    hi=[i for i,v in enumerate(a) if v>32767]
    frames[r['project']]=(a,hi)
cnt=Counter()
for a,hi in frames.values(): cnt.update(hi)
recur={i for i,c in cnt.items() if c>=2}
print("recurring positions (>32767 in >=2 frames):",len(recur))
print("top:",[(c,divmod(i,W)) for i,c in cnt.most_common(8)])
def nbrs(i):
    y,x=divmod(i,W)
    for dy in(-1,0,1):
        for dx in(-1,0,1):
            if dy or dx:
                yy,xx=y+dy,x+dx
                if 0<=yy<H and 0<=xx<W: yield yy*W+xx
def spot(a,i): return any(a[j]>=0.02*a[i] for j in nbrs(i))
def adjm2(a,i): return any(a[j]==-2 for j in nbrs(i))
T=dict(n65=0,rec65=0,uni65=0,uni65s=0,adj=0); f65=0; f32s=[]; f65s=[]
for p,(a,hi) in sorted(frames.items()):
    h65=[i for i in hi if a[i]>65535]
    rec65=[i for i in h65 if i in recur]; uni65=[i for i in h65 if i not in recur]
    u65s=sum(spot(a,i) for i in uni65)
    uni32=[i for i in hi if i not in recur]; u32s=sum(spot(a,i) for i in uni32)
    recpres=sum(1 for i in hi if i in recur)
    T['n65']+=len(h65); T['rec65']+=len(rec65); T['uni65']+=len(uni65); T['uni65s']+=u65s
    T['adj']+=sum(adjm2(a,i) for i in rec65)
    if h65: f65+=1
    if u32s: f32s.append((p,u32s))
    if u65s: f65s.append((p,u65s))
    mx=max(a); im=a.index(mx)
    print(p,"n>65535=%d rec=%d uni=%d uniSpot=%d | n>32767=%d recPresent=%d uni32=%d uni32Spot=%d | max=%d at %s"%(len(h65),len(rec65),len(uni65),u65s,len(hi),recpres,len(uni32),u32s,mx,divmod(im,W)))
print(T,"frames>65535:",f65)
print("frames spot-like unique >65535:",f65s)
print("frames spot-like unique >32767:",len(f32s),f32s)
pos65=set();
for a,hi in frames.values(): pos65.update(i for i in hi if a[i]>65535 and i in recur)
print("distinct recurring positions holding >65535 values:",len(pos65))
print("per-frame recurring positions >32767 min/max:",min(sum(1 for i in hi if i in recur) for a,hi in frames.values()),max(sum(1 for i in hi if i in recur) for a,hi in frames.values()))
print("unique >32767 total:",sum(sum(1 for i in hi if i not in recur) for a,hi in frames.values()))
