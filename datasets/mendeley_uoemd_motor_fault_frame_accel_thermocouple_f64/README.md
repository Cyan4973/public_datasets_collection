# UOEMD-VAFCVS motor temperature channel (float64)

Native MATLAB float64 motor temperature (deg C), column 5 of variable `data`, from
every recording of the *University of Ottawa Electric Motor Dataset – Vibration and
Acoustic Faults under Constant and Variable Speed Conditions* (Mendeley Data
`msxs4vj48g` version 2, DOI 10.17632/msxs4vj48g.2, CC BY 4.0).

The dataset id is the one the autocollect driver assigned. Despite the
`frame_accel_thermocouple` wording, the recipe emits **only the temperature channel**.
Following the screener, the accelerometer and microphone columns are dropped, and the
depositors do not document the temperature sensor type.

## Source

- 8 D396 Marathon Electric 3-phase induction motors with seeded faults (SpectraQuest):
  healthy, rotor unbalance, rotor misalignment, stator winding, voltage unbalance, bowed
  rotor, broken rotor bars, faulty bearing.
- 8 speed profiles: constant 15/30/45/60 Hz, and the sweeps 15→45, 30→60, 45→15 and 60→30 Hz.
- 2 loads: unloaded (`_0`) and loaded (`_1`). 10 s at 42 kHz gives 420,000 rows × 5 columns:
  accelerometers in columns 1/3/4, microphone in column 2, temperature in column 5.
- Licence evidence: in the API JSON (`public-api/datasets/msxs4vj48g`), `data_licence.short_name = "CC BY 4.0"`
  and `url = http://creativecommons.org/licenses/by/4.0`. download.sh re-checks this
  JSON on every run.

## Acquisition

The per-file `public-files` URLs are Cloudflare-challenged. The only anonymous bulk path
is the whole-dataset zip: `public-api/zip/msxs4vj48g/download/2` answers 302 to a
300-s presigned S3 URL, 1,386,524,669 bytes, ETag `"4b3dd7cdb2609eec20dc1b75e4a7e2c8-7"`.

The zip's central directory, probed on 2026-12-24, shows that the 128 `3_MatLab_Data_Files/*.mat`
members are the **last 128 entries, stored contiguously** and followed only by the
central directory. download.sh therefore fetches a single byte suffix,
791,863,721–1,386,524,668 (594,660,948 B). It resumes across URL expiry: the URL is
re-resolved on every attempt, and the 206 status, Content-Range and ETag are checked.
`scripts/uoemd.py extract` then:

- parses the EOCD and central directory and checks every MAT entry against
  `scripts/members.tsv` (path, local-header offset, sizes, CRC-32);
- inflates each member (raw deflate) and checks the data descriptor, CRC-32 and the
  publisher sha256 from the API;
- writes `downloads/<id>/mat/<file>.mat` and deletes the suffix.

The CSV copies (about 790 MB compressed) are never fetched. `scripts/discover.py`
documents how `members.tsv` was derived.

## Conversion

`data` must be the only variable: real double, dims [420000, 5], miDOUBLE of 16,800,000 B.
The sample is bytes 13,440,000–16,800,000 of the column-major real part (MATLAB
`data(:,5)`), copied unchanged as little-endian float64. This gives 128 samples ×
420,000 values = 53,760,000 values and 430,080,000 B.

## Probe facts (6 files, both loads)

| file | min | max | distinct | mode frac |
|---|---|---|---|---|
| H_H_1_0 | 26.909945 | 30.297071 | 93 | 0.113 |
| H_H_1_1 | 25.561671 | 28.850143 | 91 | 0.147 |
| K_A_5_0 | 44.601925 | 47.989051 | 86 | 0.106 |
| F_B_8_1 | 25.890519 | 29.606492 | 96 | 0.101 |
| V_U_4_0 | 30.724572 | 33.651312 | 80 | 0.093 |
| S_W_6_1 | 25.430132 | 28.817258 | 80 | 0.139 |

- All 301 distinct values pooled from the six files lie on one affine lattice:
  0.010242425 + k × 0.032884721 °C, with a max residual of 2.3e-5 code. Loaded and
  unloaded recordings share the same lattice, so both conditions are kept as one regime.
- 0 of 120,000 probed values round-trip through float32.
- One sample compresses about 9× with zlib-9 and about 13.5× with xz.

## Caveats

- The temperature is logged at the 42 kHz DAQ rate, so this is an oversampled, jittery
  channel with EMI-like excursions of up to about 3 °C, not a smooth thermal trace.
  Each recording spans 72–117 lattice levels around its mean (realized over all 128 recordings; pooled 685 distinct values on the single lattice, max residual 3e-5 code; mode fraction 0.048–0.154).
- The values are 6-decimal roundings of ADC code × step. Integer codes could be
  recovered only through the inferred lattice, so the published doubles are kept.

## Scripts

- `download.sh`: API check, then the suffix range fetch, then member extraction and validation.
- `build.sh`: synthetic self-test, then the sample build with range, lattice and
  non-degeneracy checks. Writes `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh`: an independent MAT walker that byte-compares every sample, refits the
  lattice from scratch, and checks the full 8×8×2 grid and the manifest totals.
