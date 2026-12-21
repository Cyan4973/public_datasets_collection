# Copernicus DEM GLO-30 Public: editing mask (EDM) codes, uint8

Native uint8 **Editing Mask (EDM)** codes from the Copernicus DEM GLO-30
Public (COP-DEM_GLO-30-DGED, derived from the TanDEM-X WorldDEM, 1 arcsec
grid). For every pixel the EDM records the last terrain or hydro editing
operation that was applied to the InSAR surface height. Each sample is one
whole 1x1-degree tile: the full-resolution IFD 0 of the AWS COG
`AUXFILES/<tile>_EDM.tif`, decoded and emitted unchanged as a row-major raw
uint8 raster.

Code table, from the Copernicus DEM Product Handbook v5.0 (GEO.2018-1988-2,
2022-11-29), Table 6 "Edit Data Mask Pixel Values". This matches the Earth
Engine catalog table. Build and verify reject any other value.

| code | meaning | code | meaning |
|---|---|---|---|
| 0 | void (no data) | 7 | flattened pixels |
| 1 | not edited | 8 | ocean pixels |
| 2 | infill of external elevation data | 9 | lake pixels |
| 3 | interpolated pixels | 10 | river pixels |
| 4 | smoothed pixels | 11 | shoreline pixels |
| 5 | airport editing | 12 | morphed pixels (series of pixels manually set) |
| 6 | raised negative elevation pixels | 13 | shifted pixels |

The handbook (section 1.2.5) says the 8-bit layers are derived from the
edited WorldDEM auxiliary data "by applying a majority value resampling".
The EDM is the only layer collected. FLM, WBM, HEM and the DEM heights are
neither downloaded nor emitted.

## Source and licence

- Bucket: `s3://copernicus-dem-30m/` (AWS Open Data / ASDI, eu-central-1,
  managed by Sinergise). It is read over anonymous HTTPS at
  `https://copernicus-dem-30m.s3.amazonaws.com/` and is not requester-pays.
  It is the COG conversion of the Copernicus DEM 2021 release. Objects are
  LastModified 2022-05-09.
- Licence: "Licence for Copernicus DEM instance COP-DEM-GLO-30-F Global 30m
  Full, Free & Open". The file is `INFO/eula_F.pdf` in every tile folder, for
  example
  https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N45_00_E006_00_DEM/INFO/eula_F.pdf
  (117,522 bytes, MD5 `cbe4c15f0b316b4ba78addc2eee88022`). `download.sh`
  fetches it next to the data.
  - Art. 3: "The rights granted under this Licence are worldwide and without
    limitation in time."
  - Art. 4: "The Licensor grants to the User the following non-exclusive
    rights of use regarding the Copernicus WorldDEM-30: (a) reproduction;
    (b) distribution; (c) communication to the General Public; (d)
    adaptation, modification and combination with other data and
    information."
  - Art. 5: "The use rights granted under this licence are free of charge to
    the User."
  - The AWS registry entry (`awslabs/open-data-registry`,
    `datasets/copernicus-dem.yaml`) says GLO-30 Public is "available on a
    free basis for the general public under the terms and conditions of the
    Licence".

### Required notices (Art. 6, verbatim)

This recipe decodes and re-encodes the data (GeoTIFF to raw arrays), so the
Art. 6(b) notice for adapted or modified data applies:

> produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus
> Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European
> Union and ESA; all rights reserved

Art. 6(c) requires this sentence in any licence or notice that covers
redistribution:

> The organisations in charge of the Copernicus programme by law or by
> delegation do not incur any liability for any use of the Copernicus
> WorldDEM-30

Art. 6(d) also says not to imply endorsement by the Provider, the Licensor or
the Copernicus programme. Under Art. 6(e), subsequent users must be bound by
the same obligations.

## Selection (deterministic, tile level)

`discover.sh` was run once, at authoring time. It documents how
`sources.tsv` was produced:

1. Walk `tileList.txt` with a fixed stride of 50. The file is pinned:
   1,110,900 bytes, ETag `637fe75ddf7615ba853dd83caf05cd82`, 26,450 tiles,
   sorted N00..N89 then S01..S90. The walk takes lines 1, 51, 101, ..., which
   gives 529 candidates.
2. For each candidate, read the COG header and the smallest overview
   (450 rows) with one range GET, decode that overview, and record its code
   shares.
3. Keep a candidate if, in the overview:
   - the most frequent code covers at most 0.75;
   - there are at least 4 distinct codes;
   - every value is in 0..13.

   26 of the 529 candidates pass.
4. The rule takes at most 30 tiles, at evenly spaced ranks. Only 26 pass, so
   all 26 are taken.

Why the screen is needed: across the 529 candidates, the EDM is
overwhelmingly code 1 (not edited). 129 of 177 tiles in a first stride-150
pass had one code covering at least 95% of the overview. Inland tiles are
almost pure code 1, and mostly-sea tiles are almost pure code 8. Such tiles
are near-constant fill, so the screen drops them.

Because of the screen, the selection is dominated by coastlines:

- 24 of the 26 tiles have top-2 overview codes 1/8 (land not edited / ocean).
  Their minor codes are 2 (infill), 4 (smoothed), 9 (lake), 10 (river),
  11 (shoreline) and 5 (airport).
- N27E092 (Bhutan Himalaya) has top-2 codes 1/2 (infill of external elevation
  data in radar-shadow terrain).
- N36E052 (Iranian Caspian shore) has top-2 codes 1/9: the Caspian Sea is
  coded as a lake.

The tiles span 14S-83N, plus the 65S and 69S Antarctic coast. The full
list, with the overview screen values, is in `sources.tsv`.

On the authoring probe tile N45E006 (French Alps, not selected), the overview
over-estimated the dominant share: 0.857 against 0.825 at full resolution.
Build and verify re-check the full-resolution share against a hard 0.80
limit.

| width x height | tiles | latitude band (readme.html) |
|---|---|---|
| 3600 x 3600 | 12 | 0-50 deg |
| 2400 x 3600 | 1 | 50-60 deg |
| 1800 x 3600 | 9 | 60-70 deg |
| 1200 x 3600 | 3 | 70-80 deg |
| 720 x 3600 | 1 | 80-85 deg |

All tiles share the same layer and code semantics. Only the longitude
spacing changes with the latitude band. The width and height of each sample
are recorded in `samples.jsonl`.

Totals: 26 samples, 238,032,000 values / bytes. Values per sample run from
2,592,000 to 12,960,000 (median 7,560,000). The download is 7,878,173 bytes:
6,649,751 for the EDM COGs, plus `tileList.txt` and `eula_F.pdf`.

## Scripts

- `download.sh` downloads `tileList.txt` and checks its size and MD5, then
  checks that every pinned tile is still listed. It downloads `eula_F.pdf`
  and checks its size, MD5 and the `%PDF` magic. It then downloads the 26
  EDM COGs:
  - Transfers are resumable: `curl -fL -C - --retry 10 --speed-limit 1024
    --speed-time 120` into `.part` files, with no `--max-time`.
  - Each file must match its exact size and its MD5, which equals the
    single-part S3 ETag pinned at authoring time.
  - Each file must pass `edm_cog.py check`: a full layout check and a full
    decode, with every pixel in 0..13.
  - SHA-256 values are recorded in `downloads/<id>/download_plan.tsv`.
    `sources.tsv` pins MD5 instead of SHA-256, because the ETags come from
    the listing without a full download at authoring time. The MD5 is
    re-checked by download, build and verify.
- `build.sh` runs the self-test, then decodes IFD 0 of every tile. It writes
  `samples/<id>/edm_code_u8/<tile>.bin`, `index/<id>/samples.jsonl` (with
  shape, width, height, dominant code and share, distinct codes, min/max,
  source MD5 and sample SHA-256) and `filtered/<id>/ingest_stats.json`
  (per-tile and aggregate code histograms).
- `verify.sh` runs the self-test again, then for each tile:
  - re-checks the size and MD5 of the source;
  - re-decodes with the primary decoder and requires byte equality;
  - re-decodes every 1024x1024 tile with an independent decoder (hand IFD
    walk, streaming inflate, plain-loop predictor over the padded row, then
    crop);
  - re-applies the code, dominance and distinct-code policy;
  - checks the index fields, duplicates and the manifest totals.
- `scripts/edm_cog.py` holds the pure-stdlib decoder, the build, verify and
  probe code, and the self-test. The self-test builds synthetic GDAL-style
  COGs (ghost header, block leaders and trailers, edge tiles whose padding is
  filled with noise, an overview IFD) and covers four shapes. It also checks
  that a corrupt leader, a wrong compression, a wrong predictor, truncation,
  a missing ghost header, out-of-table codes, dominance at the limit and
  too few codes are all rejected.
- `discover.sh` is the authoring-time selection described above. Build and
  verify never run it.

## Caveats

- The data is categorical: the codes are nominal, not magnitudes. They are
  the producer's native stored values, not a local remap.
- The selection is mostly coastline tiles (a land/ocean split with thin
  editing features), because the screen excludes near-constant tiles. That
  is a property of the EDM, and it is stated rather than hidden.
- Some countries' GLO-30 tiles are not publicly released. Only tiles listed
  in `tileList.txt` are used.
