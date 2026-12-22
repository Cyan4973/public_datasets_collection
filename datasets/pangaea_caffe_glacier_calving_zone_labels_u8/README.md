# pangaea_caffe_glacier_calving_zone_labels_u8

Expert-delineated glacier **zone label maps** from the CaFFe benchmark
(Gourmelon et al., ESSD 14, 4287–4313, 2022; PANGAEA
[doi:10.1594/PANGAEA.940950](https://doi.pangaea.de/10.1594/PANGAEA.940950),
CC BY 4.0). Glaciologists manually classified every pixel of multi-mission SAR
scenes of 7 marine-terminating glaciers (Jakobshavn/JAC, Daugaard-Jensen/DBE,
Sjögren-Inlet/SI, Jorum, Crane, Columbia/COL, Mapple) into four classes. The
native 8-bit PNG codes are emitted unchanged:

| code | class |
|-----:|-------|
| 0    | no information available (outside SAR coverage, shadow/layover) |
| 64   | rock outcrop |
| 127  | glacier |
| 254  | ocean incl. ice melange |

One sample = one complete scene label map, `height*width` uint8 row-major.

## Source and access

- One zip: `https://download.pangaea.de/dataset/940950/files/data_raw.zip`,
  2,858,650,015 bytes, Last-Modified 2022-02-10, byte ranges supported.
- Central directory: 394,711 bytes at offset 2,858,255,282, 2,735 entries.
  The 681 `data_raw/zones/{train,test}/*_zones.png` members are deflate,
  31.2 MB inflated / 26.2 MB compressed. They sit next to 2.83 GB of stored SAR
  amplitude PNGs, which are never fetched.
- `download.sh` fetches the CD+EOCD tail (pinned sha256) and re-checks the
  pinned `scripts/members.tsv` against it. It then range-fetches only the 86
  selected members, each from its local header offset through the end of its
  deflate data, and validates each one: HTTP 206, exact Content-Range, local
  header name/method/length, deflate termination, CRC32 and size from the CD,
  and IHDR dimensions. Total download: **3,745,304 bytes**.
- `discover.sh` documents how `scripts/members.tsv` was made. It uses the CD
  plus 7 multipart range GETs of the first 600 bytes of every zone member to
  read the local header length (30 + name + local extra, taken from the
  local header) and the PNG IHDR.

## Selection (bounded subset)

All 681 maps total 3,547,933,532 pixels, above the 1 GB cap. Map size depends
heavily on the mission: TSX/TDX average 8–9 Mpx, ERS/ENVISAT/S1 under 1 Mpx.
Maps are sorted by basename (glacier, date, mission; train and test
interleaved) and **every 8th** (index % 8 == 0) is kept. The stride was chosen
from the pinned IHDR sizes: stride 3 = 1.18 GB, 6 = 600 MB, 7 = 515 MB,
8 = 453 MB.

Realized: **86 maps, 452,701,914 bytes**, median ≈5.9 Mpx per map, all 7
glaciers (JAC 20, DBE 17, SI 16, COL 9, Jorum 9, Crane 8, Mapple 7), all 7
missions (TSX 45, ENVISAT 10, RSAT 8, TDX 6, S1 6, ERS 6, PALSAR 5), 70 train
and 16 test. No map is tiled or cropped.

## Decode

Stdlib only (`scripts/caffe_zones.py`):

1. Inflate the zip member with raw deflate and check its CRC32.
2. Parse the PNG chunks and check their CRCs. Require 8-bit grayscale,
   colour type 0, no interlace.
3. Concatenate all IDAT chunks, inflate, and require exactly (w+1)*h bytes.
4. Undo the scanline filters. All 5 types are implemented and self-tested on
   synthetic multi-IDAT PNGs. The source uses Sub on every row.
5. Write the raw pixels.

The build fails on any value outside {0,64,127,254} and on constant maps.

`scripts/verify_zones.py` is independent of the build module. It re-inflates
each member, applies the PNG **forward** filter of every scanline to the
emitted sample, and requires a byte-exact match with the source IDAT scanline.
It also re-checks the value set, per-map histograms, sha256, index fields, the
manifest `sample_count`/`total_size_bytes`, and checks for stray files.

Per-sample metadata in `samples.jsonl`: shape, glacier, acquisition date,
mission, pixel spacing (m, from the CaFFe file name), split, source member,
PNG filter counts, value histogram, dominant-value fraction, sha256.

## Notes / caveats

- Homogeneity: every map uses the same 4-code legend and the same manual
  annotation protocol. The missions differ in pixel spacing (6–20 m), which
  changes blob scale but not the code lattice. A fallback, if requested, is to
  keep only TSX+TDX maps.
- Fill: in a 13-map probe no single code reached 80% of any map. Code 0 ran
  from 0% to 40%. The build records `maps_with_dominant_value_ge_0p8` in
  `ingest_stats.json`.
- These maps are low-cardinality, blob-structured rasters and compress very
  well (an 88 KB PNG holds a 9.4 Mpx map).
- Rights: only the authors' label maps (CC BY 4.0) are used. The SAR imagery,
  copyright DLR/ESA/CSA/JAXA, is not downloaded.
