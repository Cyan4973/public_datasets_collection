# PhysioNet SCG-RHC wearable patch dorso-ventral SCG accelerometer (int32)

One primary series, `scg_rhc_patch_acc_dv_i32`. It holds the complete
`patch_ACC_dv` channel of every processed record of the PhysioNet SCG-RHC
database 1.0.0 (83 right-heart-catheterization sessions, 73 heart-failure /
pulmonary-hypertension patients). The values are the publisher's stored signed
int32 WFDB format-32 codes (gain 100000 codes per mg, baseline 0), copied
unchanged. There is one sample per record.

- Source: <https://physionet.org/content/scg-rhc-wearable-database/1.0.0/>
  (DOI 10.13026/133d-pk11), files under
  `https://physionet.org/files/scg-rhc-wearable-database/1.0.0/`.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The
  project page says "Anyone can access the files, as long as they conform to
  the terms of the specified license". The release `LICENSE.txt` is the ODC-By
  text; it is pinned by sha256 and its first line is checked.
- Citation: Chan, M., Klein, L., Fan, J., & Inan, O. (2023). SCG-RHC: Wearable
  Seismocardiogram Signal and Right Heart Catheter Database (version 1.0.0).
  PhysioNet. https://doi.org/10.13026/133d-pk11

## What the signal is

A custom chest-worn patch, placed below the jugular notch in 77 of 83 sessions
according to the sidecar metadata, records ECG and triaxial acceleration. The
patients wore it during clinically indicated right heart catheterization
(RHC), some sessions with vasodilator challenge. The publisher synchronized the
patch signals with the Mac-Lab catheter system and resampled them to 500 Hz.
They are stored in one frame-interleaved WFDB format-32 `.dat` per record,
which also holds Mac-Lab ECG leads, catheter pressure and environmental
channels.

`patch_ACC_dv` is the dorso-ventral (chest-normal) axis, the classical
seismocardiogram axis. It contains:

- a gravity offset (header initial values 6.7e7 to 1.0e8 codes, i.e. 0.67 to
  1.0 g),
- respiration and posture wander,
- the cardiac vibration (the publisher suggests a 1-40 Hz band-pass to isolate
  the SCG),
- occasional motion artifacts.

Records run from 106,501 to 2,609,001 values (3.5 min to 87 min), with a median
of 688,501 values.

**Representation.** These are not raw ADC counts. The processed signals were
synchronized and resampled, so they are a fixed-point (1e-5 mg) rendering of a
processed float signal. The low digits are interpolation residue: deltas have
gcd 1 and there is no lattice. This is the archive-native, machine-facing WFDB
encoding the publisher distributes and recommends for analysis. The raw patch
data exist only as MATLAB `.mat` files under `raw_data/`, which this recipe
does not use.

## Scope and homogeneity

- All 83 records listed in `RECORDS`. Later sessions of the same patient
  (RHC2-RHC4: TRM137, TRM145, TRM158 x3, TRM159, TRM166, TRM170, TRM195,
  TRM259) are separate natural records. TRM153 has only RHC2.
- The channel count varies by record (7, 12-17, 21 or 22 signals), so
  `patch_ACC_dv` is located by name. It is signal 3 in all 83 headers, and
  its layout is pinned in `scripts/records.tsv`.
- Only `patch_ACC_dv` is emitted. The lateral and head-foot axes are sibling
  regimes of the same sensor and are deliberately not added. The patch ECG,
  humidity, ambient pressure, temperature, Mac-Lab ECG, ART/PLETH and RHC
  pressure are different materials and are not emitted either. The `.json`
  clinical sidecars (age, sex, history) are not downloaded.
- One unit and scale (gain 100000 per mg, baseline 0, required in every
  header), one rate (500 Hz), one instrument line.

Realized output: 83 samples, 69,585,583 int32 values, 278,342,332 bytes.

## Pipeline

- `download.sh`:
  1. Fetches the sha256-pinned `SHA256SUMS.txt`, `RECORDS` and `LICENSE.txt`,
     and checks that the pinned table agrees with them.
  2. Fetches the 83 `.hea` headers and checks them (sha256, nsig, nsamp,
     column, format 32, gain, units, baseline).
  3. Fetches each `.dat` resumably (`curl -C -`, stall-based
     `--speed-limit/--speed-time`, 8 records in parallel, up to 6 passes;
     PhysioNet serves about 0.2 MB/s per connection, so the full 4.14 GB pull
     takes roughly 1.5-2 h).
  4. Streams each `.dat` once. In that pass it checks the SHA-256 against the
     pin taken from `SHA256SUMS.txt`, decodes the frames as nsig
     little-endian int32 values, writes the `patch_ACC_dv` column to
     `extracted/<id>/patch_ACC_dv/<record>.i32`, and checks length == nsamp,
     first value == header initial value, and sum mod 2^16 == header checksum.
     It also writes a provenance JSON (dat sha256, column sha256, header
     fields).
  5. Deletes the `.dat`, so peak disk use is about 8 x 165 MB plus 278 MB
     instead of 4.4 GB. `SCG_RHC_KEEP_DAT=1` keeps the `.dat` files.

  A header lacking `patch_ACC_dv` would be skipped and the reason logged; none
  does in 1.0.0.
- `build.sh` (local files only):
  1. Re-checks the header sha256, the column sha256 against the provenance,
     length, init and checksum.
  2. Rejects degenerate channels: fewer than 1000 values, distinct values
     below 5%, zero-delta fraction above 0.2, more than 1% invalid codes,
     range below 65536 codes, or a series-level median max|value| below 2^24.
  3. Writes `samples/<id>/scg_rhc_patch_acc_dv_i32/<record>.bin`, the index
     and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: an independent regex header parser and a `struct` decoder.
  - Re-derives length, init, checksum and statistics.
  - Checks sample bytes against the extracted column and its download-time
    sha256.
  - Re-extracts from the `.dat` when it was kept.
  - Checks every index field, the floors, the 1 GB cap and the manifest
    totals.
- `scripts/scg_rhc.py selftest` runs a synthetic format-32 round trip and
  rejection cases (sha mismatch, checksum mismatch, wrong format, missing
  signal). It runs at the start of every download.

## Caveats

- The extraction ratio is 1/nsig (about 1/15): 278 MB kept out of 4.14 GB
  fetched. WFDB `.dat` files cannot be column-projected server-side, and
  there is no leaner public source of this channel.
- `tools/autocollect/novelty.py --url` crashes on these physionet.org URLs
  (`ValueError: Invalid IPv6 URL`, a tool bug), so URL dedup was done by grep
  instead (no hits). The nearest family is `physionet_cebsdb_scg_i16`: 16-bit,
  a Biopac/LIS344ALH accelerometer at 5 kHz, range-normalized, a different
  source and instrument.
- The screener measured the Strict v2 margin to the nearest 32-bit family as
  thin (fdist about 0.17 against the 0.15 threshold).
