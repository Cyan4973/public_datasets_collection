# NOAA-20 ATMS SDR passive-microwave brightness temperature (uint16)

Calibrated top-of-atmosphere microwave brightness temperatures from the
Advanced Technology Microwave Sounder (ATMS) on NOAA-20 (JPSS-1). ATMS is a
cross-track total-power radiometer with 22 channels:

- ch1-2 (23.8 and 31.4 GHz) are window channels.
- ch3-15 (50.3-57.3 GHz) are O2 temperature-sounding channels.
- ch16 (88.2 GHz) is a window channel.
- ch17-22 (165.5-183.3 GHz) are water-vapour sounding channels.

The IDPS operational SDR product (`ATMS-SDR`, files `SATMS_j01_*_ops.h5`)
holds one 32-second granule per file. Each granule is 12 scans x 96 fields of
view x 22 channels.

| series | HDF5 field | shape | values / granule |
|---|---|---|---|
| `atms_n20_sdr_brightness_temperature_u16` | `/All_Data/ATMS-SDR_All/BrightnessTemperature` | [12, 96, 22] uint16 | 25,344 |

The stored value is a scaled integer code: BT [K] = code x 0.005036091897636652 + 0.0
(`BrightnessTemperatureFactors`). The recipe pins that factor pair as bytes
`cd05a53b00000000` and requires every granule to carry it, so all samples share
one code lattice. Realized build (2026-11-30): all 2,000 granules kept (0
dropped), 0 fill codes anywhere, valid codes 20,614-62,400 (about 103.8-314.3 K),
6,159-14,291 distinct codes per granule (median 11,763), 2,000 distinct sample
hashes.

## Source and license

- Bucket: `https://noaa-nesdis-n20-pds.s3.amazonaws.com/ATMS-SDR/YYYY/MM/DD/`
  (NOAA Open Data Dissemination, anonymous HTTPS).
- License: the AWS Open Data registry entry `noaa-jpss.yaml` lists
  `ATMS-SDR` and the bucket ARN `arn:aws:s3:::noaa-nesdis-n20-pds`, and says:
  "NOAA data disseminated through NODD are open to the public and can be used
  as desired." NOAA asks for attribution and forbids implying endorsement.
  `download.sh` re-checks this text on every run.

## Scope

The scope is 2,000 granules: 500 from each of the UTC days 2024-01-15,
2024-04-15, 2024-07-15 and 2024-10-15. The selection rule is in `discover.sh`:
sort the day's keys (2,701 or 2,700 of them) and keep index `(i*N)//500`. That
gives one granule about every 2.9 minutes, so every orbit of the day is
represented: ascending and descending passes, ocean and land, tropics and both
poles. The four days cover all seasons. The 2024-10-15 files carry the `oebc`
processing-node suffix and the others carry `oeac`; both are the IDPS
operational product with the same structure and factors. Keys, sizes and MD5s
(taken from the S3 ETags) are pinned in `granules.tsv`.

- Download: 292,556,682 bytes (about 146 KB per granule, mostly the QF, NEdT,
  gain and beam-time arrays that are not kept).
- Primary output, as planned: 2,000 samples x 50,688 bytes = 101,376,000 bytes
  (50,688,000 uint16 values). The build phase updates these numbers if any
  granule is dropped.

## Pipeline

- `download.sh` checks the license YAML. It then fetches each pinned granule
  with curl (retries; files already present are skipped on a re-run) and
  checks its size and MD5. Next, `scripts/atms_sdr.py check-all` validates
  every file:
  - the HDF5 user-block identity: J01 / ATMS / ATMS-SDR / ops / SDR, one data
    product, with the date, orbit and start time matching the file name;
  - a full decode of BrightnessTemperature;
  - the pinned factors.

  Invalid files are deleted and fetched once more. If a file still fails, the
  download fails.
- `build.sh` runs the synthetic self-test, then `scripts/atms_sdr.py build`.
  The HDF5 reader is `scripts/h5v1.py`, which comes from the accepted CrIS
  recipe and was generalized to any element size. It is pure stdlib and
  accepts only:
  - superblock v0 behind the 1024-byte user block;
  - v1 object headers and symbol-table groups;
  - a single chunk with filters exactly [shuffle(2), deflate(5)] that inflates
    to exactly 50,688 bytes.

  The stored uint16 words are written unchanged in C order (scan, FOV,
  channel), one file per granule.
- `verify.sh` runs the self-test, then decodes again by a second path: its own
  chunk walk, `zlib.decompress`, a different un-shuffle routine, and
  classification with `struct`. It then:
  - byte-compares every sample and rejects duplicate or constant samples;
  - re-checks the factors, every index field and the dropped-granule set;
  - checks that `sample_count` and `total_size_bytes` in the manifest match
    the output.

## Missing values

JPSS uint16 fill codes 65528-65535 are kept in place. Each sample's
`fill_count` is in the index, and per-code totals are in `ingest_stats.json`.
A granule is dropped if more than 50% of its values are fill or it has fewer
than 1,000 distinct valid codes. Valid codes below 9,929 (under 50 K) are
never altered, only counted (`low_code_count`). Values flagged in the QF
arrays are kept as published.

## Excluded

- From each file: BeamTime, GainCalibration, NEdTCold/NEdTWarm,
  InstrumentMode, all QF arrays, and the Data_Products attributes.
- The separate geolocation product (GATMO), which is never downloaded.
- S-NPP and NOAA-21 ATMS, the ATMS-TDR (antenna temperature) and ATMS-RDR
  products, and other days.
