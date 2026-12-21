#!/usr/bin/env python3
"""Author-phase probe (not run by build/verify): estimate each GEBCO_2026 TID
tile's code mix from every 180th raster row, fetched by HTTP multi-range GETs
on the loose tile. Usage: probe_tile_mix.py <tile-url> <label>. Results are in README.md."""
import struct,sys,subprocess,collections,re
url=sys.argv[1]; name=sys.argv[2]
h=subprocess.run(['curl','-sS','--max-time','60','-r','0-262143',url],capture_output=True,check=True).stdout
off=struct.unpack_from('<I',h,4)[0]; n=struct.unpack_from('<H',h,off)[0]; tags={}
for i in range(n):
    t,ty,c,v=struct.unpack_from('<HHII',h,off+2+12*i); tags[t]=(ty,c,v)
so=struct.unpack_from('<21600I',h,tags[273][2])
rows=list(range(90,21600,180))
rng=','.join(f'{so[r]}-{so[r]+21599}' for r in rows)
body=subprocess.run(['curl','-sS','--max-time','300','-D','/tmp/gebco_tid_probe_hdr.txt','-r',rng,url],capture_output=True,check=True).stdout
hdr=open('/tmp/gebco_tid_probe_hdr.txt').read(); b=re.search(r'boundary=(\S+)',hdr).group(1).encode()
parts=body.split(b'--'+b)
cnt=collections.Counter(); got=0
for p in parts:
    i=p.find(b'\r\n\r\n')
    if i<0: continue
    data=p[i+4:]
    if data.endswith(b'\r\n'): data=data[:-2]
    if len(data)!=21600: continue
    cnt.update(data); got+=1
tot=sum(cnt.values())
top=sorted(cnt.items(),key=lambda x:-x[1])
print(name,'rows',got,' '.join(f'{(k if k<128 else k-256)}:{v/tot*100:.2f}%' for k,v in top))
