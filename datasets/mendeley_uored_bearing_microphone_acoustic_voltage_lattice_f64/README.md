# UORED-VAFCLS drive-end bearing microphone (float64)

Native MATLAB float64 microphone output (V), column 2 of the single data matrix,
from 58 of the 60 raw recordings of the *University of Ottawa Rolling-element Dataset –
Vibration and Acoustic Faults under Constant Load and Speed conditions* (Mendeley
Data `y2px5tg92h` version 5, DOI 10.17632/y2px5tg92h.5, CC BY 4.0). The dataset is
described in Sehri, Dumond & Bouchard, *Data in Brief* 49:109327 (2023), PMC10331275.

## Source

- 20 test bearings on a constant-speed rig, nominal 1750 rpm, 400 N radial load.
  The ball-fault runs are unloaded (paper; load marker 0).
- 20 healthy recordings `H_<1..20>_0`. Each of the four fault types has 5 bearings:
  inner race `I_1..5`, outer race `O_6..10`, ball `B_11..15` and cage `C_16..20`.
  Every fault bearing is recorded as developing (`_1`) and faulty (`_2`), so there are
  60 recordings in all.
- 10 s at 42 kHz (NI USB-6212) gives one MAT variable per file, named like the
  file stem: a 420000 × 5 double matrix. According to the paper the columns are
  accelerometer (m/s²), acoustic (V), speed (rpm), load (N) and temperature (°C).
  In the files, columns 3 and 4 hold a single value in row 0 and zeros below it.
- The microphone is a PCB 130F20 placed within 2 cm of the drive-end test bearing,
  supported independently of the motor (paper).
- Licence evidence: in the API JSON (`public-api/datasets/y2px5tg92h`), `data_licence.short_name = "CC BY 4.0"`
  and `url = http://creativecommons.org/licenses/by/4.0`. `version = 5` and
  `doi.id = 10.17632/y2px5tg92h.5`. download.sh re-checks all of these on every run.

## Acquisition

The per-file `public-files` URLs are Cloudflare-challenged. The only anonymous bulk path
is the whole-dataset zip: `public-api/zip/y2px5tg92h/download/5` answers 302 to a
300-s presigned S3 URL. The object is 3,237,699,953 bytes, ETag `"638560a4d0ada33b829ebef9cb8ff75a-155"`,
Last-Modified 2023-10-13.

The zip is a plain (non-zip64) archive of 182 entries. Its central directory, probed
on 2026-12-25, shows that the 60 `3_MatLab_Raw_Data_Files (.mat)/*/*.mat` members are the
**last 60 entries, stored contiguously** from byte 2,937,095,533 and followed only by
the central directory. download.sh therefore fetches one byte suffix of 300,604,420 B.
It resumes across URL expiry: the URL is re-resolved on every attempt, and the 206
status, Content-Range and ETag are checked. `scripts/uored.py extract` then:

- parses the EOCD and central directory and checks every MAT entry against
  `scripts/members.tsv` (path, local-header offset, sizes, CRC-32);
- inflates each member (raw deflate) and checks the data descriptor, the CRC-32 and the
  publisher sha256 from the API;
- writes `downloads/<id>/mat/<file>.mat` and deletes the suffix.

The two spectrogram PNG zips (about 1.79 GB) and the CSV/XLSX copies are never fetched.
`scripts/discover.py` documents how `members.tsv` was derived. The download is
300.6 MB; on disk it peaks at about 603 MB while the suffix and the extracted members
coexist, and settles at 302.6 MB.

## Conversion

The single variable must be named like the file stem: real double, dims [420000, 5],
miDOUBLE of 16,800,000 B. The sample is bytes 3,360,000–6,720,000 of the column-major
real part (MATLAB `<stem>(:,2)`), copied unchanged as little-endian float64.

Two healthy recordings are excluded (see below). That leaves 58 samples × 420,000
values = 24,360,000 values and 194,880,000 B: 18 healthy recordings plus 40 fault
recordings (4 types × 5 bearings × developing/faulty).

## Full build facts (all 60 files)

- 58 files are zero-centred, with |mean| < 0.053 V. All of their values lie on one affine
  lattice. verify.sh re-fits it from scratch over the 2,769 pooled distinct values:
  step 3.287723e-4 V, offset 6.79e-5 V, max residual 0.002 code. Codes span
  -2003..2043, and each file has only 2–6 samples at its min and max, so nothing is
  clipped. Distinct levels per file run from 132 (H_10_0) to 2,479 (I_2_1).
- **Excluded: H_2_0 and H_19_0.** Both are healthy recordings whose microphone column
  sits on a large DC offset. H_2_0 has mean +1.707 V and range 1.405–2.044 V; above
  about code 4300 it also drifts slightly off the common lattice (residual up to 0.013
  code), which is what stopped the first build. H_19_0 has mean +0.415 V and range
  0.283–0.583 V; it is on the lattice. Both look like a DC-biased microphone or DAQ
  input, not acoustic signal: no other file's mean exceeds 0.053 V. Mixing them in
  would add a separate offset regime with different exponent and high-mantissa bytes.
  They are pinned by name (`EXCLUDE` in `scripts/uored.py`, `EXCLUDED` in
  `scripts/verify_samples.py`). Build and verify both confirm that each still shows
  |mean| ≥ 0.25 V, and that every emitted file has |mean| ≤ 0.1 V. Their sha256 and
  structure are still validated. The reasons and statistics are recorded in
  `filtered/<id>/build_stats.json`.
- Strict v2 (`zlsim.py gate` on this recipe, all 58 samples): verdict **OK**,
  best_bf 10.04, gap −1.2%, no redundant series, no sibling clones. Nearest:
  dandi_002010 mouse gait EMG (fdist 0.289, d_bf 0.31, not a clone), then dandi_001044
  rat LFP (fdist 0.311, d_bf 0.42) and beijing air_dewp (fdist 0.321, d_bf 0.12,
  c_top3 0.41).

## Probe facts (5 files, one per fault class)

| file | rpm / load marker | min V | max V | distinct | mode frac | lattice codes | zlib-9 | xz |
|---|---|---|---|---|---|---|---|---|
| H_15_0 | 1720 / 400 | -0.086399 | 0.101987 | 565 | 0.007 | -263..310 | 6.35× | 11.3× |
| I_1_1 | 1819 / 400 | -0.296813 | 0.373224 | 1553 | 0.003 | -903..1135 | 3.74× | 6.0× |
| O_7_2 | 2190 / 400 | -0.144921 | 0.132563 | 633 | 0.011 | -441..403 | 5.16× | 8.0× |
| B_13_2 | 1725 / 0 | -0.129140 | 0.173331 | 849 | 0.005 | -393..527 | 4.34× | 7.1× |
| C_17_1 | 1800 / 400 | -0.622627 | 0.582653 | 2438 | 0.002 | -1894..1772 | 3.31× | 5.2× |

- All 2,439 distinct values pooled from the five files lie on one affine lattice,
  6.788e-5 + k × 3.287722591e-4 V, with a max residual of 0.002 code (the 6-decimal
  rounding). That is a 16-bit ADC code width (about ±10.8 V full scale). The probe
  codes stay below |1900|, so nothing is clipped: each file has only 1–2 samples at
  its min and max.
- 0 of the 6,038 per-file distinct values round-trip through float32.
- Strict v2 probe on the 5 files (`zlsim.py gate` on a scratch recipe): verdict **OK**,
  best_bf 8.88, gap −2.6%. Nearest family: dandi_002010 mouse gait EMG
  (fdist 0.265, d_bf 0.19, not a clone). Against the screener's named families:
  mendeley_kaist_scadas bearing microphone fdist 0.65 (d_bf 0.79);
  mendeley_uottawa varspeed encoder fdist 0.49 (d_bf 0.16);
  physionet_cogwear Muse-S EEG fdist 0.76; dandi_001211 body accelerometer fdist 1.29.

## Caveats

- **The card claimed a constant 1720 rpm and 400 N; that is wrong.** The row-0 speed
  marker varies between recordings (1720–2190 rpm on probes, around the nominal
  1750). The ball-fault runs are unloaded (load 0), as the paper states. These are
  operating-condition metadata of the same measurement chain, and the microphone
  lattice is identical across them, so they do not split the regime (only the two DC-offset files are excluded). The
  markers are recorded per sample in the index (`speed_marker_rpm`, `load_marker_n`).
- The amplitude and distinct-level count grow with fault severity (565 to 2438 levels
  on probes). That is the natural population variable, not a gain change: the code
  width is the same in every file.
- The values are 6-decimal roundings of ADC code × step. Integer codes could be
  recovered only through the inferred lattice, so the published doubles are kept, as
  in the accepted mendeley_uoemd recipe.
- Same lab as mendeley_uoemd (motor dataset msxs4vj48g, temperature column only) and
  mendeley_uottawa_bearing_varspeed (v43hmbwxpm, encoder). This is a different deposit,
  and it is the first microphone channel collected from this lab.

## Scripts

- `download.sh`: API check, then the suffix range fetch, then member extraction and validation.
- `build.sh`: synthetic self-test, then the sample build with lattice, marker,
  clipping and non-degeneracy checks. Writes `index/<id>/samples.jsonl` and
  `filtered/<id>/build_stats.json`.
- `verify.sh`: an independent MAT walker that byte-compares every sample, re-checks the
  markers, refits the lattice from scratch over all pooled values, re-checks the DC
  limit and the two exclusions, and checks the 58-recording grid and the manifest totals.
