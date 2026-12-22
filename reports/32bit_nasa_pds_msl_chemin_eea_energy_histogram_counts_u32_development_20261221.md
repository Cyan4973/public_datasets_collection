# MSL CheMin EEA all-event energy histogram uint32 development

## Outcome

Accepted `nasa_pds_msl_chemin_eea_energy_histogram_counts_u32`. It holds the complete population of MSL Curiosity CheMin EEA (`ChmnEnergyAll`, APID 153) products: the onboard FPGA's per-minor-frame histogram of every CCD X-ray event against measured energy. That is an energy-dispersive spectrum of the sample cell.

This family is distinct from the accepted 8-bit `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8`, which comes from the same PDS volume. EDA is a different product file and APID (151), and its quantity is a 2-D energy-filtered Co-Kα diffraction map. This recipe emits a 1-D 4,096-channel energy spectrum. The corpus's only other X-ray fluorescence spectra are the 16-bit PIXL histograms. Novelty is a new quantity from a source already in the corpus.

## Source and rights

- Data set: `MSL-M-CHEMIN-2-EDR-V1.0`, PDS Geosciences Node volume `mslcmn_0xxx`
- `index/index.tab`: 17,937,660 bytes, MD5 `d816fba2dd03a1bda0e483710b723cef` (2026-10-30, releases 0001-0043, 3,405 CHEMIN_EEA rows)
- Volume MD5 manifest: `mslcmn_0xxx_261207.md5`
- `sources.tsv` SHA-256: `4acc004853b84decfa7b252e21871c8699a43d0183f6c623c6dc3e2028d8699c`
- Pinned products: 3,404 (.dat and .lbl, each with size and volume MD5 pinned), 82,225,521 bytes. One product (sol 278 `CMB_422137428EEA02780060082CH12331M1`, 10,216 bytes) is truncated in the archive and recorded in `excluded.tsv`.
- License: `LicenseRef-NASA-PDS`, NASA SMD scientific information policy ("information produced from SMD-funded scientific research activities be made publicly available"). Access is anonymous. This is the same basis and the same volume as the accepted EDA recipe.

## Shape and conversion

Each natural record is one EEA product: a single 16,684-byte record made of a 300-byte HOUSEKEEPING_TABLE followed by the HISTOGRAM object (4,096 × MSB_UNSIGNED_INTEGER, 4 bytes each). The conversion is `struct.unpack('>4096I', data[300:16684])`, written as `<4096I`. Housekeeping bytes are never emitted. Most labels have a quirk, `^HISTOGRAM = 16384<BYTES>` (the size, not the offset). The offset is therefore derived from the layout (RECORD_BYTES − HISTOGRAM BYTES = housekeeping ROW_BYTES = 300).

Products are dropped, and logged in `build_summary.json`, under these rules:

| Reason | Count |
|---|---|
| Same housekeeping key (TIME, RAW_FRAME_NUMBER) as an earlier frame: re-processed or re-downlinked minor frame | 51 |
| Byte-identical payload (re-downlink) | 30 |
| Non-standard mode: pedestal share < 0.5 (sol 27, sol 301 CH12400) | 12 |
| Truncated energy axis: last non-zero channel < 2048 (sol 278 CH12331) | 8 |
| Near-empty: total counts < 1M (166,784-873,110) | 6 |

## Accepted output

- Series: `chemin_eea_all_event_energy_histogram_u32` (primary, native_numeric, uint32 LE)
- Samples: 3,297 (one per product), across 318 sols, sol 32-4926
- Values: 13,504,512, with 4,096 per sample
- Bytes: 54,018,048
- Kept-sample census (min / p5 / median / p95 / max):
  - total counts: 1,305,648 / 29.5M / 30.4M / 31.2M / 35.3M
  - pedestal share: 0.960 / 0.970 / 0.975 / 0.988 / 0.993
  - last non-zero channel: 3,454 / 3,583 / 3,629 / 3,657 / 3,667
  - distinct values: 215 / 618 / 830 / 900 / 973
  - channels above 65,535: 0 / 36 / 48 / 60 / 86
  - channel max: 63,564 / 1.08M / 1.33M / 1.97M / 2.41M
- Strict v2: STRONG. The nearest family is `cftc_legacy_cot_futures_open_interest_u32` at fdist 0.9085. Best ratio 4.78 (`zl.delta_int`), production gap +0.4%, mode share 0.184. No redundant series, no sibling clones, no fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** my own run of `verify.sh` gave `verify_ok samples=3297 dropped=107 bytes=54018048 sols=318`. The verifier is independent of `eea.py`: it uses its own label scanner and an array+byteswap decoder, and it reproduces the drop set.
- **Local build:** build and verify make no network calls.
- **Bytes match the source:** I decoded raw `.dat` bytes 300-16,683 with `struct` for 10 products (8 random, plus the first and last). They match the emitted LE samples exactly.
- **Spectral content:**
  - Channels 0-15 form a pedestal of about 1-2M counts per channel.
  - A decaying continuum follows.
  - Sample-dependent peaks sit at channels 445-930 and about 3,100-3,176.
  - Channels above about 3,600 are zero.
  - This is a real energy-dispersive spectrum, not a proxy.
- **Width:** about 1.2% of values need 17-21 bits, and 3,296 of the 3,297 samples exceed 65,535. The 4-byte width is native in the label. This is not a widened or hollow 32-bit series.
- **Duplicates:**
  - No two kept samples share exact ch0-7 or ch128-159 runs.
  - Adjacent frames have at most 9.5% exact-equal channels, which is chance agreement at low counts.
  - The key-based drops share housekeeping TIME and frame number with their originals; frame numbers step by 180 per minor frame. They are genuine re-transmissions.
- **Homogeneity:**
  - CCD integration is 10 s and P24 = 16385 in every kept frame.
  - Across the 15 values of the P1 configuration word, pedestal share stays 0.960-0.993 and the last non-zero channel 3,454-3,667.
  - The excluded regimes are far from the thresholds. The only tight cut is near-empty at 1M counts, with the lowest kept sample at 1.31M.
- **Novelty:**
  - `novelty.py --terms` matches only the accepted 8-bit CheMin EDA recipe and its downstream mirror.
  - `--type xrf_spectrum` matches only the 16-bit PIXL histograms.
  - `--url` crashes on an existing corpus URL ('Invalid IPv6 URL'), a tool defect, so I grepped the registry and ledger instead.
- **Rights:** I fetched the NASA SMD policy page. The same basis is already accepted for this volume. No credentials appear in any script, and the data contain no personal information.
- **Minor note:** in `build_summary.json`, the auxiliary `hk_sample_wheel_position` field is 0 for 85% of frames. That metadata may be at the wrong offset, but it is not emitted and does not affect the primary series.
