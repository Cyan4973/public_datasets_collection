# FoMo DPS310 barometer raw pressure code int32 development

## Outcome

Accepted `fomo_dps310_barometer_raw_pressure_code_i32`. It contains the raw 24-bit pressure conversion codes of the Infineon DPS310 MEMS barometer on the FoMo Clearpath Warthog robot (Norlab, Université Laval). There is one sample per robot trajectory, taken from every trajectory in the bucket that publishes `metadata/dps310.csv`.

The bucket is already a corpus source: the accepted `fomo_navtech_cir304h_radar_polar_u8` decodes the Navtech radar PNGs. This recipe uses a different file, a different instrument and a different width. 32-bit barometer raw-count material already exists (`nasa_pds_m2020_meda_ps_rsp2m_barocap_raw_counts_u32`, `earthscope_ta_setra278_bdo_barometric_pressure_counts_i32`), so the novelty is new content in an existing modality. On the bytes, though, it is distinct: the series is a stream of 20/21-row sample-hold steps with small drift, and Strict v2 rates it STRONG (nearest `nd:h1_nrun`, fdist 0.580).

## Source and rights

- Source: the anonymous AWS Open Data bucket `s3://fomo-dataset` (us-west-2, not requester-pays), https://registry.opendata.aws/fomo-norlab/
- Objects: 48 `data/<deployment>/<trajectory>/metadata/dps310.csv` files, 565,571,032 bytes in total. Each is pinned by size and S3 ETag (22 single-part MD5 objects and 26 objects with 8 MiB multipart ETags), LastModified 2026-03-05..06.
- Licence: CC BY 4.0. The bucket's root `LICENSE.txt` (2,286 B, SHA-256 `d6e2f89847dfbf4b9673ecb697710ba1a3a5e0328c616c13b79d52869b992de1`) says "This dataset is licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)". The awslabs open-data-registry `fomo-norlab.yaml` states the same for the whole bucket.
- Citation: Boxan et al., IJRR 2026, doi:10.1177/02783649261491481.

## Shape and conversion

- Natural record: one trajectory's complete `dps310.csv`.
- Selection: 48 of the 60 trajectories. All 6 trajectories of 2025-06-26 and all 6 of 2025-11-03 have no barometer file upstream; this is logged.
- Header: every file must have exactly the 16-column header `timestamp,c0,c1,c00,c01,c10,c11,c20,c21,c30,raw_pressure,raw_temperature,scale_pressure,scale_temperature,pressure,temperature`.
- Configuration check: every row must carry c0..c30 = (220,-293,78668,-2565,-47847,1250,-7393,67,-852) and kP = kT = 1040384. That pins one physical sensor and one 64x oversampling setting.
- Conversion: `raw_pressure` is parsed as an integer, checked against the 24-bit signed range, and written unchanged as little-endian int32 in published row order. Nothing is compensated, scaled, resampled or de-duplicated.
- Semantic check: the published float `pressure` equals the DPS310 datasheet polynomial of the same row's raw codes to 1e-6 Pa on 99.21–99.55% of rows per file. The other rows come from a neighbouring-row logging race, with a maximum deviation of 11.7 Pa.
- Sample-hold repeats: the chip delivers a new pressure about every 209 ms, a P+T background cycle at 64x/64x. The logger writes a row every ~10 ms, so ~95.5% of consecutive values repeat. They are kept as published, following the accepted HX711 load-cell, CVES TCD and Bertec CoP recipes.
- Not emitted: raw_temperature, the compensated floats, the coefficients and the timestamps.

## Accepted output

- Primary samples: 48 (0 excluded by the screen)
- Primary values: 4,293,152
- Primary bytes: 17,172,608
- Sample sizes: 16,919 to 263,860 values, median 65,488.5
- Value range: -389,140 to -310,939 (top byte always 0xFF)
- Distinct codes per sample: 484 to 4,952
- Largest single-value share in any sample: 1.2%
- Repeat fraction: 95.36–95.71%
- Coverage: 10 deployments from 2024-11-21 to 2025-10-14, 11.94 h of driving, no timestamp overlap between trajectories
- Strict v2: STRONG. best_bf 76.37, top op `zl.range_pack`, gap_pct +20.41, nearest `nd:h1_nrun` at fdist 0.580. No redundant-series, sibling, fill or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings. I re-ran `verify.sh` myself: `verify ok samples=48 excluded=0 values=4293152 bytes=17172608`. build.sh reads only `.data/downloads/<id>/`.
- Bytes, inspected with struct:
  - Index min/max match the stored int32 values, and the top byte is always 0xFF.
  - Run lengths are dominated by 21 and 20, about 194k hold runs in total, and the median interval between code changes is 209 ms.
  - I parsed the 2025-01-29 red CSV independently and its raw_pressure column equals the bin exactly (31,608 values).
  - The published compensated pressure there is about 93.0 kPa at -27 °C, which is plausible for the site's elevation.
- Near-duplicates: all sample SHA-256 hashes are distinct, no 12-step window of de-duplicated step patterns is shared between trajectories, and timestamp spans do not overlap. The two magenta samples with 1,433 distinct codes each are a coincidence: they differ in length and value range.
- Licence: I re-fetched LICENSE.txt (SHA-256 equals the pin) and read the AWS registry yaml.
- Novelty:
  - The term search finds only the FoMo radar recipe and its downstream mirror, and there is no dps310 match anywhere.
  - `novelty.py --url` crashes on an unrelated malformed recipe URL (a tooling bug), so I grepped `datasets/` and `staging/` for the host instead: only the radar recipe matches.
  - The scout labelled this new_quantity. I relabelled it new_content_same_modality because MEDA Barocap and Setra 278 barometer raw-count families already exist at 32 bits.
- Extraction ratio: about 3% of the downloaded bytes are kept. I accepted that because the output is the full native stream of the whole population and no leaner source exists.
