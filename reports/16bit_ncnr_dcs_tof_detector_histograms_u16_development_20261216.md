# NCNR DCS neutron time-of-flight detector histograms uint16 development

## Outcome

Accepted `ncnr_dcs_tof_detector_histograms_u16` from the NIST Center for Neutron Research public raw-data archive.

This family is distinct from the two accepted NCNR recipes:
- `ncnr_ng7sans_ornl_detector_counts_i16` holds 128x128 small-angle-scattering area-detector frames.
- `ncnr_bt1_powder_diffraction_counts_u16` holds 1D powder-diffraction step-scan counts.

This recipe holds the raw inelastic/quasielastic time-of-flight histograms of the Disk Chopper Spectrometer (DCS), a cold-neutron direct-geometry TOF spectrometer. Each sample gives every detector tube's full 1024-channel TOF spectrum from one run. It is the first neutron TOF spectrometer family in the corpus, from an archive that is already used (`new_quantity`). The Strict v2 breadth verdict is STRONG.

## Source and rights

- **Source:** `https://www.ncnr.nist.gov/pub/ncnrdata/dcs/` (DOI 10.18434/t4201b). It is an anonymous HTTPS tree whose JSON-LD listings report `contentSize` and `sha256` per file.
- **Discovery (author-time, 2026-12-16):** 331 listing directories, 131 cycle directories (200003..202610) and 241,938 `.dcs.gz` run files. Files with a listed sha256 and a gz size of 350,000..2,000,000 bytes number 9,868, in 89 cycles.
- **Pinned pool:** up to 8 evenly spaced files per cycle, giving **691 files, 324,922,638 bytes**, each pinned by path, size and server sha256 in `sources.tsv`.
  - `201210/20121119_011.dcs.gz` is excluded: its listed sha256 does not match the served bytes.
- **License:** the NCNR Data Management Plan covers "raw measurement counts collected using the data acquisition system for a neutron scattering instrument at the NCNR". It states: "Permission is granted to all for unrestricted use and distribution of all NCNR raw data". The conditions are to cite the researchers and acknowledge NCNR and the instrument's grants. This is the same grant as the accepted NG7 SANS and BT-1 recipes (`LicenseRef-NIST-NCNR-Data-Policy`).

## Shape and conversion

Each natural record is one DCS run file. After gunzip it is an Octave-1-L (IEEE little-endian) binary save file.
- **Parsers:** a strict stdlib reader (`scripts/octave_bin.py`) accepts only types 1/2/5/7, and a separate walker is used by `verify_dcs.py`. Both are self-tested on synthetic files by `build.sh` and `verify.sh`.
- **Input field:** `histodata`, the only field kept. It must be a 1024 (TOF channel) x 913 (detector) float64 matrix.
- **Value check:** every value must be an exact integer in 0..65535. A run with any other value is rejected whole, never clipped. Two runs were rejected; they held glitch values of 33,554,433 and 134,217,728.
- **Output:** values are written as little-endian uint16 in the stored column-major order. Each sample is therefore detector-major with shape [913, 1024]: 934,912 values, 1,869,824 bytes.
- **Not emitted:** `detsum`, `timsum`, `histohigh`, `tchanlook`, temperature logs and header strings.

**Selection**, applied in `sources.tsv` order:
- Calibration and non-sample runs are excluded by a comment regex (white beam, dark counts, alignment and similar).
- Runs with a zero fraction above 0.65 are excluded. This is a documented signal-bearing-run bias.
- At most 2 runs are kept per cycle, never two from the same experimenter string within a cycle.
- Duplicate payloads are excluded.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 147 (one series, `dcs_histodata_counts_u16`) |
| Primary values | 137,432,064 |
| Primary bytes | 274,864,128 |
| Sample size (every sample) | 934,912 values / 1,869,824 bytes |
| Cycles | 85 (62 with 2 runs, 23 with 1 run) |
| Years | 2005–2020 and 2026 |

Decisions over the 691 pool files:

| Decision | Files |
|---|---|
| keep | 147 |
| not_needed_cycle_quota | 292 |
| exclude_zero_fraction | 128 |
| exclude_same_user_in_cycle | 115 |
| exclude_calibration_comment | 7 |
| reject_count_above_u16 | 2 |

Kept runs:
- **Zero fraction:** 0.068–0.650 (median 0.536).
- **Maximum count:** 50–15,621 (median 754); 108 of 147 samples exceed 255.
- **Duration:** 728–63,575 s (median 3,605 s).
- **Wavelength:** 1.0–9.0 Å (4.8 Å in 45 runs).

Gaps:
- **2021–2025:** absent because of the NBSR reactor outage. Cycle 202102 has 18 small files; 202608 has 5,043 files, all under 278 KB.
- **Empty cycles:** four cycles (200602, 200911, 201505, 201905) kept nothing because every candidate failed the zero-fraction cut.

Strict v2 (driver):
- Verdict STRONG; best_bf 9.62, top op `zl.range_pack`, gap_pct −0.72.
- Nearest family: `tr_ood:ukdale_iam_active_power_w_u16` (fdist 0.5155, d_bf 3.62, c_top3 2.98).
- No redundant series, sibling clones, fill warnings or interleave warnings (mode share 0.65).

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/ncnr_dcs_tof_detector_histograms_u16` gives PASS with no warnings.
- **Verify:** I ran `bash staging/ncnr_dcs_tof_detector_histograms_u16/verify.sh` myself (93 s). It ran the self-test and the independent re-derivation of all 691 decisions, byte-compared all 147 samples, recomputed the index statistics and checked the manifest scope: `verify ok`. build.sh reads only local, sha256-checked files; discover.sh is author-time only.
- **Independent decode:** I decoded 3 raw files (2006, 2013, 2026) with my own `struct` Octave walker. Each histodata is 1024x913 float64, and every value is integral and equal to the stored u16.
- **Value distributions:** across 6 samples the histograms are Poisson-like, the summed TOF profiles peak at the elastic channels (391–761), and 0–5 detectors per run are dead. For every sample the maximum sits next to comparable values in neighbouring channels and detectors, so no bit-flip spikes were kept.
- **End-of-range channels:** channels 1000–1023 are empty for all detectors in every older run. In the single 2026 run, channel 1023 carries 46,181 counts with zeros in channels 1001–1022, which looks like an end-of-frame bin from the post-restart acquisition. That is 913 of 137 M values, with the same unit and quantity, so I treated it as natural raw output, not a homogeneity break.
- **Kept runs:** I read all 147 kept comments. All are genuine sample runs (MOFs, hydrides, perovskites, water and solutions, proteins, polymers). The 7 calibration exclusions were white-beam, dark-count and bismuth-wedge alignment runs.
- **Rights:** I opened the NCNR Data Management Plan and confirmed the scope (raw instrument counts) and the grant wording. There are no credentials in the scripts. Experimenter surnames, published by NCNR and needed for the required attribution, appear only in the local `.data` decision log, not in the index or any committed file.
- **Novelty:**
  - `novelty.py --url` matches only the shared NCNR server root (bt1, ng7sans). I ran it through a wrapper because a bracketed URL in another manifest crashes the stock tool.
  - The terms disk chopper, histodata and quasielastic match only this candidate.
  - `--type`, `--instrument` and `--archive` find 0 same-type entries.
  - There is no DCS or inelastic-TOF family downstream.
