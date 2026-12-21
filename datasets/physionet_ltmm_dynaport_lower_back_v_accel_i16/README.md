# PhysioNet LTMM: 3-day lower-back vertical acceleration (int16, one gain group)

Source: [Long Term Movement Monitoring Database 1.0.0](https://physionet.org/content/ltmm/1.0.0/)
(PhysioNet, doi:10.13026/C2S59C), licensed under the Open Data Commons Attribution License v1.0.
Original study: Weiss A, Brozgol M, Dorfman M, Herman T, Shema S, Giladi N, Hausdorff JM,
Neurorehabil Neural Repair 2013, doi:10.1177/1545968313491004.

## What is collected

Older adults living in the community wore a 3D accelerometer and gyroscope
(DynaPort class) on the lower back for about 3 days of daily living. Each
top-level WFDB record holds 6 signals at 100 Hz in format 16: v/ml/ap
acceleration and yaw/pitch/roll angular velocity.

This recipe keeps **only signal 0 (v-acceleration)**, and only from the
**11 records whose header gives it the exact token `5463.8346(16)/g`**:

CO002, CO035, CO036, CO037, CO039, CO040, CO044, FL004, FL033, FL035, FL036

- One sample per record, holding the full stored int16 code sequence. That is
  25.7-27.0 M values per sample, 290,763,849 values (581,527,698 bytes) in
  total.
- No scaling: g = (code - 16) / 5463.8346.
- The code lattice is coarse. Consecutive deltas are almost all multiples of 16,
  and long still periods take only a handful of distinct codes.

### Why only one gain group

All 71 headers were fetched, and 46 distinct `gain(baseline)` tokens appear on
the v-acceleration line. Gains range from 5463.8346 to 17233.3888 codes/g.
Different gains are different code lattices, so mixing them would break
homogeneity. The 11 records at 5463.8346(16)/g tie for the largest group. The other
11-record group at 16943.7565(-136)/g is excluded; it could become its own
family. download_check re-derives the selection from all 71 headers and fails if
it changes.

### Why only one channel

- The ml/ap acceleration axes are symmetric siblings of the vertical axis.
- The gyro channels measure a different quantity, and in probes they are dense
  noise (zlib about 1.4).

### Personal data

The headers carry `#Age`/`#Sex` comment lines; these are never copied into the
outputs. The clinical spreadsheets are never fetched.

## Scripts

- `download.sh` fetches:
  - `SHA256SUMS.txt` (pinned)
  - all 71 top-level `.hea` files
  - the 11 kept `.dat` files (about 3.49 GB). They are resumable with
    `curl -C -`, stall-bounded, and promoted only on an exact size and SHA-256
    match.
  - the license landing page, which must contain the license needles.

  Then `scripts/ltmm_download_check.py` checks:
  - the SHA256SUMS lines
  - the re-derived selection
  - each header's geometry
  - `.dat` size = 12 × frames
  - the first value = the header initial value
- `build.sh` re-runs the download check and then runs `scripts/ltmm_build.py`:
  - It streams each `.dat` in 12 MiB chunks, `array('h')`, and slices `[0::6]`.
  - It writes `samples/<id>/ltmm_lower_back_v_accel_i16/<rec>.bin`.
  - It checks the value count, the first value and the 16-bit checksum against
    the header.
  - It computes statistics: distinct codes, mode share, zero-delta share,
    multiple-of-16 delta share, and the count of WFDB invalid values (-32768).
  - It fails on degenerate or off-lattice records, and logs a fill warning when
    the mode share is ≥ 0.80.
- `verify.sh` runs `scripts/ltmm_verify.py`:
  - It has an independent decoder (`struct.iter_unpack('<h10x')`) and its own
    header parsing.
  - It compares samples byte by byte and recomputes every index field and
    ingest stat.
  - It re-applies the same thresholds and checks the manifest totals and stray
    files.

`scripts/ltmm_pins.py` holds every pinned size and hash. It was generated on
2026-12-21 from the release `SHA256SUMS.txt` and the 71 headers.

## Caveats

- **Novelty:** the modality is not new. Several body-worn accelerometer families
  already exist, e.g. `zenodo_newcastle_geneactiv_wrist_accel_i16`. The
  distinction is in the bytes: a single axis, a 16-code delta lattice, and
  multi-day day/night regimes. Strict v2 decides; do not change the channel or
  gain group to escape a flag.
- **Download overhead:** the download is 6× the kept bytes, because all
  6 channels are interleaved in each `.dat`. No per-channel product exists.
- **Lattice drift:** within a record the residue mod 16 drifts slowly, from the
  vendor-to-WFDB rescaling. Values are therefore not an exact multiple-of-16
  grid; only the deltas are.
