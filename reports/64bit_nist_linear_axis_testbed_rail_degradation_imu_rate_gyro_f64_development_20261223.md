# NIST linear-axis testbed rail degradation: IMU rate-gyro Y float64 development

## Outcome

Accepted `nist_linear_axis_testbed_rail_degradation_imu_rate_gyro_f64`.

The recipe collects the Y-axis (pitch) angular velocity from the triaxial MEMS rate gyroscope in NIST's custom IMU, which rides on the carriage of a machine-tool linear-axis testbed. One sample is one complete carriage traverse of the 322 mm axis. The material covers every published traverse of Rail Degradation Experiment 01: 14 dated folders × 2 directions × runs 01–50 × 3 speeds (0.5 / 0.1 / 0.02 m/s).

The source is new to the corpus, but 64-bit IMU gyro rate already exists in `monado_msd_valve_index_imu_f64`, so this is new content in a known modality. The byte regime differs: an exact coarse non-dyadic lattice rather than full-mantissa calibrated floats. Strict v2 rates it STRONG.

## Source and rights

- Dataset: Vogl, G. W. (2018), *Linear Axis Testbed - Rail Degradation Experiment 01*, NIST, doi:10.18434/T4/1502585, ark:/88434/mds1081gnt, RMM ediid `6EF435207EF17114E0532457068155831934`, version 1.1.1 (modified 2018-06-18).
- Pinned objects: 14 dated zips (313–319 MB each) with size, sha256, central-directory offset and central-directory sha256 in `sources.tsv`. Only the 4,200 `Rate Gyroscopes.txt` members are range-read: 743,315,055 compressed bytes.
- License: the RMM record declares `license = https://www.nist.gov/open/license` and `accessLevel = public`, and `check_record.py` asserts both at download time. The license page puts works of NIST employees under 17 U.S.C. §105 (generally not subject to US copyright) and grants the right to modify, create derivative works, copy and distribute. Attribution to NIST is requested.
- The data comes from laboratory machine-tool sensors and contains no personal data.

## Shape and conversion

- Natural record: `<date>/Test 01/Sensor Box Data/X/<Positive|Negative>/Run NN/<Fast|Moderate|Slow>/Rate Gyroscopes.txt`, one traverse.
- Format: README.pdf, 'Sensor Box Data Formats', gives CRLF lines of 5 tab-separated LabVIEW `%.16E` fields: Time (s), X, Y and Z angular velocity (rad/s), Temperature (°C). Column 2 (Y) is emitted.
- Decode:
  - zip64-aware central-directory parse;
  - local-header check;
  - raw-deflate inflate, with CRC32 and size checked against the central directory;
  - strict text parse: 5 finite fields, increasing time, full-precision token, lattice membership;
  - `float()` and `struct.pack('<d')` in file order.
- No resampling, rounding or re-quantization. The integer code k is not emitted. Negative zeros keep their sign bit.
- Not emitted:
  - time, temperature and the X/Z sibling axes;
  - Accelerometers.txt and Position.txt (not downloaded);
  - photos, laser reference data and micrometer workbooks (not downloaded).
- Width: every value is k × 8.7266462599716482e-5 rad/s (0.005 deg/s). The step has an odd 53-bit mantissa, so only zeros are float32-exact, and no integer twin exists in the files. Float64 is the native published width, as for the accepted affine-lattice f64 families.

## Accepted output

- Primary series: `gyro_y_rate`, float64 little-endian, IEEE 754.
- Samples: 4,200 (1,400 per speed; 14 folders × 300).
- Values: 65,567,649.
- Bytes: 524,541,192.
- Values per sample: min 9,615, median 12,186, max 25,032. Fast runs are 9,615–9,618, Moderate 12,186–12,187 and Slow 25,031–25,032.
- Float32-exact share: 2.18% overall, per-sample median 2.23%, max 4.32%. All of it is zeros, 1,431,594 of them negative zeros.
- Distinct levels per sample: median 363 (Fast), 278 (Moderate), 147 (Slow); minimum 113. zlib-6 ratio about 6.2–7.0.
- LSB code range: [−1,408, +1,524] outside 15 documented start-up-glitch samples. Including them, [−17,918, +1,524].
- Aggregate decoded SHA-256 (samples concatenated in index order): `0b113e094eb6a95ea67edfb11e50c5f10a0d02c370cd0ae2bc39b7d292004ab4`.
- Strict v2 (driver): STRONG; best_bf 11.11, gap −0.2%. The nearest family is `cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64` (fdist 0.4385, d_bf 0.54). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` → PASS with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed: an independent re-derivation (one-shot zlib, binascii CRC32, csv.reader, residual lattice test) is byte-identical for all 4,200 samples, and the index and manifest totals match.
- **Download log:** `download.latest.log` shows `record ok` with the license and accessLevel=public, 14 plans with zip64=False and 300 gyro members each, and `member_bytes=743315055`, which equals the sum in `sources.tsv`. `build.sh` reads only local `.deflate` files.
- **README.pdf:** I fetched it; its sha256 matches the manifest pin. I extracted its text with stdlib zlib and confirmed the column layout (column 2 = Y angular velocity, rad/s), the 50 runs × 3 speeds × 2 directions per stage, and the 15-stage versus 14-folder discrepancy that the recipe documents.
- **License:** I fetched https://www.nist.gov/open/license and confirmed the §105 and derivative/distribution grant. The RMM record's license and accessLevel fields cover this exact record.
- **Bytes, sampled with struct across folders, speeds and directions:**
  - lattice residual ≤ 2.2e-16;
  - no nonzero float32-exact values;
  - zeros are all −0.0, as in the source text;
  - per-sample mean bias about −17 LSB.
- **Bytes, full-population scan of all 4,200 samples:**
  - no duplicated 32-code blocks;
  - all 4,200 mid-sample 64-code windows are distinct;
  - longest stuck run is 9 values, repeat-previous share 5–10%;
  - median fast-run sd rises from 48.5 LSB (20170418) to 57.7 LSB (20170518), so the series carries the degradation signal.
- **Minor artifacts, both genuine logged values, not repaired:**
  - Rows 3–5 repeat one value in about 93% of samples, a logger start-up artifact covering 3 of at least 9.6k rows.
  - 15 samples carry the documented large negative glitch at rows 4–5.
- **Novelty:**
  - `novelty.py --terms` and the `--type/--instrument/--archive` key queries match nothing outside this candidate.
  - `--url` crashes on a malformed URL elsewhere in the corpus. Through a /tmp wrapper that tolerates bad URLs, it shows only generic `data.nist.gov/od/{ds,id}/` prefix matches to unrelated NIST records.
  - The vocabulary lists 64-bit IMU gyro families, so the novelty kind is `new_content_same_modality`, not `new_source` or `new_modality`.
- **Homogeneity:** one instrument, unit, lattice and traverse process. Speeds differ only in run length and amplitude.
