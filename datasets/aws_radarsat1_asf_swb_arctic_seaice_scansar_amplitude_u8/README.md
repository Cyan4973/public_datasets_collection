# RADARSAT-1 ScanSAR Wide B Arctic pack-ice amplitude (ASF Level-1 GRF, HH, uint8)

Eight complete RADARSAT-1 (Canadian Space Agency, 1995–2013) **ScanSAR Wide B**
C-band HH Level-1 ground-range (GRF) scenes of the Arctic Ocean pack ice. The
Alaska Satellite Facility (ASF) processed them in the RGPS era, and Natural
Resources Canada redistributes them as Cloud-Optimized GeoTIFFs in the AWS Open
Data bucket `radarsat-r1-l1-cog`. Each sample is the full-resolution
11000 × 11000 canvas of one scene (50 m pixel and line spacing, about
512 km × 460 km of swath) as the native 8-bit amplitude DN, with the zero
no-data border kept as stored.

The values are the **uncalibrated ASF product DN (detected amplitude)**, not
sigma0. The COG metadata does not document the ASF 8-bit scaling.

## Source and license

- Bucket: `s3://radarsat-r1-l1-cog` (ca-central-1, not requester-pays), read
  anonymously over `https://radarsat-r1-l1-cog.s3.amazonaws.com/<key>`.
- License: **Open Government Licence – Canada**. The AWS Open Data Registry
  entry (<https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/radarsat-1.yaml>,
  ManagedBy Natural Resources Canada, resource `arn:aws:s3:::radarsat-r1-l1-cog`)
  states `License: [Open Government License (OGL)](https://open.canada.ca/en/open-government-licence-canada)`.
  The licence page says: "You are free to: Copy, modify, publish, translate,
  adapt, distribute or otherwise use the Information in any medium, mode or
  format for any lawful purpose." The condition is attribution.
- Attribution: *Contains information licensed under the Open Government
  Licence – Canada.* RADARSAT-1 data © Canadian Space Agency; Level-1
  processing by the Alaska Satellite Facility; distribution by Natural
  Resources Canada (NRCan).
- `download.sh` fetches both documents, phrase-checks them
  (`scripts/rights_check.py`) before any raster transfer, and records sha256
  receipts. `build.sh` re-checks those receipts.

## Selection (`scripts/discover.py` → `sources.tsv`)

The selection uses metadata only: ListObjectsV2 pages, HEAD requests (each
object carries `x-amz-meta-*` scene fields) and a 64 KiB header range GET for
each chosen scene. The rule is mechanical. For each target month
(1998-10, 1999-01, 2000-04, 2001-07, 2002-10, 2004-01, 2006-04, 2007-07; two
per season):

1. List `<yyyy>/<m>/RS1_` and keep only ASF-named
   `RS1_<orbit>_SWB_F<frame>_<yyyymmdd>_<hhmmss>_HH_GRF.tif` keys. The other
   beams (ST, FN, EL, SNA/SNB, SWA), the `R1_*` naming (other processors) and
   non-HH products are excluded by construction. Keep frames 185–262 only. A
   full HEAD census of 1998-10 (485 scenes, all descending) put every scene
   centred north of 76.5 N in frames 190–258.
2. HEAD every kept key and require: sensor `RADARSAT-1`, position `SCWB`,
   beam `ScanSAR Wide B …`, polarization `HH`, product type `GRF`,
   11000 × 11000 lines/pixels, and a footprint whose four corners and centre
   all lie in the **Pacific-side Arctic Ocean sector**: lat ≥ 76.5 N and
   (lon ≥ 160 E or lon ≤ 125 W). This sector covers the Canada Basin, the
   Chukchi Borderland, the northern East Siberian Sea and the Makarov Basin.
   It holds no land north of 76.5 N: Prince Patrick Island and Borden Island
   lie east of 125 W, and the De Long Islands lie west of 160 E. Alaska, the
   Canadian Archipelago, Greenland, Svalbard and the Russian archipelagos are
   therefore out.
3. Rank the candidates by |day − 15|, then by higher centre latitude, then by
   key. Take the first one whose COG header passes `rs1_cog.scene_info` (ASF
   facility, RSAT-1, 50 m pixel and line spacing, `RSAT-1-C - -HH`, uint8,
   LZW, predictor 1, 512 px tiles, IFD0 at full resolution, overviews strictly
   smaller) and whose four **canvas** GCP corners (wider than the footprint)
   are also all in the sector. In 2004-01 the first-ranked scene failed this
   canvas check and the next one was taken.

| scene_id | date | centre (lon, lat) | object bytes | candidates in sector |
|---|---|---|---|---|
| rs1_19981015_184919_o15381_f238 | 1998-10-15 | −153.54, 83.34 | 104,664,464 | 37 |
| rs1_19990115_172604_o16695_f246 | 1999-01-15 | −145.02, 80.72 | 106,297,120 | 41 |
| rs1_20000409_184129_o23127_f246 | 2000-04-09 | −164.01, 80.69 | 104,439,677 | 12 |
| rs1_20010714_193441_o29716_f236 | 2001-07-14 | −160.61, 83.92 | 87,677,907 | 41 |
| rs1_20021015_183639_o36261_f248 | 2002-10-15 | −165.06, 80.00 | 106,395,779 | 43 |
| rs1_20040115_194554_o42793_f236 | 2004-01-15 | −163.68, 83.92 | 103,629,535 | 92 |
| rs1_20060415_185852_o54526_f238 | 2006-04-15 | −156.92, 83.33 | 100,385,055 | 80 |
| rs1_20070715_185832_o61043_f238 | 2007-07-15 | −156.99, 83.32 | 83,881,038 | 95 |

`sources.tsv` pins, for each object: the key, size, S3 ETag, LastModified, the
sha256 of the first 64 KiB, orbit, frame, date and time, scene centre, the
canvas GCP latitude range and the IFD0 tile byte span. The download totals
797,370,575 bytes.

Scope note: each natural record is 121,000,000 bytes, so the 1 GB primary cap
allows 8 whole scenes. Scenes are not tiled or sub-sampled, so the sample
count stays at 8 even though the archive holds tens of thousands of SWB
scenes.

## Download

`download.sh` uses curl only, resumable (`-C -`, stall-based
`--speed-limit/--speed-time`, no `--max-time`). It fetches whole objects so
that the S3 ETag can be checked: a plain MD5 for the single-part upload
(1998-10), md5-of-8-MiB-part-md5s for the others. The overviews are about 24%
of each file. A file is accepted only if all of these pass:

- exact size
- the recomputed S3 ETag matches the pin
- the sha256 of the header (first 64 KiB) matches the pin
- the full COG structure check passes, with the IFD0 tile span equal to the
  pin

## Conversion

- Only IFD0 (full resolution, 11000 × 11000) is decoded. The five overview
  IFDs (5500 … 343 px) are ignored.
- Each tile's GDAL block leader (uint32 byte count) and trailer (last 4 bytes
  repeated) are checked.
- Each tile is decoded with TIFF-LZW: MSB-first codes, 9→12 bits with TIFF
  early change, ClearCode 256, EOI 257. Tiles with `TileByteCounts = 0`
  decode to zeros. Empty border tiles are actually stored as roughly
  876-byte LZW streams of zeros.
- Tiles are assembled row-major and the 512 px tile padding is cropped (22 × 22
  tiles cover 11264 px). The output is 121,000,000 uint8 values per scene, in
  stored order: image line (along track) by image pixel (across track), in
  radar ground-range geometry, not geocoded.
- No calibration, scaling, resampling, despeckling or masking is applied.
- Output: `samples/<id>/swb_hh_amplitude_dn_u8/<scene_id>.bin`. The index
  `index/<id>/samples.jsonl` has one row per scene with shape, source key,
  ETag, sha256, GCP corners, CEOS incidence angle and heading, and the
  histogram statistics.

`scripts/rs1_cog.py selftest` runs first in download.sh and build.sh. It
round-trips both decoders byte-exactly against an independent libtiff-style
encoder. The inputs cover:

- KwKwK
- streams that end right at the 511/1023/2047 width switches and at the
  4094 ClearCode
- forced ClearCodes and all-zero tiles
- SAR-like speckle
- synthetic GDAL COGs with overviews, sparse tiles, leaders and trailers

It also checks the rejections: 16-bit samples, predictor 2, VV, 100 m
spacing, non-ASF facility, BigTIFF, big-endian, corrupt leader, truncation.
At authoring time, four real tiles of
`2005/1/RS1_47983_SWB_F244_20050112_232025_HH_GRF.tif` decoded identically
with both decoders (about 0.07 s per 512 × 512 tile).

## Missing values

No `GDAL_NODATA` is declared. Value 0 is the no-data canvas border around the
skewed swath, kept in place. On the probe scene this border is about 25% of
the tiles. True 0 DN inside the swath cannot be told apart from the border and
is kept as stored. `build.sh` and `verify.sh` share these per-scene bounds:

- zero fraction 0.02–0.60, and at least 50 M nonzero pixels
- at least 64 distinct nonzero DN
- DN 255 at most 2% of nonzero pixels
- at most 1% zeros inside the central 50% × 50% box (catches missing swath
  data)
- roughness (mean |horizontal neighbour difference| / std, nonzero pairs,
  every 16th row) at most 1.3, which catches decode garbage

## Realized output (build of 2026-12-25)

8 samples × 121,000,000 bytes = 968,000,000 bytes. All bounds hold with wide
margins:

| scene_id | zero frac | nonzero DN | distinct | mean | std | entropy (bits) | roughness |
|---|---|---|---|---|---|---|---|
| rs1_19981015_184919_o15381_f238 | 0.2862 | 4..240 | 226 | 58.52 | 15.62 | 5.10 | 0.654 |
| rs1_19990115_172604_o16695_f246 | 0.2869 | 5..255 | 238 | 54.35 | 18.23 | 5.25 | 0.542 |
| rs1_20000409_184129_o23127_f246 | 0.2867 | 6..239 | 206 | 52.44 | 15.96 | 5.13 | 0.598 |
| rs1_20010714_193441_o29716_f236 | 0.2890 | 4..203 | 168 | 32.72 | 10.33 | 4.64 | 0.572 |
| rs1_20021015_183639_o36261_f248 | 0.2860 | 5..253 | 226 | 51.46 | 16.56 | 5.17 | 0.577 |
| rs1_20040115_194554_o42793_f236 | 0.2883 | 5..226 | 202 | 49.42 | 14.94 | 5.06 | 0.612 |
| rs1_20060415_185852_o54526_f238 | 0.2875 | 6..217 | 197 | 49.21 | 15.09 | 5.06 | 0.579 |
| rs1_20070715_185832_o61043_f238 | 0.2874 | 5..205 | 148 | 33.27 | 9.22 | 4.54 | 0.624 |

- The central 50% × 50% box has no zeros in any scene.
- DN 255 appears 4 times in total, all in 1999-01.
- About 1,355 of the 11,000 canvas lines per scene are all zero (the skewed
  ScanSAR swath inside the square canvas).
- The two July scenes (melt season) are visibly darker and lower in contrast
  (mean about 33, std 9–10).

## Verification

`verify.sh` re-decodes every COG with `scripts/rs1_independent.py`. That
decoder shares no code with `rs1_cog.py`: it uses a different IFD scan, an
absolute-bit-position code reader and an explicit next-code counter. It
byte-compares the result with each sample. It then recomputes the histogram
(per-value `bytes.count`), the central-box zeros and the roughness (on rows
offset by 8) and checks them against the index and the bounds. Finally it
checks the source receipts, the index schema and the manifest totals.

## Homogeneity and caveats

- One sensor, beam mode (SWB), polarisation (HH), processor (ASF, VERS6.0),
  product (GRF, 50 m, 8-bit) and target regime (Arctic Ocean pack ice, with
  no land in any canvas). Season varies on purpose: winter consolidated ice
  (January), spring (April), summer melt with low contrast (July) and autumn
  freeze-up (October).
- The 8-bit scaling is ASF's product scaling. Calibration to sigma0 would need
  the CEOS leader files, which are not in the bucket.
- Two scenes (2006-04, 2007-07) share orbit frame 238 and nearly the same
  centre. They cover the same area a year and a season apart, so the ice
  differs.
- Breadth risk: speckled 8-bit SAR amplitude may sit near other 8-bit SAR
  and grayscale families, such as the Umbra GEC and the Magellan FMIDR. The
  sea-ice texture and the large zero border may or may not separate it.
