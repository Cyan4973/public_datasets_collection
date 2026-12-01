# PhysioNet CVES head-up-tilt TCD MCA velocity int16 development

## Outcome

Accepted `physionet_cves_hut_tcd_mca_velocity_i16` from the immutable
PhysioNet release *Cerebral Vasoregulation in Elderly with Stroke* (CVES)
1.0.0, after two repair cycles:

1. Restrict to one TCD output regime: records s0064–s0295, 10-sample envelope hold.
2. Add a window-median condition that rejects channels with intermittent
   probe-loss dropout.

This is the corpus's first transcranial-Doppler material at any width. The
signal is the analog spectral-envelope output of a 2 MHz TCD system
insonating the right (`mcar`) and left (`mcal`) middle cerebral arteries,
sampled at 500 Hz by LabVIEW during a head-up-tilt test. Novelty is labelled
`new_quantity`: the corpus already holds pulsatile clinical hemodynamic
waveforms (ABP, PPG, ICP), but no cerebral blood-flow velocity. The measured
breadth verdict is OK; the nearest family is `physionet_cebsdb_scg_i16` at
0.0971.

## Source and rights

- Source: the official anonymous PhysioNet S3 mirror
  `https://physionet-open.s3.amazonaws.com/cves/1.0.0/`, group
  `data/head-up-tilt/`.
- Fetched: 36 `.hea` files (29,896 B, pinned by size and SHA-256) and 36
  interleaved `.dat` files (845,727,620 B, pinned by size and S3 ETag), plus
  `SHA256SUMS.txt`, `RECORDS` and the conversion notebook (all hash-pinned).
- Integrity: WFDB initial values and checksums of all 360 signals are
  validated.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The
  project page states "Anyone can access the files, as long as they conform to
  the terms of the specified license." The view-license page carries the
  ODC-By text. Both pages are saved and checked at download time.
- Citation: Novak et al., Stroke 41(1):61-66 (2010); dataset DOI
  10.13026/C2DW96; standard PhysioNet citation.
- Privacy: de-identified recordings. Headers carry no comments,
  `subjects.csv` is not fetched, and only the two MCA channels are emitted.

## Shape and conversion

Each natural record is one complete MCA channel of one head-up-tilt
recording: 11–55 min at 500 Hz, emitted as a 1-D LE int16 sample. The values
are the publisher's WFDB format-16 stored codes, unchanged.

The conversion notebook shows that mcar and mcal were written uncalibrated
from big-endian float32 LabVIEW files by
`wfdb.wrsamp(fmt=['16']*10)`, which auto-scales each channel to about
±32767. The codes are therefore a per-channel affine rescale of 16-bit ±10 V
DAQ voltages, not raw ADC counts. This is disclosed, and gain, baseline and
`daq_step_codes` (2.485–7.000 codes per DAQ step) are recorded per sample.
The same representation was accepted for `physionet_charis_icp_i16` and
`physionet_cebsdb_scg_i16`.

Scope:

- s0305–s0402 use a different TCD output setup (about 4-sample hold, gains
  25,605–159,774) and are not collected.
- A pinned regime assertion (gain in [8,000, 25,000); jump-autocorrelation
  hold = 10) is enforced on every kept channel, separately in build and in
  verify.

Activity rule: a full 60 s window is active when its 5th–95th spread is at
least 100 DAQ steps AND its median is at least 328 DAQ steps (about 0.1 V)
above 0 V. A channel is kept when at least 3/4 of its windows are active and
it has at least 256 distinct codes. Both spreads and medians are bimodal, so
no window is borderline.

## Accepted output

- Records considered: 36. Channels considered: 72.
- Channels excluded: 17, pinned in `EXPECTED_EXCLUDED`:
  - 15 flat at 0 V, with near_zero_volt_fraction 0.995–1.000;
  - s0205 mcar (15/42 active) and s0204 mcal (29/41), excluded for
    intermittent dropout.
- Primary samples: 55 (25 mcar, 30 mcal) from 34 records.
- Primary values: 66,482,718. Primary bytes: 132,965,436.
- Sample size: minimum 343,300, median 1,240,937, maximum 1,650,850 values.
- Kept windows: 2,188, of which 2,152 are active. All 36 dropout windows sit
  within ±20 mV of 0 V.
- Near-0 V values: 3.9% overall. The largest per sample are s0230 mcar
  (0.374) and s0240 mcar (0.283); both are disclosed per sample.
- Aggregate sample SHA-256:
  `3ccc8fbf8815542f38a1b6b922bbf99b61d2e98abf23ea8afbaa5f9cfd1cf116`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run myself; it passed. The independent decoder reproduced all
  55 samples byte for byte, all index fields, the 17 exclusions and the
  manifest totals.
- Bytes, inspected with stdlib `array`/`struct` on all 55 samples:
  - 55 unique SHA-256s.
  - A content-defined 40-gram scan in DAQ units found no shared k-grams
    between any pair of samples, so there are no duplicate recordings.
  - The s0064 mcar excerpt is a 10-sample staircase. Per-hold voltages trace
    cardiac cycles: systole about 3.0 V, diastole about 0.9–1.2 V, about
    0.9 s period.
  - No −32768 invalid codes; 948–4,520 distinct codes; 5–16% zero deltas.
  - Dropout stretches are noisy (±~70 codes), not fill. The largest
    single-code share is 3.8% (s0240 mcar).
- Conversion: the notebook's head-up-tilt cell confirms no calibration on
  mcar/mcal and the per-channel auto-scaling.
- Rights: both license pages were read. The access policy is open and the
  license is ODC-By 1.0. No credentials appear in any script. `build.sh` makes
  no network calls.
- Novelty: `novelty.py` URL and term matches hit only this staging recipe and
  unrelated terms (`nvd_cves_recent`; the ULM mouse IQ). There are no
  downstream matches. Type and instrument queries return 0 matches.
- Download currency: `download.sh` (mtime 17:55) is older than the driver's
  last download run (18:32, check ok).
