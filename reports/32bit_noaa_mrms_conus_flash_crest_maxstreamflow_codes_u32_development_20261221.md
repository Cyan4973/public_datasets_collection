# NOAA MRMS FLASH CREST maximum-streamflow uint32 development

## Outcome

Accepted `noaa_mrms_conus_flash_crest_maxstreamflow_codes_u32`. It holds nine complete CONUS fields of the operational NOAA MRMS FLASH product `FLASH_CREST_MAXSTREAMFLOW_00.00`, stored as the native 24-bit GRIB2 codes in little-endian uint32.

This family is distinct from the two accepted MRMS recipes, `noaa_mrms_conus_echotop18_codes_u16` (radar echo-top height) and `noaa_mrms_conus_precipflag_codes_u8` (precipitation type). It is also distinct from the accepted NWM streamflow family `noaa_nwm_v3_retro_chrtout_streamflow_i32`, which stores hourly reach-vector streamflow in feature-id order.

This recipe stores a 1-km gridded distributed-hydrologic-model (CREST/EF5) per-cell *peak* simulated flow over a 12.5-hour window around each issuance. Each field has:
- a static out-of-domain fill footprint;
- a zero-flow base state;
- a river-network heavy tail on a 0.1 m³/s lattice.

Novelty is labelled `new_source`, because model-simulated streamflow already exists at 32 bits through NWM.

## Source and rights

- Source: NOAA NODD bucket `s3://noaa-mrms-pds`, prefix `CONUS/FLASH_CREST_MAXSTREAMFLOW_00.00/<yyyymmdd>/`, one object every 10 minutes since 2020-10-14.
- Objects: 9, pinned in `scripts/plan.tsv` by key, size and MD5 (the single-part S3 ETag). SHA-256 is recorded at download time in `objects/SHA256SUMS` and in the index.
- Compressed bytes: 42,146,969. Objects range from 4,139,505 bytes (2025-01-21) to 4,971,119 bytes (2022-07-28).
- Product identity: NSSL MRMS GRIB2 user table v12.2 row `209,12,1,FLASH_CREST_MAXSTREAMFLOW,10-min,m^3/s,-9999,...`.
- License: the AWS Open Data Registry entry `noaa-mrms-pds.yaml` says "NOAA data disseminated through NODD are open to the public and can be used as desired", asks for attribution, and forbids implied endorsement. It applies to the bucket that holds these objects. This is the same basis as the two accepted MRMS recipes.

## Shape and conversion

Each natural record is one gzip-compressed GRIB2 message, which is one complete 7000 × 3500 (0.01°) CONUS analysis field at one issuance. The recipe takes the 12:00:00 UTC issuance on nine days:

- flood events: 2021-09-02 (Ida remnants), 2022-07-28 (eastern Kentucky), 2023-01-09 (California atmospheric river), 2024-09-27 (Helene), 2025-04-06 (Ohio/Mississippi Valley), 2025-07-04 (Texas Hill Country);
- low-flow or routine days: 2022-10-20, 2024-06-15, 2025-01-21.

Decoding steps:
1. Gunzip the object and walk GRIB2 sections 1-8.
2. Assert the pinned layout: discipline 209, category 12, number 1, template 5.41, R=-999900, E=0, D=2, nbits 24, npts 24,500,000, bitmap 255, grid corners, and IHDR 7000×3500 8-bit RGB. Any deviation is fatal.
3. Check PNG chunk CRCs, zlib-inflate, and undo filters 0-4 with bpp 3.
4. Read each pixel as a big-endian 24-bit code X and write it as a little-endian uint32.

The codes are not rescaled, not converted to float and not remapped. Physical value = (X − 999900)/100 m³/s. Code 0 is the -9999 out-of-domain fill, kept as stored, and code 999900 is 0 m³/s.

## Accepted output

- Primary samples: 9
- Values per sample: 24,500,000 (row-major 3500 × 7000, north to south and west to east)
- Primary values: 220,500,000
- Primary bytes: 882,000,000
- Fill (code 0): exactly 15,684,594 cells (64.02%) in every field
- Zero flow (code 999900): 21.8-23.3%
- Flowing cells per field: 3,112,132-3,480,818
- Distinct codes per field: 12,097-21,412
- Field maxima: 1,949,220 (9,493 m³/s, 2022-10-20) to 10,850,830 (98,509 m³/s, 2025-04-06). The latter is uncalibrated model output, disclosed and not clipped.
- Codes off the 10-code lattice: 0. Codes in (0, 999900): 0.
- Largest single-value share: 0.640
- Strict v2: **STRONG**. Nearest family is `noaa_nwm_v3_retro_chrtout_streamflow_i32`, at fdist 0.905 with d_bf 0.78 (best ratio 16.7 here vs 7.6 there). Top op is `zl.divide_by_gcd`, production gap is +0.29%, and there are no redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** my own `verify.sh` run exited 0. It re-derives all 9 fields byte for byte from the downloads with an independent section walker and a naive PNG unfilter. It also checks MD5 and SHA-256, the index, semantic bounds, fill-mask agreement and manifest totals.
- **Build is local-only:** no network calls in `build.sh`, `verify.sh` or either Python script. Downloaded object bytes (42,146,969) match the manifest and the pinned plan.
- **Width and lattice** (stdlib inspection of all 9 samples): byte 3 is always 0, and maxima need 21-24 bits, so this is 24-bit native and not hollow. Flowing values all sit on the 10-code lattice.
- **Flow distribution:** p50 is 0.2 m³/s and p99.99 runs from 8.8k to 76k m³/s.
- **Geography confirms orientation and authenticity:**
  - Maxima fall on the Mississippi below the Ohio confluence (36.95N 89.1W), on the lower Mississippi/Atchafalaya (29.6-29.96N 91.2W) and on the Mississippi in Arkansas.
  - Helene's maximum is on the Congaree, SC (34.0N 81.07W).
  - Atlantic, Gulf, Pacific and Canada probes are fill.
- **Not near-duplicates:** 75-85% of in-domain cells are equal between days, but 36-55% of flowing cells change.
- **License:** I re-read the NODD yaml live, and confirmed the GRIB2 table row live.
- **Novelty:** term search and a manual grep of manifests, registry, ledger, audit and downstream found no MRMS FLASH product. `novelty.py --url` crashes with a tool-side ValueError for any URL, which is not a recipe defect.
- **Sample count:** 9 is cap-bound (98 MB natural records against the 1 GB cap). It is accepted on the EchoTop u16 precedent (16 × 49 MB).

Documentation slips, not blocking, to fix on the next touch of the recipe:
1. README and manifest list "Mexico" among out-of-domain areas, but about 47% of interior northern Mexico (20-28N, 106-99W) is in-domain.
2. A `discover.sh` comment mentions a SHA-256 column in `plan.tsv` that does not exist. The plan has label, key, size and md5 only.
