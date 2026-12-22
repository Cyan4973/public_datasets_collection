# movebank_migrate_intigeo_gls_light_lux_milli_u32

Raw light levels recorded by **Migrate Technology Intigeo solar geolocators** (GLS) worn by
wild birds, from four CC0 Movebank Data Repository packages. One sample is one geolocator
deployment (one tag on one bird, from deployment to retrieval or tag failure). It holds the
full light-level series in timestamp order, stored as uint32 **milli-lux**: the exact x1000
integer scaling of the published 3-decimal lux values.

Primary series: `intigeo_gls_light_lux_milli_5min_u32` (maximum light of each 5-minute interval).

## Material

Intigeo loggers sample a wide-dynamic-range photodiode every minute and store the maximum
light of each 5-minute interval. Movebank publishes these values as calibrated lux
(`gls:light-level`, up to 3 decimals, trailing zeros dropped). The values are not continuous.
Every published value is `round(1135.5551 * k)` milli-lux for k in a 249-point code set with
two gain ranges and float-like step doubling:

| gain | k range and step | lux range | lux step |
|---|---|---|---|
| low | 1..65 step 1, ..129 step 2, ..257 step 4, ..513 step 8 | 1.136 .. 582.540 | 1.1356 .. 9.084 |
| high (32x) | ..1025 step 32, ..2049 step 64, ..4097 step 128, ..8193 step 256 | 618.878 .. 9,303.603 | 36.34 .. 290.70 |
| high | ..16385 step 1024, ..32769 step 2048, ..61441 step 4096, clip k=65535 | .. 74,418.605 | 1,162.8 .. 4,651.2 |

Byte-range probes of all four packages (about 250,000 rows) showed every value on this
lattice, and between them all 249 points. Each package alone showed 246 to 249 points. The
list is pinned in `scripts/gls_lux.py`. The self-test re-derives it from the formula
(every point within 0.5 milli-lux of `1135.5551163601056 * k`). A series has long runs at the
1.136 lux night floor, dawn and dusk ramps, clipped daylight at 74,418.605 lux, and dips from
shading by vegetation, burrows, plumage or cloud.

| package | DOI | license | species, region | tag model (reference data) | deployments |
|---|---|---|---|---|---|
| `elaenia`: Bravo, Cueto & Gorosito 2017 | 10.5441/001/1.406327g0 | CC0 1.0 | white-crested elaenia, Patagonia | Intigeo-P55B1-7 (mode 10, full range) | 15 |
| `capehorn`: Jara, Jiménez & Rozzi 2024 | 10.5441/001/1.325 | CC0 1.0 | white-crested elaenia, Cape Horn | Intigeo P55B1-7 (mode 10, full range) | 15 |
| `rail`: Lislevand, Hahn, Rislaa & Briedis 2020 | 10.5441/001/1.761jk64n | CC0 1.0 | water rail, Norway | Intigeo-C65 | 11 |
| `jaeger`: Seyer, Gauthier & Lecomte 2022 | 10.5441/001/1.558kn337 | CC0 1.0 | long-tailed jaeger, Canadian Arctic | Intigeo C65 (mode 1) | 39 |

All 80 reference deployments are Migrate Technology Intigeo tags. Any other maker or model in
reference data is fatal. Excluded sources:
- Juan Fernández petrel package (move.3694). Its wet counts are already collected by
  `movebank_jfpetrel_intigeo_wet_count_u8`, so it is excluded to avoid sharing a source file.
- Intigeo P65 deployments in the red-backed shrike package. That light file is already
  downloaded by `movebank_bas_gls_light_level_u8` (BAS tags), so it is excluded for the same
  reason.
- Other Migrate models (P65A, W30A) in other packages. Not probed.

## Conversion

1. Stream each light table as latin-1 with the csv module (the jaeger zip member is read
   with stdlib `zipfile`; the `__MACOSX/._*` stub is ignored). The header must equal the
   pinned header. The jaeger table has an extra `comments` column.
2. Keep `solar-geolocator-raw` rows. Drop and count rows without `individual-local-identifier`
   (the jaeger `roof_top_calib` rooftop calibration periods before deployment). Also drop and
   count rows of unknown deployments, `visible=false` rows, empty values and rows outside the
   reference deploy-on..deploy-off window.
3. Convert the decimal text by string arithmetic: integer part x 1000 + fraction padded to 3
   digits (`'337.26'` -> 337260, `'319.091'` -> 319091, `'1.136'` -> 1136). No float is
   involved. More than 3 decimals or any non-decimal text counts as off-lattice.
4. Group by (`tag-local-identifier`, `individual-local-identifier`), because tags are
   redeployed on other birds. Sort by (timestamp, event-id) and drop repeated timestamps.
5. Drop a deployment whole (it is never trimmed or folded into another series) if any of
   these holds:
   - any value is off the pinned lattice
   - it has fewer than 1,000 values
   - its modal step is not 300 s
   - it has fewer than 16 distinct values
   - its maximum is below 9,303.603 lux (no evidence that the full light range was recorded)
   - one value makes up 80% or more of it (`fill_dominated`, e.g. an Arctic-summer
     deployment sitting at the clip)
6. Write each value as one little-endian uint32. Gaps are not filled.

Per-sample statistics in `samples.jsonl`: `min`, `max`, `distinct_values`, `mode_value`,
`mode_share`, `share_floor_1136`, `share_clip_74418605`, `modal_step_s`, `non_modal_steps`,
`max_gap_s`, first and last timestamp, tag maker and model, `source_doi`, per-deployment drop
counts and `sha256`. Every reference deployment, kept or dropped with its reason, is listed in
`filtered/<id>/ingest_stats.json`.

`verify.sh` re-parses every table with an independent split-based tokenizer (not the csv
module), converts values with `decimal.Decimal` and timestamps with `datetime`. It re-derives
the selection, every sample byte and the index statistics. It also checks that the series
directory holds exactly the expected files, that no sample is constant or fill-dominated, the
floors, and that the manifest `sample_count` and `total_size_bytes` match.

## Scope

Download: about 616.2 MB. The light tables total 615,842,869 bytes (238.1 MB + 220.2 MB +
123.0 MB + 34.5 MB), plus about 0.34 MB of README, reference data and JSON metadata. The download is about 30x the kept output, because the Movebank CSV repeats taxon,
tag, individual and study name on every row. No leaner public source exists.

Realized output (build of 2026-12-22): all 80 reference deployments passed every rule, giving
80 samples, 7,005,482 values and 28,021,928 bytes. The median sample has 85,173 values; the
smallest has 14,924 (jaeger X583) and the largest 162,028 (jaeger F639). Every sample uses
all 249 lattice values, and the modal step is 300 s everywhere.

| package | samples | values | floor share | clip share | max mode share |
|---|---|---|---|---|---|
| elaenia | 15 | 1,364,853 | 0.446 | 0.044 | 0.465 |
| capehorn | 15 | 1,314,226 | 0.442 | 0.052 | 0.478 |
| rail | 11 | 842,399 | 0.413 | <0.001 | 0.538 |
| jaeger | 39 | 3,484,004 | 0.340 | 0.015 | 0.405 |

The mode is the 1.136 lux night floor in every sample. No deployment was dropped as
clip-dominated. The jaeger file has 349,343 roof-top calibration rows with no individual;
these are dropped and counted. No row was dropped as invisible, empty, out of window or a
duplicate timestamp.

## Width

Values span 1,136 to 74,418,605 milli-lux (27 bits), so uint32 is the narrowest exact
integer container. The source quantity is calibrated lux with 3 decimals, not an integer code,
and the series uses the upper bytes. Note that the value set is a fixed 249-point lattice: the
published lux is a deterministic function of an onboard two-gain-range code, so the per-value
entropy is at most about 8 bits. That is the real structure of this material, not a local
remap.

## Attribution and licenses

All four packages are CC0 1.0 (http://creativecommons.org/publicdomain/zero/1.0/), per DSpace
`dc.rights.uri` and each package README. Please cite:

- Cueto VR, Bravo SP. 2017. Data from: Migratory timing, rate, routes and wintering areas of
  white-crested elaenia (Elaenia albiceps chilensis), a key seed disperser for Patagonian
  forest regeneration. Movebank Data Repository. https://doi.org/10.5441/001/1.406327g0
- Jara RF, Jiménez JE, Rozzi R. 2024. Data from: White-crested Elaenias (Elaenia albiceps
  chilensis) breeding across Patagonia exhibit similar spatial and temporal movement patterns
  throughout the year. Movebank Data Repository. https://doi.org/10.5441/001/1.325
- Lislevand T, Hahn S, Rislaa S, Briedis M. 2020. Data from: First records of complete annual
  cycles in water rails Rallus aquaticus show evidence of itinerant breeding and a complex
  migration system. Movebank Data Repository. https://doi.org/10.5441/001/1.761jk64n
- Seyer Y, Gauthier G, Lecomte N. 2022. Data from: Study "Long-tailed Jaeger - GLS - Canadian
  Arctic". Movebank Data Repository. https://doi.org/10.5441/001/1.558kn337
