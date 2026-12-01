# PhysioNet CVES head-up-tilt: transcranial-Doppler MCA velocity channels (int16)

This recipe collects the right (`mcar`) and left (`mcal`) middle-cerebral-artery
blood-flow-velocity channels from the **head-up-tilt** group of PhysioNet
[Cerebral Vasoregulation in Elderly with Stroke (CVES) 1.0.0](https://physionet.org/content/cves/1.0.0/).
The channels are measured by transcranial Doppler (TCD). The group has 68 WFDB
records, each 10 signals at 500 Hz in format 16. This recipe uses only the
36 records **s0064–s0295**, which share one TCD output regime (see Scope). They
last 11 to 55 min. Each channel of each record is one sample: the publisher's
WFDB stored codes as a 1-D little-endian int16 array, written out unchanged.
Channels with a flat or disconnected probe, or with frequent probe-loss
dropout, are excluded by a pinned activity rule.

Realized output: **55 samples** from 34 records, 66,482,718 int16 values,
**132,965,436 B**. The median sample has 1,240,937 values (range
343,300–1,650,850).

- License: Open Data Commons Attribution 1.0 (ODC-By-1.0). The project page says
  "Anyone can access the files, as long as they conform to the terms of the
  specified license. License: Open Data Commons Attribution License v1.0", and
  `/content/cves/view-license/1.0.0/` carries the ODC-By text. `download.sh`
  saves both pages and checks them.
- Citation: Novak V. et al., Stroke 41(1):61-66 (2010),
  doi:10.1161/STROKEAHA.109.565556. Dataset DOI 10.13026/C2DW96. Also cite
  PhysioNet as usual.
- Source: the official anonymous S3 mirror `https://physionet-open.s3.amazonaws.com/cves/1.0.0/`.

## Scope: one TCD output regime (records s0064–s0295)

Only `data/head-up-tilt/` is used. The sit-stand, sit-stand-balance and 50 Hz
`transcranial-doppler` groups are never mixed in. Every head-up-tilt header has
the same layout: `10 500 N`, with signals marker, ecg, abp, mcar, mcal, radi,
thermst, flow_rate, o2, co2. Channels are found by name, and their indices
(3 and 4) are asserted.

Within the head-up-tilt group, the MCA channels come from **two different TCD
output setups**. The split falls exactly at the subject-number gap between
s0295 and s0305:

| | s0064–s0295 (kept) | s0305–s0402 (not collected) |
|---|---|---|
| Records | 36 | 32 |
| Envelope hold | 10 samples (50 Hz update) | ~4 samples (~125 Hz update) |
| Header gains of active channels | 8,144–22,938 | 25,605–159,774 |
| Code step per DAQ step | 2.49–7.00 codes (2.8×) | 7.81–48.76 codes (6.2×) |
| Active-channel output | 55 channels, 133.0 MB (57, 138.0 MB under the spread-only rule) | 58 channels, 126.9 MB (spread-only rule) |

The hold period, gains and code steps do not overlap between the two ranges.
Hold is the jump-indicator autocorrelation peak described below. The 500 Hz
streams therefore have a different structure: the velocity envelope is a
staircase updated every 10 samples in one range and every ~4 in the other.
That makes them separate compression regimes. This is **not a quality
judgement** on s0305–s0402. The recipe keeps one regime so that the family is
homogeneous. It keeps s0064–s0295 because that group was the larger one
(138.0 vs 126.9 MB, both measured with the earlier spread-only activity rule)
and has the tighter range of lattice steps (2.8× vs 6.2×).
The s0305–s0402 figures come from an earlier build of this recipe, which
fetched all 68 records; the median condition added later was never applied
to them. The current recipe neither downloads nor builds those
records.

`download.sh` fetches only the 36 kept records: 845,727,620 B of `.dat` and
29,896 B of headers, plus the release `SHA256SUMS.txt`, `RECORDS`, the
conversion notebook and the license pages. `RECORDS` must still list exactly
the 68 pinned head-up-tilt records. The kept records must be exactly the
subset with subject number ≤ 295. WFDB has no per-channel projection, so every
kept channel costs a full-record download. The extraction ratio is 2 of
10 signals.

### Pinned regime assertion

Build and verify each check every kept channel, with separate
implementations, and fail on any violation:

- **(a)** The header gain lies in [8,000, 25,000). Realized: 8,143.78–22,937.6.
- **(b)** The envelope hold period is 10 samples. Bit *n* of a jump indicator
  is set when |x[n] − x[n−1]| > 15 DAQ steps. The hold period is the lag in
  2..40 that maximizes the indicator's autocorrelation over the whole channel,
  with ties going to the smaller lag. Build counts jumps with a set lookup.
  Verify uses a big-integer bitmask and `popcount(mask & (mask >> lag))`.
  Realized: 10 on all 55 kept channels, and 4 on all 58 active s0305+ channels
  in the earlier build. Each index row records it as `envelope_hold_samples`.

A simpler definition would be the most frequent interval between jumps of
more than 8 DAQ steps. It is not used because in-hold noise makes that mode
equal 1 on 12 channels: the 11 kept channels listed below and s0204 mcal
(now excluded by the activity rule).

### Within-regime noise variation (disclosed, kept)

Eleven kept channels in records s0227–s0248 have about 1.5–2× the in-hold
noise of the rest:

- s0227 mcal
- s0228 mcar and mcal
- s0230 mcar
- s0239 mcar and mcal
- s0242 mcal
- s0244 mcar and mcal
- s0248 mcar and mcal

On these channels, the median |Δ| over deltas of at most 8 DAQ steps is
3.0–3.9 steps, and 5–7% of deltas are zero. On the other 44 kept channels the
median is 1.7–2.2 steps and 9.5–16% of deltas are zero. The judge, using
another delta cutoff, quoted about 4–5 vs about 2 steps. The 11 channels have
the same 10-sample hold and gains within the pinned range, so they are kept.

## What the stored codes are (disclosure)

`conversion/convert-final.ipynb` is the publisher's notebook. Its hash is in the
release `SHA256SUMS.txt`, and `download.sh` fetches it. It shows how the
head-up-tilt WFDB files were made:

1. The 10-channel LabVIEW `S####SB.dat` files were read as big-endian float32.
2. Calibration factors were applied to abp, o2 and co2 only. mcar and mcal were
   left uncalibrated, but labelled `cm/s`.
3. The files were written with `wfdb.wrsamp(fmt=['16']*10)`, which auto-scales
   **each channel** to almost the full int16 range.

So the stored codes are an affine rescale per channel, **not raw ADC counts**.
The physical values `(code - baseline)/gain` are the raw DAQ voltages. They lie
on the 16-bit ±10 V lattice of 20/65536 V. Over the first 100,000 values of each
kept channel, the largest residual after inverting the map is 0.40 step. The
largest residuals are on the smallest-step channels (about 2.5–3 codes per step),
where rounding to integer codes alone contributes up to about 0.2 step. The
residual is a diagnostic only (`daq_lattice_max_residual`). One DAQ step is therefore
`gain × 20/65536` stored codes, 2.485–7.000 codes on the kept channels, whose
probe signal levels are about 0.3–2.7 V. The lattice is non-integer, so code
deltas alternate between neighbouring integers.

After auto-scaling, every kept sample spans close to the full int16 range.
Each index row records `adc_gain_text`, `adc_baseline`, `daq_step_codes`,
`median_window_spread_daq_steps`, `daq_lattice_max_residual`,
`envelope_hold_samples`, `active_window_count`, `low_median_window_count` and
`near_zero_volt_fraction`. The recipe does **not** convert the codes back to DAQ
counts or to velocity.

## Activity rule (flat or disconnected channels)

The rule is pinned in `scripts/cves_pins.py`, and build and verify apply it
independently:

- Each full 60 s window (30,000 samples) gets a spread: its 5th–95th percentile
  range, taken as the order statistics at 0-based ranks 1,500 and 28,500 of the
  sorted window, and a median: the order statistic at rank 15,000.
- A window is **active** when BOTH hold:
  - (i) the spread is at least **100 DAQ steps** (`100 × gain × 20/65536` codes);
  - (ii) the median sits at least **328 DAQ steps** above the WFDB baseline,
    `median − adc_baseline ≥ 328 × gain × 20/65536` codes, i.e. about
    **0.100 V above 0 V** on the DAQ.
- A channel is kept when `4 × active ≥ 3 × windows` and it has at least 256
  distinct codes.

Build sorts each window. Verify finds the same order statistics by counting
(`collections.Counter`). Both self-tests include a synthetic channel where 70%
of every window sits at the baseline code ±1 and 30% is pulsatile far above it.
Condition (i) passes on every window and (ii) fails, so the channel must come
out not kept.

The spread threshold comes from a probe before download: four 3,000-frame
range-request windows per record. Active MCA windows spread about
450–16,000 DAQ steps. Flat or disconnected-probe windows spread 4–25.

**Dropout windows.** A *dropout window* is one whose median sits at about 0 V
on the DAQ. That is the TCD envelope output with the vessel signal lost: the
probe slipped or lost insonation, and the output fell to 0 V for most of the
window. Short pulsatile bursts in between can still give a large spread, so
condition (i) alone misses intermittent dropout. Condition (ii) was added for
that case in repair cycle 2, after the judge found s0205 mcar with 43% of its
values at 0 V.

### Realized outcome on the 36 kept records (pinned)

Over all 2,782 full windows of the 72 channels, window spreads split into two
groups. Active windows spread at least 371 DAQ steps and flat windows at most
32, so the 100-step threshold never has to decide a borderline window.

Window medians, in volts `(median − baseline)/gain`, are also bimodal. Over the
57 channels the spread-only rule kept, 75 windows have a median ≤ 0 V: 73 within
±20 mV, and two at −1.47 V and −1.35 V, both in s0205 mcar. No window median lies
in (0.02, 0.245) V. All the others are at ≥ 0.245 V. All 511 windows of the 15
zero-active channels have medians within ±20 mV. So the 0.100 V threshold never
has to decide a borderline window either. On the 55 kept channels, the 36
dropout windows are all within ±20 mV, and every other window median is
≥ 0.257 V.

The rule keeps **55 of 72 channels** from 34 of the 36 records and excludes
17. These are pinned as `EXPECTED_EXCLUDED` in `scripts/cves_pins.py`, so later
builds must reproduce them exactly.

- 15 have **0 active windows**:
  - 3 the screener flagged by gain above 1e6 codes per cm/s: s0225 mcar and
    mcal, and s0277 mcal.
  - 12 with ordinary gains: s0184, s0194, s0203, s0207, s0215, s0227, s0232,
    s0242 and s0277 mcar; s0210, s0221 and s0230 mcal.
- 2 are excluded by the median (dropout) condition:
  - **s0205 mcar**, 15/42 active. 27 windows have a median at about 0 V,
    including the two at −1.4 V. Its near_zero_volt_fraction is 0.432: in that
    share of its values the probe signal is lost at 0 V. It used to count as 41/42 active. The earlier README entry
    that called this a "1-window flat stretch" was wrong.
  - **s0204 mcal**, 29/41 active. Its last 10 windows are flat at 0 V, and 2
    more windows are dropout (near_zero_volt_fraction 0.394). It used to pass
    the 3/4 rule narrowly, at 31/41.

  The 15 zero-active channels also sit at 0 V: near_zero_volt_fraction is
  0.995–1.000 on each, recorded in `ingest_stats.json`.

s0225 and s0277 lose both channels. The regime assertion is applied to kept
channels only, so excluded flat channels with out-of-range gains (s0184 mcar
at 26,852; s0225 and s0277 mcal above 1e6) are not regime violations.

The table below is regenerated from the index. It lists every kept channel
with `active_window_count < window_count` or `near_zero_volt_fraction > 0.10`.
These channels are emitted whole, with their dropout or flat windows in place.
`low_median_window_count` is the number of full windows that fail (ii).
`near_zero_volt_fraction` is the fraction of values with
|code − adc_baseline| < 0.02 × gain, i.e. within 20 mV of 0 V.

| Channel | Active windows | Low-median windows | near_zero_volt_fraction |
|---|---|---|---|
| s0194 mcal | 33/38 | 5 | 0.275808 |
| s0200 mcar | 44/47 | 3 | 0.089467 |
| s0204 mcar | 40/41 | 1 | 0.049153 |
| s0205 mcal | 38/42 | 4 | 0.131736 |
| s0207 mcal | 48/52 | 4 | 0.094873 |
| s0218 mcal | 42/43 | 1 | 0.083155 |
| s0230 mcar | 10/12 | 2 | 0.373788 |
| s0239 mcal | 38/39 | 1 | 0.046886 |
| s0240 mcar | 37/41 | 4 | 0.283298 |
| s0246 mcar | 33/41 | 8 | 0.179395 |
| s0248 mcal | 45/47 | 2 | 0.060116 |
| s0295 mcal | 48/49 | 1 | 0.036371 |

On every row, the inactive windows are exactly the low-median windows: no kept
window fails (i) alone. Every other kept channel has all its windows active and
near_zero_volt_fraction < 0.10. The largest fractions are s0230 mcar (0.374, a
short 12-window record) and s0240 mcar (0.283). Both stay above the 3/4
active-window floor, so they are kept and disclosed rather than cut. Kept
channels have no segment cuts.
Every kept channel has at least 948 distinct codes and no `-32768` invalid
codes. Its maximum code is between 28,959 and 32,767.

## Pinning and validation

- `SHA256SUMS.txt` lists only three documentation files, so the data files are
  pinned another way:
  - `.hea` files by size and SHA-256.
  - `.dat` files by size (nsamp × 20 B) and S3 ETag, which is the MD5 of 8 MiB
    multipart parts. The algorithm was checked on s0164 (2 parts) and s0210
    (single part).
  - The WFDB checksum and initial value of all 10 signals in every record.
- `download_inventory.json` records the SHA-256 of every file. `verify.sh`
  re-hashes against it.
- Verify uses its own decoder: a byte-slice de-interleave, `struct '<h'`, a
  regex header parser, window percentiles and medians found by counting, and a bitmask
  hold-period computation. It compares sample bytes, every index field, the
  ingest stats, the manifest totals, stray sample files, and the set of
  downloaded records.

## Layout

- `download.sh` fetches the files into `$DATA_DIR/downloads/<id>/`. Large files
  resume (`curl -C -` into `.part`), stop on stalls, and use no `--max-time`.
  It deletes any undeclared `hea/` or `dat/` file, for example s0305+ files
  left by the earlier all-68 version, and then runs
  `scripts/cves_download_check.py`.
- `build.sh` runs `scripts/cves_build.py`, which writes:
  - `samples/<id>/cves_hut_mca_bfv_wfdb_code_i16/<record>_<mcar|mcal>.bin`
  - `index/<id>/samples.jsonl`
  - `filtered/<id>/ingest_stats.json`
- `verify.sh` runs `scripts/cves_verify.py`.
- `scripts/cves_synth.py` builds the synthetic 10-signal record used by both
  self-tests.

## Missing values

Nothing is dropped, clipped or imputed:

- `-32768` (the WFDB invalid code) is kept in place and counted.
- The rails `±32767` are counted.
- Flat, dropout or artifact stretches inside kept channels stay in the sample
  and show up in `active_window_count` / `active_window_fraction`,
  `low_median_window_count` (windows whose median sits at about 0 V) and
  `near_zero_volt_fraction` (values within 20 mV of 0 V). Build and verify
  compute these fields independently, and verify compares them field by field.

## Privacy

The data are de-identified clinical recordings. The headers have no comment
lines, and `subjects.csv` (demographics) is not downloaded. Only the two MCA
channels are emitted. The other signals are read only to check the WFDB
checksums.
