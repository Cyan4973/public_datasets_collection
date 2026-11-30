# NOAA-20 ATMS SDR microwave brightness-temperature uint16 development

## Outcome

Accepted `noaa20_atms_sdr_microwave_brightness_temperature_u16`. It is the first passive-microwave sounder family in the corpus. Each sample is the native scaled uint16 calibrated brightness-temperature cube from one 32-second granule of the Advanced Technology Microwave Sounder on NOAA-20 (JPSS-1). ATMS is a cross-track instrument with 22 channels: window channels at 23.8, 31.4 and 88.2 GHz, O2 temperature-sounding channels at 50–57 GHz, and water-vapour channels at 165–183 GHz.

The family is distinct from two accepted neighbours:
- `noaa20_cris_fsr_sdr_radiance_spectra_f32`: same platform and SDR container, but an infrared interferometer emitting float32 radiance spectra.
- `mpc_goes18_abi_cmi_c13_fulldisk_u16`: a single-channel geostationary IR brightness-temperature image.

The novelty label is `new_source`, not `new_modality`, because satellite brightness-temperature codes and a sounder on the same platform already exist.

## Source and rights

- Source: the NOAA NODD bucket `noaa-nesdis-n20-pds`, prefix `ATMS-SDR/YYYY/MM/DD/`, anonymous HTTPS.
- Files: IDPS operational `SATMS_j01_*_oeac_ops.h5` and `*_oebc_ops.h5`.
- Pinning: 2,000 granule keys, with sizes and MD5s taken from single-part S3 ETags, are pinned in `granules.tsv`. The pinned download totals 292,556,682 bytes.
- License: the AWS Open Data registry entry `noaa-jpss.yaml` lists `ATMS-SDR` and `arn:aws:s3:::noaa-nesdis-n20-pds`. It states: "NOAA data disseminated through NODD are open to the public and can be used as desired." NOAA requests attribution and forbids implying endorsement.
- Re-check: `download.sh` fetches the YAML again and fails if any of these three items is missing.
- The data is a U.S. Government work. It contains no personal data.

## Shape and conversion

- Natural record: one SDR granule file holding one data product, which is 12 scans × 96 fields of view × 22 channels = 25,344 values (50,688 bytes).
- Selection: for each of the UTC days 2024-01-15, 2024-04-15, 2024-07-15 and 2024-10-15, sort the day's 2,700–2,701 keys and keep index `(i*N)//500`. That is one granule about every 2.9 minutes, covering every orbit (60 in total), ascending and descending passes, and all latitudes.
- Decoding: a pure-stdlib HDF5 reader handles superblock v0 behind the 1024-byte JPSS user block, v1 object headers, symbol-table groups and the v1 chunk B-tree. It resolves `/All_Data/ATMS-SDR_All/BrightnessTemperature` and requires:
  - uint16 little-endian;
  - one chunk covering the dataspace;
  - filters exactly shuffle(2) then deflate(5);
  - an inflated size of exactly 50,688 bytes.

  It writes the unshuffled stored words unchanged, in C order (scan, FOV, channel).
- One code lattice: `BrightnessTemperatureFactors` must equal the pinned bytes `cd05a53b00000000` in every granule, i.e. scale 0.005036091897636652 K/count and offset 0.
- Validation: the user block must match J01 / ATMS / ATMS-SDR / ops / SDR, and the date, orbit and start time must match the file name.
- Missing values: JPSS fill codes 65528–65535 would be kept in place, but none occur. Fill-dominated or degenerate granules would be dropped, but none were.
- Not kept: QF arrays, NEdT, gain, beam time and geolocation.

## Accepted output

- Granules validated and kept: 2,000 of 2,000, with 0 dropped.
  - 500 on each of 20240115, 20240415, 20240715 and 20241015.
  - By processing node: 1,500 oeac and 500 oebc.
- Primary output: 2,000 samples, 50,688,000 values, 101,376,000 bytes.
- Sample size: 25,344 values (50,688 bytes) for every sample, including the median.
- Valid codes: 20,614–62,400 (103.8–314.3 K). Fill codes: 0. Codes below 50 K: 0.
- Distinct codes per granule: 6,159–14,291 (median 11,763). Distinct sample SHA-256 hashes: 2,000.
- Breadth (zlsim): verdict OK; own_ratio 1.419; nearest family `ambientcg_photogrammetry_normalgl_u16` at distance 0.0828 (loss 0.037); mode_share 0.0007; no fill warnings.

## Judge checks

- `gate.py staging/noaa20_atms_sdr_microwave_brightness_temperature_u16`: PASS, no warnings.
- `verify.sh` run by the judge: passed. The synthetic self-test and its negative cases ran first. Result: `verify_ok granules=2000 dropped=0 samples=2000 bytes=101376000`.
- `build.sh` and `verify.sh` read only local files. The scripts contain no network calls and no credentials.
- Physical checks on the bytes (struct and array, over 50 spread samples, then all 2,000 for the extremes):
  - Window channels 1, 2 and 16 run from about 150 K (ocean) to about 290 K (land).
  - The O2 channels are coldest at ch8–11 (tropopause) and warm to about 250 K at ch15.
  - The 183 GHz medians fall from 268 K to 244 K toward line centre.
  - Ch7 shows limb darkening (236 K at nadir, 222 K at the edges), and the ocean window channels show limb brightening.
  - The 103.8 K global minimum is a deep-convection ice-scattering scene (2024-04-15 22:10, ch16–22 depressed together, strongest at 165 GHz).

  Together these confirm the byte order and the channel-fastest axis.
- Diversity: zlib-6 ratio 0.871–0.960. No identical scans are shared between consecutive granules. Per-granule ch1 means span 150.8–299.9 K.
- Rights: the judge read the downloaded `noaa-jpss.yaml` and confirmed the ATMS-SDR entry, the bucket ARN and the NODD license sentence.
- Novelty:
  - `novelty.py --type/--instrument/--archive` returned 0/0/0. `--vocabulary` has no microwave-sounder type.
  - `--url` matches the same host only (CrIS). Term search found no ATMS or passive-microwave TB recipe locally, downstream or in the ledger.
  - The label is corrected from `new_modality` to `new_source`.
- Homogeneity: one platform, instrument, product, unit and pinned scale. The channel interleave is the source's natural layout under one lattice.
