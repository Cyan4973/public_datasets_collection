# noaa_ocm_olc_leica_als60_lidar_agc_user_data_u8

Native **8-bit per-return receiver automatic-gain-control (AGC) codes** of a
**Leica ALS60 Phase II** airborne laser scanner. They are carried in the LAS 1.4
**User Data** byte of two Watershed Sciences (WSI) Oregon projects distributed by
NOAA OCM Digital Coast in the public NODD bucket `noaa-nos-coastal-lidar-pds`:

| Digital Coast ID | project | flown | PDRF | tiles used |
|---|---|---|---|---|
| 8788 | 2011 USFS/EPA Lidar: Blue River (InPort 57800) | Oct-Nov 2011 | 6 (30 B) | 36 of 265 |
| 6311 | 2013 DOGAMI Oregon Lidar: Clackamol (InPort 49935), Delivery_1 + Delivery_2 | May + Jul 2013 | 7 (36 B) | 18 + 18 of 282 + 354 |

One primary series, `als60_agc_user_data_u8`, holds one raw uint8 array per
tile: record byte 17 of every point in the tile's leading whole COPC chunks
(at least 1,250,000 points), in stored order. That gives 72 samples and
91,150,261 values/bytes. Intensity, classification, scan angle, point source
ID, GPS time and RGB are **not** emitted.

## What the byte is (and how sure we are)

- Both project metadata files state the sensor: 8788, *"The LiDAR survey
  utilized a Leica ALS60 Phase II sensor in a Cessna Caravan 208B. The sensors
  operate with Automatic Gain Control (AGC) for intensity correction."*; 6311,
  *"... utilizing a Leica ALS60 mounted in a Cessna Caravan 208B"*. The
  Blue River vendor report PDF has the same AGC sentence (checked). The
  Clackamol report's text could not be extracted with stdlib tools, so the
  AGC wording is **verified for 8788 only**.
- NERC-ARF Leica notes
  (<https://nerc-arf-dan.pml.ac.uk/trac/wiki/Sensors/LeicaLIDAR/MikesNotes?version=21&format=txt>):
  *"The value of the AGC is also measured as an 8 bit value and is recorded
  per pulse as the 'gain control voltage' in the raw files. Typical values are
  110-180."* and *"If there are N (64?) low intensity points in a row, the
  AGC will step up one level. If there are M (32?) overbright points in a row,
  the AGC will step down."*
- NERC-ARF ALS Post Processor procedure
  (<https://nerc-arf-dan.pml.ac.uk/trac/wiki/Processing/ALSPP?format=txt>):
  *"You will need to output the AGC value in the point id field. (in output
  options)"*. The Leica post-processor writes the AGC into a LAS point field
  when asked.
- **No NOAA, WSI or DOGAMI document says "User Data = AGC".** The
  identification is inferred from the sensor documentation above and from the
  field itself. Codes are 137-189 on the selected tiles (8788 STAC
  whole-tile statistics: 137-189 over all 265 tiles; 6311 probes 141-184), about 9-40 distinct codes
  per tile, and a stepped staircase per flightline. The source_field says so
  honestly: *LAS User Data byte (Leica ALSPP AGC gain-control code per WSI
  convention)*.
- The LAS headers do not identify the sensor. NOAA rewrote them (system
  identifier `LAStools (c) by rapidlasso GmbH`, software `lassort (190604)
  commercial` for 8788 and `las2las (version 221128)` for 6311). Sensor
  identity therefore rests on the pinned project keys plus the metadata XML
  checked by `download.sh`, and field identity on the User Data band check.

## Source and pins

- Listing: anonymous S3 ListObjectsV2 on 2026-12-24 (`discover.sh`). 8788 has
  265 `.copc.laz` (11.56 GB). 6311 has 1,547 (158.9 GB): Delivery_1 282,
  Delivery_2 354, Delivery_3 911.
- Each selected key's Content-Length and S3 ETag are pinned in
  `sources.tsv` and re-checked with HEAD by `download.sh` before any range
  GET. It also pins LAS header facts, the chunk-table pointer and first EVLR
  offset, prefix chunk/point/byte counts, and the SHA-256 of the header block
  and of the tail.
- Layout, identical within each project and checked at discover, download,
  build and verify:
  - LAS 1.4 with COPC info VLR, scale 0.01;
  - LASzip 3.4r3 compressor 3 (layered chunked), variable chunks;
  - items POINT14 v3 (8788, PDRF 6) or POINT14 v3 + RGB14 v3 (6311, PDRF 7).
- COPC chunk order in these files is **leaves first** (depth-4/5 octree nodes
  first, not the root). The leading chunks of a tile are therefore a
  full-density, spatially compact part of the tile, not a decimated overview.
- Download: 72 × (prefix + tail) = 653,007,875 + 1,656,820 bytes, plus 2
  metadata XMLs (121,854 bytes). The full objects total 4.82 GB.

## Selection and scope

`scripts/resolve_sources.py` makes a content-blind selection, apart from the
field-identity exclusions in `excluded.tsv`:

1. Keep objects ≥ 15,000,000 bytes. This drops partial edge tiles; 8788 keeps
   244/265, 6311 D1 260/282 and D2 335/354.
2. Key-sort each group and take ranks `floor((2i+1)m/(2n))`: 36 from 8788,
   18 from 6311 Delivery_1 and 18 from Delivery_2.
3. Prefix = the smallest run of leading whole chunks with ≥ 1,250,000 points
   (29-811 chunks, 1,250,034-1,292,212 points per tile).

| group | tiles | values | prefix bytes |
|---|---|---|---|
| 8788 Blue River | 36 | 45,521,558 | 317,449,516 |
| 6311 Delivery_1 | 18 | 22,945,549 | 141,871,654 |
| 6311 Delivery_2 | 18 | 22,683,154 | 193,686,705 |
| total | 72 | 91,150,261 | 653,007,875 |

Taking the leading chunks follows the accepted pattern of
`opentopography_ca21_saltferrum_sfm_point_normal_i8` and the Eaton/LPS
recipes. Whole tiles are 2.4-15.4 M points, and all 72 would mean a 4.8 GB
download. Each prefix is one tile's stored-order stream; prefixes are never
concatenated.

### Exclusions (homogeneity)

- **Other WSI/Leica projects in the bucket are not used**: 1118 (2011 OPRD,
  ALS50-II, codes 120-129), 9754 (Colville, ALS50), 9635 (Leica SPL100, whose
  User Data is a beamlet ID 0-99), and 3DEP/LP360 reprocessed sets (User Data
  0/1 or all zero). Different gain tables or different quantities.
- **6311 Delivery_3 is excluded as a group.** An author survey decoded chunk 0
  of every 10th qualifying 6311 tile (145 tiles). It found whole flightlines
  with **unpopulated User Data** in 11 of 86 Delivery_3 tiles: 0-filled lines
  with point source IDs about 363-474, and in one tile 255-filled lines
  803-807. These lines are interleaved with normally coded lines. None of the
  59 surveyed Delivery_1/2 tiles had them.
- **One Delivery_2 border tile** (45122B4421) carried the same 0-filled lines
  (IDs 469-471). It is replaced by the previous key, 45122B4420.
- `discover.sh` ends with `scripts/probe_user_data.py`, which decodes the
  leading ≥ 50,000 points of every pinned tile. All 72 pass: codes 137-184,
  ≤ 39 distinct.

The probe covers only the first ~4% of each prefix. `download.sh` therefore
**decodes every full prefix** after fetching
(`check_payload.py decode`) and fails if any User Data code falls outside
100..220 or a tile has more than 64 distinct codes. A 0/255-filled
flightline, a 0/1 flag byte or a beamlet ID cannot slip in. If a tile fails
there, the fix is another `EXCLUDE` entry and its replacement key, not
dropping points.

## Conversion

`scripts/build_agc.py` (multiprocess, `JOBS` env):

1. Re-check the pinned header block SHA-256, layout, header facts and the
   chunk-table prefix (chunks, points, bytes) from the local prefix and tail.
2. Decode each leading chunk with `tools/laz/laszip.py`
   `decode_layered_chunk` at its full point count, so every layer decoder
   must consume exactly its layer bytes. Every decoded X/Y/Z must lie inside
   the header bounds.
3. Copy `records[17::rlen]` (User Data) unchanged into
   `samples/<id>/als60_agc_user_data_u8/<sample_id>.bin`.
4. Field and degeneracy checks: all codes 100..220, ≤ 64 distinct, ≥ 3
   distinct, mode < 95 %. Index min/max come from the stored bytes.

`scripts/verify_agc.py` is independent of `agcprefix.py` and of the build's
slicing:

1. Rebuild each tile as a **sparse** file of its true size, with the prefix at
   0 and the tail at `table_offset`.
2. Decode through `laszip.read_header` / `read_chunk_table` /
   `iter_chunks(max_points = prefix_points)`.
3. Extract User Data with `struct('<17xB…x')` and byte-compare.
4. Repeat the band and degeneracy checks, then check the index fields, stray
   files, floors, cap and the manifest `sample_count` / `total_size_bytes`.

## Self-test (author phase)

The self-test ran in `/tmp` on a copy of the recipe with the prefix threshold
patched to 50,000 points. Its input was the 72 real probe prefixes and tails,
4.27 M points in total.

- `check_payload light` and `decode`, `build.sh` and `verify.sh` all passed.
- verify caught a 1-byte sample corruption.
- A flipped byte inside a chunk made build and the download decode check fail
  (the decoder runs off its layer).
- The band check rejected the 0-filled probe tiles and synthetic 0-99 /
  0/1 / 255 inputs.
- Throughput is about 60k points/s per process.

## Strict v2 probe (author phase)

`tools/autocollect/zlsim.py gate` ran on a throwaway manifest pointing at the
72 self-test samples (about 50k values each). Verdict **STRONG**:

- best_bf 5.91 (top op `zl.delta_int`), production gap +0.04 %, mode share
  0.47;
- nearest family `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8` (down_proj) at
  fdist 0.417, with d_bf 0.008 and c_top3 0.065. It is close in compression
  behaviour, and **only the feature distance separates them**. Next: SLOSH
  inundation-bin u8 at 0.466.
- None of the other low-cardinality per-point lidar u8/i8 families
  (classification, return number, scan angle) is among the 10 nearest.
- No sibling clones and no fill warnings.

## Strict v2 gate (build phase, full samples, authoritative)

`zlsim.py gate` on the realized 72 samples (91,150,261 values) gives verdict
**OK** (not redundant, not STRONG):

- best_bf 6.45 (top op `zl.delta_int`), production geomean 6.32 (gap
  -2.04 %), mode share 0.39;
- nearest family is again `hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8`
  (down_proj) at fdist 0.370, d_bf 0.096, c_top3 0.096. Strict v2 needs
  fdist < 0.15 AND d_bf < 0.05 to call a match, so it fails both. Next are the
  tr_ood copy of the same scales (0.376), SLOSH inundation-bin u8 (0.473),
  gpt-oss gate_up scales (0.476) and Voyager PWS 4-bit codes (0.479);
- no lidar classification, return-number or scan-angle family among the
  nearest; no sibling clones, fill or interleave warnings.

With the full samples the feature distance fell from 0.417 to 0.370, below the
STRONG threshold, so the probe-phase STRONG verdict does not hold.

## Caveats

- The semantics are inferred (see above). The byte could be called "Leica
  per-pulse AGC as written by WSI's ALSPP export", but no delivery document
  names it.
- COPC order is spatial (octree nodes), not acquisition order. Flightlines
  interleave inside a node, so neighbouring codes change about 30-40 % of the
  time. Conditional entropy is still much lower than H0 (probe H0 2-3.7
  bits, xz 4.5-10×).
- 8788 and 6311 sit at slightly different operating points: 8788 mostly
  137-160, 6311 141-184 on the probes. This is the same sensor model, code
  lattice and processing house, so it is treated as one regime.
