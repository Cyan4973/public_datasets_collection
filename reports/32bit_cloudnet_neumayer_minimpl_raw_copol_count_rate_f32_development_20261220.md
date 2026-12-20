# Cloudnet Neumayer MiniMPL raw co-pol photon count rate float32 development

## Outcome

Accepted `cloudnet_neumayer_minimpl_raw_copol_count_rate_f32`.

**What it holds:**
- Raw co-polarized 532 nm photon count rates (`channel_2`, counts/us).
- The instrument is the single AWI Droplet MiniMPL polarization micro pulse lidar (serial 5081) at Neumayer Station III, Antarctica.
- The values are taken from the hourly `.mpl` raw files archived by ACTRIS Cloudnet and stored unchanged as little-endian float32.
- They are written before any dead-time, afterpulse, overlap, range or background correction.

**How it differs from the accepted Cloudnet lidar families:**
- `cloudnet_lindenberg_chm15k_beta_raw_f32`: range-corrected, normalized 1064 nm ceilometer backscatter.
- `cloudnet_lindenberg_ld40_spf_backscatter_u16`: 16-bit ceilometer integer codes.
- This recipe instead has an uncorrected, nonnegative photon-counting signal with the 1/r^2 decay, near-field peak and sky background left in, from a different vendor, site and wavelength.

**Novelty and breadth:**
- The modality, vertically pointing atmospheric lidar from Cloudnet, already exists at this width, so the novelty is new content in a known modality.
- Strict v2 measured OK. The nearest family is `tr_train:air_pm25` at fdist 0.204; best bruteforce ratio is 4.35 (`zl.sparse_num`) and production gap −1.03%.
- CHM15k is not among the nearest neighbours.

## Source and rights

- **Listing:** `https://cloudnet.fmi.fi/api/raw-files?instrument=minimpl&filenameSuffix=_12.mpl`. On 2026-12-20 it held 1,048 records, all from one instrument: "AWI MiniMPL", uuid `f997d051-867a-43ed-a62f-c713557795c5`, PID `https://hdl.handle.net/21.12132/3.f997d051867a43ed`, owner AWI, site neumayer, dates 2023-12-24..2026-12-20.
- **Files:** `https://cloudnet.fmi.fi/api/download/raw/<uuid>/nmYYMMDD_12.mpl`. The endpoint ignores HTTP Range, so each file is fetched whole and liveness comes from the per-file API record.
- **Pinned:** 155 files totalling 299,758,998 B, each by uuid, size and md5, in `sources.tsv`. The SHA-256 of `sources.tsv` (`9e26a7b7…`) is pinned in `scripts/minimpl.py`. `download.sh` re-checks each API record and accepts a file only after size, md5 and a full record decode.
- **License:** CC BY 4.0. docs.cloudnet.fmi.fi states: "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." This portal-wide statement, with no raw-file exception, is the same basis as the accepted raw-file recipes `cloudnet_lindenberg_ld40_spf_backscatter_u16` and `cloudnet_lindenberg_fd12p_visibility_mor_u16`. Attribution to ACTRIS Cloudnet and AWI is retained.

## Shape and conversion

- **Natural record:** one hourly `.mpl` file, the 12 UTC hour of the first available day in each weekly slot from Monday 2024-01-01 to the slot starting 2026-12-14.
- **Record layout:** 30-s profile records, each a 163-byte packed little-endian header (mpl2nc 1.4.2 `HEADER_MPL`) followed by `channel_1[2000]` (cross-pol) and `channel_2[2000]` (co-pol) float32 arrays.
- **Emitted:** `channel_2` of every record, profile-major, as one N x 2000 matrix: rows are 30-s profiles of 75,000 shots, columns are 100 ns / 15 m bins over 0-30 km.
- **Not emitted:** cross-pol (the symmetric sibling) and the header fields, which are used only for validation.
- **Per-record checks:** unit 5081, 2 channels, number_bins = number_data_bins = 2000, header_size 163, system_type 1, bin_time = f32(1e-7), shots_sum > 0, the pinned date, the first record in hour 12 and strictly increasing times.
- **Value policy:** NaN, infinity, negative values and values above 1000 counts/us are fatal. Each sample needs nonzero variance, at least 200 distinct values and differing first and last profiles; duplicate samples are fatal.
- **Verify route:** fixed byte offsets on a memoryview, independent of the build route's whole-header unpack.

## Accepted output

- Primary samples: 155 (151 full hours of 120 profiles; 4 partial hours, nm240909_12 119, nm241021_12 110, nm241028_12 104 and nm260615_12 93 profiles)
- Primary values: 37,092,000
- Primary bytes: 148,368,000
- Median sample: 240,000 values (960,000 B)
- Value range: 0.0..46.648 counts/us; 0 off-lattice values for f32(k/3735); shots_sum 75,000 in every record
- Maximum k per sample: 16 bits in 2 samples, 17 bits in 61, 18 bits in 92. 83 samples have k_min ≥ 256.
- Distinct values per sample: median 13,427, minimum 251

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/cloudnet_neumayer_minimpl_raw_copol_count_rate_f32` passes with no warnings.
- **Verify:** `bash staging/.../verify.sh` passed in 20 s. Selftest was OK, all 155 samples were re-derived byte-exactly, and index fields and manifest totals matched.
- **Independent decode:** my own stdlib decoder reads header_size at offset 126 and number_bins at 58, then steps record by record. On nm240603_12, nm250113_12, nm240429_12 and nm250922_12, `channel_2` equals the sample bytes exactly. I also checked the header offsets by hand against the format string, which totals 163 B.
- **Channel identity:** in clear polar night (nm240603_12) the ch1/ch2 mean ratio is 0.06, so `channel_2` is co-pol as mpl2nc documents.
- **Configuration:** a header scan of all 18,546 records in the 155 files found version 440, trigger 2500 Hz, shots_sum 75,000, data_file_version 5, mcs_mode 2, first_background_bin 1800 with 190 background bins, and energy monitor 14,307-20,055. That is one configuration throughout.
- **Width honesty:**
  - Low-byte entropy is about 7.8-8.0 bits in 5 of 6 tested samples and 3.3 in nm260615_12, a polar-night partial hour.
  - Fewer than 0.4% of nonzero values have their 9 low mantissa bits all zero.
  - Order-0 entropy is 4.9-12.4 bits per value.
  - k exceeds u16 in 153 of 155 samples and needs more precision than binary16, so float32 is the minimal native type.
  - This differs from the rejected `lambda_wmap_uncal_tod_radiometer_counts_f32` (whole numbers, constant 0x00 low byte, 37-357 distinct values). Lattice-valued native float32 has accepted precedent (`cdip_waverider_m3_z_displacement_f32`, `dandi_000020_patchseq_current_clamp_f32`).
- **Content per sample:**
  - Physical profiles throughout: a near-field peak, the 1/r^2 decay, and background of about 0.0005 counts/us in polar night and about 1 in polar day, for near/far ratios of up to about 4,800.
  - About 8 of 155 hours (including the two low-diversity hours nm240429_12 and nm250922_12, plus several in Aug-Sep 2025 and Feb 2026) have a near/far ratio below 1.2 and ch1/ch2 correlation of 0.9995 or more, with normal laser energy. These are background-only records, consistent with an obstructed or iced window. They are genuine photon-noise instrument records, not fill, and were kept.
  - Polar-night zeros (up to 6% in nm260615_12) are genuine zero-count bins.
- **Rights:** I fetched the docs.cloudnet.fmi.fi license section and the data-portal API page. There are no separate raw-file terms, so the basis is the same as the accepted LD40 and FD12P raw-file precedents. There are no credentials in any script, and there is no personal data.
- **Novelty:**
  - `novelty.py --terms minimpl "micro pulse" neumayer mpl2nc "photon count rate"` finds only this staging recipe and its ledger row.
  - `--type/--instrument/--archive` find 0 matches each.
  - `--url` crashes on another recipe's bracketed URL, so I grepped the `cloudnet.fmi.fi` host instead: only the CHM15k, LD40, FD12P and Jülich classification recipes use it, with different instruments and files.
  - The label was downgraded from `new_source` to `new_content_same_modality`, and the breadth keys were aligned with the existing `atmospheric_lidar_backscatter` / `cloudnet.fmi.fi` vocabulary.
- **Strict v2 (driver):** OK. No redundant, sibling, fill or interleave flags; mode share is 0.037.
