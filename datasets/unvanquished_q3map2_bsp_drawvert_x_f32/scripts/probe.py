"""Authoring probe (not used by download/build/verify).

Reads, with small curl range requests, the zip central directory of each release map dpk
on dl.unvanquished.net/pkg, records size, central-directory sha256 and the BSP member
entry, and extracts README.md / about/*.txt for licence review. Writes probe.json and
about/ into the CURRENT directory: run it from a scratch directory under /tmp.
The pinned md5 values come from the pkg/md5sums member of
https://dl.unvanquished.net/release/unvanquished_0.56.2.zip (read by range request).
"""
import struct, zlib, subprocess, sys, json, hashlib, os
BASE="https://dl.unvanquished.net/pkg/"
MAPS=["antares_1.1","chasm_1.3","forlorn_0.16","parpax_2.8","perseus_1.1","plat23_1.14","spacetracks_1.2","station15_1.2","thunder_1.4","vega_1.5","yocto_1.1"]
def rng(url,a,b):
    return subprocess.run(["curl","-sS","--fail","--max-time","120","-r",f"{a}-{b}",url],capture_output=True,check=True).stdout
def size(url):
    h=subprocess.run(["curl","-sSI","--fail","--max-time","60",url],capture_output=True,check=True).stdout.decode()
    for l in h.splitlines():
        if l.lower().startswith("content-length"): return int(l.split(":")[1])
out={}
os.makedirs("about",exist_ok=True)
for m in MAPS:
    url=BASE+f"map-{m}.dpk"; sz=size(url)
    tail=rng(url,max(0,sz-65536),sz-1); base=max(0,sz-65536)
    i=tail.rfind(b'PK\x05\x06'); n,cds,cdo=struct.unpack_from('<HII',tail,i+10)
    cd=tail[cdo-base:cdo-base+cds]
    ents=[]; p=0
    while p<len(cd):
        assert cd[p:p+4]==b'PK\x01\x02'
        meth,=struct.unpack_from('<H',cd,p+10); crc,cs,us,fl,el,cl=struct.unpack_from('<IIIHHH',cd,p+16)
        off,=struct.unpack_from('<I',cd,p+42); name=cd[p+46:p+46+fl].decode()
        ents.append(dict(name=name,meth=meth,crc=crc,cs=cs,us=us,off=off)); p+=46+fl+el+cl
    rec=dict(size=sz,cd_sha256=hashlib.sha256(tail[cdo-base:]).hexdigest(),n=len(ents))
    for e in ents:
        nm=e['name']; low=nm.lower()
        if low.endswith('.bsp'): rec['bsp']=e
        if low.startswith('about/') or 'license' in low or 'readme' in low or 'copying' in low or low.endswith('.txt'):
            if e['us']<200000 and not nm.endswith('/'):
                b=rng(url,e['off'],e['off']+30+512+e['cs'])
                fl,el=struct.unpack_from('<HH',b,26); d=b[30+fl+el:30+fl+el+e['cs']]
                t=zlib.decompress(d,-15) if e['meth']==8 else d
                assert zlib.crc32(t)==e['crc']
                fn="about/"+m+"__"+nm.replace('/','__'); open(fn,'wb').write(t)
                rec.setdefault('texts',[]).append(nm)
    rec['models']=[e['name'] for e in ents if e['name'].lower().startswith('models/')]
    rec['names']=[e['name'] for e in ents]
    out[m]=rec
    print(m,sz,rec['n'],rec.get('bsp'),rec.get('texts'),file=sys.stderr)
json.dump(out,open("probe.json","w"),indent=1)
