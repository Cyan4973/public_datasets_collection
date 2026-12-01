# PhysioNet CEBS seismocardiogram int16 development

## Outcome

Accepted `physionet_cebsdb_scg_i16`. It is the seismocardiogram (SCG) channel of PhysioNet's CEBS database v1.0.0 (Combined measurement of ECG, Breathing and Seismocardiograms), kept as the release's native WFDB format-16 signed-int16 stored codes. There is one sample per distinct 5-minute session recording.

SCG is the chest-wall acceleration caused by cardiac mechanical activity. No CEBS or seismocardiogram material exists in any local or downstream layer. The modality, accelerometer waveforms (`inertial_vibration`), is already represented at 16 bits, so this is new content in a known modality, not a new modality. Measured breadth is OK: the nearest family is downstream `bidmc_pleth_adc_i16` at distance 0.1109.

## Source and rights

- Source: https://physionet.org/content/cebsdb/1.0.0/ (DOI 10.13026/C2KW23), fetched from the anonymous official mirror `https://physionet-open.s3.amazonaws.com/cebsdb/1.0.0/`.
- Pinning: `SHA256SUMS.txt` (185 entries) is pinned at sha256 `75db8c9b809ef307aabeff2c0d1b780e1bb80d4df1044272ba0f980ed06f205e`. Through it, `RECORDS` and every `.hea`/`.dat` file are pinned too.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The project page states "Anyone can access the files, as long as they conform to the terms of the specified license" and "License: Open Data Commons Attribution License v1.0". `download.sh` fails if that wording disappears.
- Safety: the recordings are de-identified, from 20 presumed healthy volunteers.
  - `info.txt` (age, sex, lifestyle) is not downloaded.
  - Only the SCG waveform is emitted: no ECG, RESP, `.atr` annotations or header comments.

## Shape and conversion

- **Records.** The release lists 60 records: b001–b020 (5-min basal), m001–m020 (~50-min music) and p001–p020 (5-min post-music).
  - In `SHA256SUMS.txt`, b002.dat–b020.dat carry the same hash as p002.dat–p020.dat. All 19 duplicate-hash groups are exactly these b/p pairs.
  - The shared data matches the WFDB checksums of the p headers, not the b headers, so the original basal recordings of subjects 2–20 are not in the release.
  - The shared content is taken once, under the p name. b001 is unique and kept.
- **Why the m records are excluded.** Their headers declare SCG gains of 32.77–1815 codes/mV, against 1247.8–4948.0 for the kept records.
  - m003 and m009 sit at gain 32.7675, i.e. step 1.
  - m001 and m014 carry large offsets.
  - So the m records are a different and mixed scaling regime.
- **Decode.** Parse the 4-signal header (I, II, RESP, SCG at 5000 Hz, format 16). Read the frame-interleaved little-endian int16 data, check all four WFDB checksums, and take the column named `SCG` (index 3) unchanged.
  - No gain conversion, re-centring or division by the step is applied.
  - One sample is one complete recording.
- **Width.** Each record was published range-normalized to ±32767, so its codes lie on a real-valued per-record lattice step of 38.08–151.0 codes.
  - The step equals header gain / 32.768 in 20 records and gain / 65.536 in p007.
  - That gives 430–1648 distinct levels, about 9–11 effective bits. This is disclosed, and step, fit and distinct count are indexed per sample.
- **Homogeneity.** All records share one sensor (LIS344ALH accelerometer on Biopac MP36 channel 4), one 5 kHz rate, one protocol and one normalization process. Two noise floors exist within that regime:
  - 4 smooth records (b001, p001, p002, p007): zero-delta fraction 0.39–0.56.
  - 17 records with broadband noise of a few lattice steps: zero-delta fraction 0.096–0.121.
  - Both groups cover the same step range, and `zero_delta_fraction` in the index identifies each sample's group.

## Accepted output

- Series: `cebs_scg_chest_accel_5khz_i16` (primary, int16, little-endian)
- Samples: 21. b001 has 1,360,050 values; p001–p020 have 1,500,000 each.
- Primary values: 31,360,050
- Primary bytes: 62,720,100
- Median sample: 1,500,000 values
- Download: 21 `.dat` (250,880,400 B) + 21 `.hea` (5,556 B) + RECORDS, SHA256SUMS, 19 evidence headers and the license page; about 251 MB in total.
- Value range: −32767..32767 in every record. 104 rail values in total, 0 invalid (−32768) codes.
- Estimated lattice step: 38.0798–151.0. Lattice fit: 1.0 or 0.999999 in every record.
- Distinct values per record: 430–1648
- Header SCG gain: 1247.7735–4947.968 codes/mV

## Judge checks

- `python3 tools/autocollect/gate.py staging/physionet_cebsdb_scg_i16`: PASS, no warnings.
- `bash staging/physionet_cebsdb_scg_i16/verify.sh`: run myself, passed. The independent struct decoder re-derives every sample byte, all four WFDB checksums per record, and every index field.
- `build.sh` works from local files only. No credentials appear in any script.
- **Bytes.** I decoded all 21 samples with stdlib `array`:
  - order-0 entropy 7.5–9.2 bits;
  - delta entropy 1.7–3.2 bits (smooth records) and 4.2–4.8 bits (noisy records);
  - the deltas, expressed in steps, form a clean integer lattice;
  - zero-delta fraction is flat across phases for periods 2, 3, 4, 5 and 10, so there is no sample-and-hold;
  - zero-delta fraction is stable across 10 time segments;
  - envelope autocorrelation shows a heart rhythm of 53–80 bpm (b001, p003, p004, p007, p012, p020);
  - spectra fall off with frequency, with mains peaks at 50 and 150 Hz in p020;
  - all sample hashes are distinct. p002 and p005 share a gain of 3387.0948 but are different signals (one smooth, one noisy).
- **Duplication.** In `SHA256SUMS.txt`, exactly 19 hashes are duplicated, all of them b/p pairs 002–020.
- **m headers.** I probed m001–m020.hea (about 6 KB) and confirmed SCG gains of 32.7675–1815.2309: different and mixed scaling, correctly excluded.
- **Rights.** I read the license wording from the downloaded project page myself.
- **Novelty.** `novelty.py` on both URLs and on cebsdb/seismocardiogram/seismocardiography/SCG/cebs finds no match in any layer other than this staging recipe; downstream has none. `--type seismocardiography` has 0 members.
- **Labels.** The card's `new_modality` is an overclaim. I relabelled it `new_content_same_modality`, and the breadth `measurement_type` to the existing `inertial_vibration`. The manifest still says `seismocardiography`, which is descriptive only.
- **Precedent for homogeneity.** `physionet_grabmyo_semg_i16` (per-channel auto-scaled WFDB codes) and `physionet_charis_icp_i16` (stretched stored codes) were accepted as single families. I judged the noise-floor difference to be natural recording variation, not a separate generation process.
