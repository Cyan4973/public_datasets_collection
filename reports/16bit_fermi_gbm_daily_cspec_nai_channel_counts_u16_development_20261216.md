# Fermi GBM daily CSPEC NaI-n0 channel counts uint16 development

## Outcome

Accepted `fermi_gbm_daily_cspec_nai_channel_counts_u16`.

The recipe collects native unsigned-16-bit gamma-ray count spectra from the Fermi Gamma-ray Burst Monitor (GBM). Each sample is one day of continuous-spectroscopy (CSPEC) data from the single NaI(Tl) detector n0: the complete `SPECTRUM.COUNTS` column, shape `[rows, 128]`.

This family is a new source and instrument within the existing `gamma_binned_counts` modality. The only same-width family in that modality is `nasa_heasarc_batse_cont_counts_i16` (CGRO BATSE CONT: 16 channels, 2.048 s, signed int16, 1991–2000). The accepted `fermi_gbm_tte_nai_photon_arrival_times_f64` uses a different GBM product: burst TTE photon times at 64 bits, from `gbm/bursts/`.

Strict v2 verdict is STRONG:
- Production gap: −11.14%.
- Nearest family: `tr_ood:rgb_camera_frames_u16` (fdist 0.160, d_bf 0.03, c_top3 0.198, gap −0.34). Not a clone.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source:** NASA HEASARC Fermi GBM daily tree, through its anonymous S3 mirror at `https://nasa-heasarc.s3.amazonaws.com/fermi/data/gbm/daily/YYYY/MM/DD/current/`.
- **Files:** 72 `glg_cspec_n0_YYMMDD_vNN.pha` objects: 71 are v00, and 2008-12-18 is v01.
- **Pinning:** each file is pinned in `sources.tsv` by key, exact size, single-part S3 ETag (content MD5), SHA-256 and SPECTRUM NAXIS2.
- **Download size:** 384,791,040 bytes, plus an 18,687-byte policy page.
- **License:** NASA SMD Open Scientific Data Policy (`LicenseRef-NASA-SMD-Open-Data`). This is the same basis as the accepted BATSE and GBM-TTE recipes. Two pages support it:
  - The NASA SMD Scientific Information Policy: information "as a public trust ... be made publicly available".
  - The Fermi Science Support Center data policy (Last Updated 28-Aug-2025): "GBM data were not proprietary at any time during the mission and are released as early as possible during science operations."
- **Usage notes:** the NASA AI-application conditions are recorded in the manifest `usage_notes`.

## Shape and conversion

### Day selection

72 targets, `t_k = 2008-08-01 + floor((k + 0.5) * 6696 / 72)` days. Each target takes the highest version in that day's `current/` prefix, and must pass header validation and NAXIS2 ≥ 15,000. All 72 targets landed on the target day itself.

### Per-file schema checks

Download and build both assert this layout:
- PRIMARY: GLAST / GBM / NAI_00 / CSPEC.
- EBOUNDS: 128 rows.
- SPECTRUM: NAXIS1 278, five columns:
  - `COUNTS 128I`, with TZERO1 32768, TSCAL1 1 and no TNULL1
  - `EXPOSURE 1E`
  - `QUALITY 1I`
  - `TIME 1D`
  - `ENDTIME 1D`
- Trailing GTI table.
- The HDU walk ends exactly at the end of the file.

### Conversion

For each row in source order, the 128 big-endian int16 words are converted as `w + 32768`, implemented as XOR 0x8000, and written as little-endian uint16. Nothing else changes: no calibration, rebinning, clipping or dropping.

EXPOSURE, QUALITY, TIME, ENDTIME, EBOUNDS and GTI are not emitted. Only per-day aggregates of them appear in the index.

### Natural variation in the material

All of the following are kept as stored.

**SAA passages.** These leave time gaps with no rows: 667 gaps longer than 10 s.

**All-zero rows.** 1,501, mostly at SAA boundaries.

**Triggered accumulations.** 76,719 rows (5.6%) are 1.024 s triggered accumulations or SAA fragments: same quantity, about 4x lower counts. 2021-09-11 holds 9,785 such rows (25,883 rows in total).

**Raised low threshold (not in the README).** On 2012-07-12 and 2012-10-13, channels 0–6 are zero in every row. EBOUNDS is identical to neighbouring days, so this comes from an on-board low-threshold state.

**16-bit wrap-around (the README is wrong here).** The README says "I found no evidence of counter wrap-around". During the 2014-10-27 X2.0 flare, channels 2–7 overflow the 16-bit accumulator:
- Channel 7 runs …867, 727, 279, 663, 65497, 293, 65417, 190, 65483, 64940… and then falls smoothly to about 58,700. The earlier values of about 700–3,000 are true counts of about 66–68.5k, stored modulo 65,536.
- Gap-aware unwrapping finds 15 wrap transitions, about 4,580 values in about 1,100 rows (0.0026% of all values), all on this one day.
- No other day wraps. The 2012-07-12 X1.4 flare peaks at 59,138, and its large adjacent-row drops are SAA-boundary fragments (dt 0.003 s, QUALITY 1).

The archive's FITS stores exactly these values, so the recipe stores them as-is. That is consistent with the no-clipping missing-value policy.

### Other documentation nit

The manifest `deterministic_notes` gives the median as 2,411,648 values. That is the lower of the two middle samples. The even-count median is 2,412,032.

## Accepted output

- Series: `gbm_cspec_n0_channel_counts_u16`, `role = "primary"`, `native_numeric`, uint16 little-endian, rank 2 `[cspec_accumulation, energy_channel]`.
- Samples: 72 (one per day, 2008-09-16 to 2026-10-15).
- Rows: 1,376,310 (17,911 to 25,883 per day).
- Primary values: 176,167,680.
- Primary bytes: 352,335,360.
- Sample size: minimum 2,292,608 values, median 2,412,032, maximum 3,313,024.
- Global range: 0 to 65,497. Every non-flare day peaks at or below 15,557.
- Zero values: 1,412,151 (0.8%).
- Channel 127 (overflow) mean: 289.7 counts per row.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/fermi_gbm_daily_cspec_nai_channel_counts_u16`: PASS, no warnings.
- **Verify.** `bash staging/fermi_gbm_daily_cspec_nai_channel_counts_u16/verify.sh`: "verify ok samples=72 values=176167680 bytes=352335360". verify_cspec.py is a separate parser that converts with `>128h` + 32768.
- **Local-only build.** I grepped `build.sh`, `verify.sh`, `gbm_cspec.py`, `verify_cspec.py` and `validate_download.py` for network calls and credentials: none found. Build reads only `.data/downloads`.
- **Driver logs.** The download log shows fetched=72 with size, MD5, SHA-256, HDU walk and NAXIS2 validated for every file. The build and verify logs are present.
- **Independent decode.** I wrote my own FITS walker (`/tmp/autocollect/fermi_gbm_daily_cspec_nai_channel_counts_u16/`). It is byte-equal to the stored samples on 2008-09-16, 2008-12-18 (v01), 2014-10-27, 2021-09-11 and 2026-10-15. TIME is monotonic, apart from 2 small backward steps at trigger transitions on 2021-09-11, and that day has no duplicated COUNTS rows.
- **Channel profiles.** Checked on 5 days, plus dead-channel and low-channel zero-fraction scans on all 72. Spectral shapes are physical, and dead channels appear only on the two mid-2012 days.
- **Wrap scan.** Adjacent full-accumulation rows, reset at time gaps, over every channel. Wraps are confirmed only on 2014-10-27, as described above.
- **Rights.** The downloaded FSSC policy page matches its recorded SHA-256 and contains the GBM non-proprietary sentence verbatim. I re-fetched the NASA SMD policy page: the public-trust quote is present verbatim.
- **Novelty.** `novelty.py --url` crashes on an unrelated malformed corpus URL (Invalid IPv6). I used terms-only novelty.py plus manual greps of `datasets/`, `staging/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv`:
  - No GBM-daily or CSPEC material anywhere. The `cspec` hit in the SHERLOC manifest is a substring.
  - No downstream family matches.
  - Breadth-key query: same measurement type only BATSE; same instrument line 0; same archive collection 0.
