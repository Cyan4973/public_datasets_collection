# CCRS MODIS/Terra snow grain size int16 development

## Outcome

Accepted `ccrs_modis_canada_snow_grain_size_1km_um_i16` from the Canada Centre for Remote Sensing (CCRS, Natural Resources Canada) MODIS albedo product suite, published on the Registry of Open Data on AWS.

This is the first snow grain size family in the corpus, locally or downstream. The existing snow families measure other quantities:
- SNODAS snow water equivalent i16;
- SNOTEL pillow SWE i16;
- DWD station snow depth u8;
- SnowMicroPen penetration force i16;
- the MOD10A2 snow chronology bitfield u8.

The CCRS source has not been used before. Strict v2 measures the family as STRONG.

## Source and rights

- Source: anonymous S3 bucket `s3://ccrs-modis-albedo` (ca-central-1), objects `<YYYY>/Terra_MODIS_Snow_GrainSize_1.0km_YYYYMMDD.tif`, CCRS processing v1.2.x.
- Pin: 18 keys with S3 multipart ETag, size and LastModified in `sources.tsv`. All 18 objects were written in one processing batch, 2025-12-04 to 2025-12-06. `download.sh` re-lists every year prefix and fails if any pinned object changed. It then recomputes the multipart ETag over each whole file.
- Download: 275,853,186 bytes (18 COGs, 12.5–19.0 MB each).
- License: CC BY 4.0.
  - The AWS Open Data Registry entry `ccrsmodisalbedo.yaml` is ManagedBy CCRS/CCMEO, NRCan. It states "License: Creative Commons Licence. Creative Commons BY 4.0" and lists `arn:aws:s3:::ccrs-modis-albedo` under Resources.
  - Corroboration: the Government of Canada Open Government Portal record "MODIS Surface Albedo" (NRCan, id 28b6d950-a92b-427a-8f20-7adc1415c5dd) is under the Open Government Licence – Canada and links to the AWS registry entry.
- Attribution: Trishchenko, A. P. 2025.

## Shape and conversion

- **Natural record:** one 10-day composite GeoTIFF; each sample is its full-resolution IFD 0.
- **Raster format:** IFD 0 is 5700x4800, SampleFormat 2 int16, ZSTD (50000), Predictor 2, 512x512 tiles (120 tiles).
- **Decoder:** pure stdlib. It ZSTD-decompresses each tile with `compression.zstd` and undoes Predictor 2 per tile row as a running sum mod 2^16 read as two's complement. It then crops the right and bottom edge-tile padding and writes the 4800x5700 grid row-major (north row first) as little-endian int16.
- **No alterations:** no rescaling, remapping, masking or reprojection.
- **Missing values:**
  - The file has no GDAL_NODATA tag. 0 is the no-value code, merging no snow, water, outside the domain and no retrieval; this meaning is inferred from the data.
  - 0 is kept in place, and its share is recorded per sample in the index.
  - Negative values or values above 2600 would be fatal; none occur.
  - A file with a zero share of 0.80 or more would be dropped; none were.
- **Selection:**
  - Composites starting Mar 11 and Apr 1.
  - Years 2001, 2004, …, 2022 plus 2024.
  - 2000 is excluded because Terra data start in late Feb 2000; 2025 is excluded because it was a later batch with a different key layout.
  - Spring only, because polar night in Dec/Jan leaves most of the domain without retrievals.

## Accepted output

- Primary series: `snow_grain_size_um_i16` (int16, little-endian, native_numeric)
- Samples: 18 (none dropped)
- Values per sample: 27,360,000 (4800 x 5700)
- Bytes per sample: 54,720,000
- Primary values: 492,480,000
- Primary bytes: 984,960,000
- Zero share per file: 0.3820 (2019-03-11) to 0.4857 (2010-04-01)
- Smallest non-zero value per file: 51–84 µm; no values at all in 1–50 µm
- Largest value per file: 2142–2499 µm
- Most frequent non-zero value per file: 299–449 µm
- Non-zero percentiles across files: P1 174–252, P50 373–483, P99 1114–1604 µm
- Distinct values per file: 2,013–2,416
- Share of non-zero values above 255: 90.8–98.8%, so the high byte is used (12 bits)
- Mean per file: 237.4–326.4 µm
- Strict v2: STRONG.
  - Nearest family: `tr_train:sentinel2_l2a_reflectance_u16`, at fdist 0.465, d_bf 0.28 and c_top3 0.19.
  - Own best ratio 6.24 (`zl.sparse_num`), gap_pct -2.72.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` passes with no warnings: values 492,480,000, bytes 984,960,000, median 27,360,000.
- **Reproducibility:** I ran `verify.sh` myself and it exited 0. The verifier's independent decode (separate TIFF walker, ZstdDecompressor frame loop, unsigned predictor undo) is byte-identical to every sample. Each file matches its embedded exact GDAL min/max/mean/stddev to within 1e-6. `build.sh` reads only local files and requires the downloaded plan to be identical to `sources.tsv`. The download log shows 18 size + multipart-ETag + IFD checks.
- **Bytes:** my own stdlib scan of all 18 samples reproduces every figure above.
  - Even values are exactly 0.500 and multiples of 4 exactly 0.250 of non-zero values, so there is no hidden lattice.
  - Neighbouring non-zero pixels differ by 3–4.6 µm on average, a smooth geophysical field.
  - The top-left 200x200 block is fully populated real data.
  - No near-duplicates: same-year Mar 11 / Apr 1 pairs share only 0.27–0.42% identical non-zero pixels.
- **Spatial decode:** with my own reader, the producer's IFD-1 overview is within ±1 of the 2x2 IFD-0 block average for 82–87% of sampled points (mean abs diff 4.4–5.7, against 13.5–16.9 for nearest-neighbour). Differences across tile seams equal those inside tiles (3.4–3.8 µm).
- **Rights:** I read the captured registry YAML and the live registry page (CC BY 4.0, covering the bucket ARN) and the open.canada.ca record (OGL-Canada, linking to the registry). There are no credentials in any script.
- **Novelty:** `novelty.py --url` crashes on a corpus entry ("Invalid IPv6 URL", a tool bug), so I did the URL check by grep over `datasets/`, `attempts/`, `reports/`, `staging/` and the downstream transformer tree: no CCRS bucket anywhere else.
  - The term search only hits the unrelated `tno_bro_geotop` lithology i8 recipe.
  - Type, instrument and archive overlap are all 0.
- **Repair check:** the documentation now matches the bytes. The scout's stale probe claims ('~5–2500 µm', '5–30 µm fine-grain cluster') are gone.

## Open points

- The meaning of the 0 code is inferred from the data, not documented by CCRS. It is kept in place.
- The pinned ETags will fail loudly once CCRS reprocesses v1.2.x (the update cadence is semi-annual). That needs a reviewed re-discover, not a silent refresh.
- Fix the `novelty.py --url` crash ("Invalid IPv6 URL", raised by a corpus entry) separately from this recipe.
