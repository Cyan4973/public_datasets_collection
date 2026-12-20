# PhysioNet CogWear Galaxy Watch4 PPG green raw counts uint32 development

## Outcome

Accepted `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32`. It holds the raw green-LED photoplethysmography (PPG) photodiode counts from the Samsung Galaxy Watch4 optical sensor, taken from the pinned PhysioNet CogWear 1.0.0 release (`consumer-grade-wearables`). There is one primary series, and each sample is one complete recording: one subject x session x condition (rest baseline, Stroop task or survey).

The corpus has no wearable raw-photodiode PPG at any width, and no PPG at all at 32 bits. The only PPG present is the 16-bit clinical bedside PLETH from BIDMC (`physionet_bidmc_ppg_resp_i16`), which is a different instrument, scale and generation process. So this is a new source in a known modality, not a new modality.

## Source and rights

- Source: the official anonymous PhysioNet open-data S3 mirror, `https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/1.0.0/`, which is immutable and versioned.
- Pinning:
  - `SHA256SUMS.txt`: `9d1911da...2a9510`
  - `LICENSE.txt`: `bcdfcd4f...d12017`
  - `README.md`: `54f98b6b...ab24d5`
  - The 92 `samsung_bvp.csv` entries are pinned by path, size and SHA-256 in `scripts/ppg_files.tsv` and cross-checked against `SHA256SUMS.txt`. 86 are fetched, 13,233,001 B in total.
- License: ODbL 1.0.
  - The release's `LICENSE.txt` starts with `## ODC Open Database License (ODbL)`.
  - The project page lists the license as "Open Data Commons Open Database License v1.0" and marks the project "Open Access": "Anyone can access the files, as long as they conform to the terms of the specified license."
  - There are accepted ODbL PhysioNet precedents (`physionet_mimic3wdb_abp_i8`, `physionet_mps_czt_spect_volume_i16`).
  - The README carries the attribution and share-alike notice and the DOI citation.
- Safety: the data is de-identified human physiological data. The study had IRB approval (AGH 3/2022), and only subjects who consented to public release are included; subject 19 is absent for that reason. Only the PPG waveform is emitted. The manifest is marked `contains_sensitive_data = true`.

## Shape and conversion

- Each CSV has the header `PPG GREEN,time`. Counts are printed as integral decimals (`2217901.0`) and time stamps are watch-clock epoch milliseconds at a 40 ms step (~25 Hz).
- Each count is checked to be finite, integral and in (0, 2^32), then written unchanged as little-endian uint32. There is no scaling, detrending, filtering or resampling.
- The one transform is row order. Rows are stable-sorted by their own time stamps, because the watch logger writes about 3% of rows out of place. Sorting moves 9.2% of rows, none further than 60 positions.
- The time column is not emitted.
- Exclusions, each enforced by a pinned rule in both build and verify:
  - `survey_gamification/17/pre/baseline`: two streams spliced into one file; the sort would move a row 4,627 positions, above the threshold of 200.
  - `survey_gamification/20/pre/cognitive_load`: byte-identical to `20/pre/baseline`, with the same hash in `SHA256SUMS.txt`.
  - Six pilot files (subjects 1, 5, 7) headed `Samsung HR Raw Sensor` are not fetched: they use a different denormal-float encoding with 1 s time stamps.
  - Empatica, Muse and questionnaire files are not fetched.

## Accepted output

| Item | Value |
|---|---|
| Source files validated | 86 (511,366 rows) |
| Samples | 84, from 20 subjects (pilot 7 subjects / 14 recordings, survey 13 subjects / 70 recordings) |
| Primary values | 495,622 |
| Primary bytes | 1,982,488 |
| Values per sample | min 811, median 6,055, max 10,800 (one sample under 1,000) |
| Value range | 1,126,391 to 3,351,036; top byte always 0; 26.7% >= 2^21 |
| Aggregate output SHA-256 | `a1e848a4e3166555fd72ed2b92c16cc53c89e30ee97cd5b8ad2da1a952a546ae` |
| Strict v2 | OK. best_bf 2.49, top op `zl.field_lz`, gap_pct 0.3. Nearest family is `bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32` at fdist 0.211, not a clone. No redundant, sibling, fill or interleave flags. |

## Judge checks

- **Mechanics:** `gate.py` printed PASS with no warnings.
- **Reproducibility:**
  - I re-ran `verify.sh` and it passed. The aggregate SHA, 84 samples and the pilot/survey DC medians (2,135,135 / 1,981,343) match the builder's figures.
  - `build.sh` and the helper make no network calls and contain no credentials; `download.sh` uses anonymous curl only.
  - The download log shows 86 files checked against their pinned hashes.
- **Bytes:** I unpacked all 84 samples with `struct.unpack('<I')`.
  - Every recording has a ~1.5-2.4M DC level and a cardiac component of hundreds to thousands of counts per step (median |diff| 300-2,600).
  - Distinct values are 95-100% of the count in each sample, and the top byte is 0 in all 495,622 values.
  - uint32 is the smallest standard width that fits a ~22-bit count. This matches the accepted 24-bit-in-i32 BioSemi EEG precedent.
  - The value exactly 2^21 = 2,097,152 appears 15 times (0.003%). Each time it is a sensor restart transient (2^21, then an overshoot, then settling), so it is native behaviour and not a fill problem. The README does not mention it; that is a minor documentation gap.
- **Conversion:**
  - The raw CSVs confirm that out-of-order rows are real logger swaps. For example, in pilot/0 row 66 (t=711.333, 2,258,663) belongs between rows 62 and 63 by both time and value.
  - No recording has duplicate time stamps, so the sort is unambiguous.
  - Total variation falls in all 84 recordings (time-order/file-order ratio from 0.63 to 0.971), which supports reading the sort as restoring true sampling order rather than inventing one.
- **Rights:** I opened the pinned `LICENSE.txt` header and the project page; together they cover the files. No personal identifiers are emitted.
- **Novelty:**
  - `novelty.py` crashes in `url_matches` on an existing recipe URL containing an unexpanded variable (`https://www.exomol.com${links[0]}`). This is a corpus-level tooling bug, not this recipe's. I ran the tool through a tolerant wrapper in /tmp instead.
  - Searching for 'cogwear', 'samsung', 'galaxy watch' and 'ppg green' found nothing outside this candidate.
  - The wider terms (ppg, bvp, pleth, wearable, empatica) found only BIDMC PLETH i16, Empatica EDA f32 and ACC i8, and Fitbit HR u8.
  - The three breadth keys match nothing.
- **Homogeneity:** one device, channel, unit and cadence. Both study arms have a 40 ms median step, and their DC medians are within a ratio of 1.08 (verify enforces 0.8-1.25). One outlier recording, pilot_04_baseline, has a higher DC level (~3.1M) but the same unit.
- **Volume:** the release offers 92 files and the recipe takes all 86 that have the `PPG GREEN,time` header, so it is sized to the whole population. The 13 MB download yields 2 MB of output, so it is not a thin aggregate. 84 samples is above the desirable 50. At about the 10th percentile of accepted sizes it is small, but small by nature, not by truncation.
