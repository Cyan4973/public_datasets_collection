#!/usr/bin/env python3
"""Documentation probe (not run by download/build/verify).

usage: lattice_probe.py <candidates.tsv: survey file points> <scratch_dir>
Fetches a 20,000-point mid-file hyperslab of uranium and potassium per file
via curl and reports fill count, range, distinct count and the share of values
on the 1e-1..1e-5 decimal lattices. Output of the 2026-11-30 run (it also
covered thorium for the first files): probe/lattice_probe_20261130.txt.
"""
import sys, struct, subprocess, os, array
sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import dods
D="https://thredds.nci.org.au/thredds/dodsC/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line"
out=sys.argv[2]; os.makedirs(out,exist_ok=True)
def share(vals,d):
    s=10**d; return sum(struct.unpack('<f',struct.pack('<f',round(x*s)/s))[0]==x for x in vals)/len(vals)
for line in open(sys.argv[1]):
    survey,file,n=line.split()[:3]; n=int(n)
    a=max(0,n//2-10000); b=min(n-1,a+19999)
    res=[file]
    for var in ('uranium', 'potassium'):
        dest=f"{out}/{file}.{var}.dods"
        if not os.path.exists(dest):
            subprocess.run(['curl','-fsS','-g','--retry','5','--max-time','300','-o',dest,f"{D}/{survey}/{file}.dods?{var}[{a}:1:{b}]"],check=True)
        _,m,p=dods.split(open(dest,'rb').read(),var)
        le=dods.be_to_le(p); k,nf=dods.drop_fill_le(le)
        v=array.array('f'); v.frombytes(k)
        if not v: res.append(f"{var}:allfill"); continue
        sh=[round(share(v,d),3) for d in (1,2,3,4,5)]
        res.append(f"{var}:fill={nf} min={min(v):.4f} max={max(v):.4f} distinct={len(set(v))} lat1-5={sh}")
    print('\t'.join(res),flush=True)
