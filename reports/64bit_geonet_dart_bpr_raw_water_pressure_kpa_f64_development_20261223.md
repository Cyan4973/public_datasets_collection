# GeoNet DART raw bottom-pressure float64 development

## Outcome

`geonet_dart_bpr_raw_water_pressure_kpa_f64` is accepted. It is the raw 15 s seafloor bottom-pressure series of the GeoNet / Earth Sciences NZ DART 4G tsunameter network, as published in the tilde v1 time-series tree. Samples are the decoded `value` column (kPa) stored as native little-endian float64.

The family is new content in a modality the corpus already has:
- **`ooi_rca_axial_botpt_nano_bottom_pressure_f64`** covers seafloor bottom pressure at 64 bits: one cabled Paroscientific Nano-Resolution sensor at Axial Seamount, 20 Hz, psia.
- **`ndbc_dart_bpr_water_column_height_mm_i32`** covers DART water-column height at 32 bits, including NZ partner DARTs 5401000-5401005 for 2024-2025, as 15-minute int32 mm.

This recipe differs from both in archive, product (calibrated raw kPa, not derived height), cadence (15 s), network (12 NZ stations), depth range and value lattice. Strict v2 confirms the separation with a STRONG verdict.

## Source and rights

- **Source:** AWS Open Data bucket `s3://geonet-open-data` (ap-southeast-2, anonymous HTTPS, not requester-pays), path `time-series/tilde/v1/domain=dart/station=<STA>/name=water-pressure/sensorcode=<NN>/method=raw/aspect=nil/start=YYYY-MM-01/dart.<STA>.water-pressure.<NN>.raw.nil.kPa.kPa.YYYY-MM-01T00:00:00Z.csv.gz`.
- **Selection:** 80 objects (80,161,016 bytes) pinned by key, size, single-part MD5 ETag and LastModified in `sources.tsv`. `discover.sh` regenerates the list from ListObjectsV2.
- **Download validation:** size, MD5 equal to the ETag, gzip CRC, exact header, row structure, timestamps inside the file month, and a plausibility test.
- **License:** CC BY 3.0 NZ.
  - AWS registry `geonet.yaml`: "GeoNet data are made available free of charge under CC3 licence ... Please acknowledge the GeoNet programme and its sponsors". The same entry names the tilde "Time Series data products ... (csv.gz)".
  - GeoNet policy page: "GeoNet content is copyright Earth Sciences New Zealand and is licensed under a Creative Commons Attribution 3.0 New Zealand License".
  - The manifest and README credit the sponsors (Earth Sciences NZ, MBIE, NHC, LINZ, NEMA) and describe the modifications.
  - The same bucket and terms back the accepted `geonet_benchmark_seismic_phase_pick_arrival_time_us_i64` and `geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16`.
- **Safety:** no personal data.

## Shape and conversion

- **Natural record:** one tilde CSV per station × sensorcode × calendar month, with header `timestamp,value,error,qc_flags`. A full month is 178,560 rows at 15 s.
- **Scope:** `name=water-pressure`, `method=raw` and sensorcodes 40/41 only, which are the first two BPR deployments at each station. January and July months, 2020-01..2024-07, all 12 stations. Derived water-height, detided and temperature series are never used.
- **Conversion:** `float(value)` of the 6-decimal kPa text, packed `<d` in stored file order. There is no offset removal, detiding or scaling. float64 is required because values carry 11 significant digits; the float32-exact share is about 0%.
- **Keep rule:** whole files only. A file is kept if it has at least 20,000 values, every value is within 15,000..65,000 kPa, and the month range is at most 50 kPa. Four files were dropped:
  - `NZJ_40_2021-07`, `NZK_40_2021-07` and `NZL_40_2021-07` start with 460, 334 and 361 zero deck values followed by a descent ramp.
  - `NZG_41_2022-07` holds only 6,660 values (a swap month).
- **Partial months kept:** `NZD_40_2021-07` (51,840 values), `NZF_41_2021-07` (63,540) and `NZG_40_2022-07` (165,612).

## Accepted output

- **Pinned source objects:** 80 (80,161,016 bytes gz)
- **Kept samples:** 76; dropped: 4
- **Kept samples per station:** NZA 8, NZB 6, NZC 8, NZD 7, NZE 8, NZF 3, NZG 6, NZH 6, NZI 6, NZJ 6, NZK 6, NZL 6
- **Primary values:** 13,315,872
- **Primary bytes:** 106,526,976
- **Sample size:** minimum 51,840 values, median 178,560, maximum 178,560
- **Value range:** 19,662.644665 kPa (NZJ) to 59,475.849355 kPa (NZE)
- **Per-sample month range:** 11.8-20.9 kPa
- **Clean data:** across the kept files there are 0 empty values, 0 non-empty `error`/`qc_flags`, 0 duplicate or backward timestamps and 0 gaps
- **Strict v2:** STRONG.
  - Nearest family: `local:geobasis_nrw_lod2_citygml_building_vertex_easting_f64` at fdist 0.348 (d_bf 0.29, c_top3 0.82).
  - Production gap: -28.4%; top operation `zl.delta_int`; best_bf 12.18.
  - `ooi_rca_axial_botpt_nano_bottom_pressure_f64`: fdist 0.49, d_bf 0.86.
  - No redundant, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: verify ok, 80 sources, 76 kept, 4 dropped, 12 stations, totals match the manifest. The verifier reads the CSVs independently (csv + Decimal) and byte-compares every sample.
- **Build is local:** `build.sh` reads only `.data/downloads/<id>/csv/`.
- **Bytes:** I inspected all 76 samples with `struct`.
  - Each sensor has its own dominant step: 0.01117 (NZB 40), 0.012548/9 (NZA 40), 0.013858 (NZE 40), 0.011652 (NZK 41), and so on, all between 0.0112 and 0.0139 kPa.
  - There is a common fine grain of about 6.9e-5 kPa, 18-33% consecutive repeats, and 10k-85k distinct values per sample.
  - The float32-exact share is 0-9 of 5,000 per file.
  - There are no duplicate sha256 and no duplicate heads.
- **Text round-trip:** in three samples I checked the stored doubles against the CSV text: `float(text)` equals the stored value and `'%.6f'` round-trips 100%. Every value has exactly 6 decimals.
- **Rights:** I fetched `geonet.yaml` and the GeoNet policy page myself and quoted them above. I found no credentials in any script.
- **Novelty:**
  - `novelty.py --terms`, `--type`, `--instrument`, `--archive` and `--vocabulary` find only the two same-type recipes. Both are separated on the bytes.
  - `novelty.py --url` crashes on a bracketed URL scraped from another recipe. This is a tooling bug, not a candidate defect, so I grepped manifests for `geonet-open-data` and tilde instead: only the two other GeoNet recipes match.
  - The NDBC recipe includes NZ partner DART IDs, but as a different product, cadence and width from a different archive. It is not the same source file.
- **Homogeneity:** one quantity, unit, cadence and instrument class. Stations differ by depth-set level (about 3x) and by per-sensor calibration step (within ±12%). This is station consolidation of the same physical quantity, not a tick-scale mixture.
- **Wording slip, not repaired:** the manifest's `semantic_meaning` says "about 11-18 kPa peak-to-peak per month", while the realized range is 11.8-20.9 kPa. The README states the correct range.
