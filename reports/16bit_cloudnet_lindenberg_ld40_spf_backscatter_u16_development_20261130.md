# Cloudnet Lindenberg LD40 'SPF' raw backscatter uint16 development

## Outcome

Accepted `cloudnet_lindenberg_ld40_spf_backscatter_u16` after one repair cycle.

The recipe collects native integer backscatter profiles of the single DWD Vaisala (Impulsphysik) LD40 lidar ceilometer 'SPF' at Lindenberg (MOL-RAO). They come from the instrument's raw ASCII `.BSC` files, archived by ACTRIS Cloudnet.

This family is distinct from the accepted `cloudnet_lindenberg_chm15k_beta_raw_f32`, which differs on every axis:
- instrument: Lufft CHM15k
- file family: CloudnetPy NetCDF4 product
- period: 2024
- quantity: calibrated attenuated backscatter in sr-1 m-1, stored as float32

Here the material is the uncalibrated, non-range-corrected raw signal codes of a heritage instrument from 2004-2014.

The first build emitted all 1301 columns of each row. The judge found that columns 763-835 hold a fixed block of instrument status words, not backscatter. That block was the source of every value above 21,951, including the claimed "cloud peaks" of 22k-51k. The repair kept only the contiguous range gates 0-762 and turned the block into a format assertion.

## Source and rights

- Source: Cloudnet raw-files API (`https://cloudnet.fmi.fi/api/raw-files`) and download endpoint (`/api/download/raw/{uuid}/{filename}`).
- Instrument: uuid `a0dac4c9-69e7-4e3e-8387-2f4bc55330d2`, PID `https://hdl.handle.net/21.12132/3.a0dac4c969e74e3e`.
- Selection: `discover.sh` turns the 2026-11-30 listing into `sources.tsv`, which `scripts/ld40.py` pins by SHA-256 (`924e05f9...`). Each row carries uuid, filename, size and MD5.
- Download: 184 files of 2,824,103 bytes each, 519,634,952 bytes in total. Every file is fetched whole because the server ignores Range. Each must match the pinned size and MD5 and pass a full decode. Its per-file API record must match the pin on status, site, instrument uuid/PID/serial and instrumentId.
- License: CC BY 4.0. The docs.cloudnet.fmi.fi "License" section says "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence". The statement is portal-wide, and the documented raw-files API publishes no separate terms. The accepted CHM15k recipe rests on the same text.

## Shape and conversion

- Natural record: one instrument-written six-hour file of 360 one-minute profiles x 1301 columns (0-13,000 m at 10 m).
- Emitted: range gates 0-762 (0-7,620 m) of every profile, as a little-endian `uint16` time-major matrix of 360 x 763 (274,680 values, 549,360 bytes). Values are unchanged: no scaling, clipping or reordering.
- Columns 763-835 are a fixed-position, source-undocumented block of status words, and they are not emitted. Per file, 52-59 columns are always zero and 14-21 columns carry values up to 51,579. Both decoders require the 52 gates 763-766, 769-778, 780, 781, 793, 794 and 802-835 to be exactly 0 in every row, so a shifted layout fails.
- Columns 836-1300 never exceed 36 in any row of any file (noise floor only), and they are not emitted either. Cutting at gate 762 keeps a contiguous lattice.
- Selection: the 12:00 UTC file on the first eligible day of each half-month of 2006-2013. 139 slots use the nominal day and 45 use a later day. Eight slots during the 2010 outage have no eligible file and are absent.
- Decoders: build decodes by fixed-width byte slicing. Verify decodes independently (text lines, whitespace tokens and regex) and compares bytes. A synthetic self-test with 14 negative cases runs before every stage.

## Accepted output

- Primary samples: 184
- Primary values: 50,541,120
- Primary bytes: 101,082,240
- Sample shape: 360 x 763 (274,680 values) for every sample
- Date range: 2006-01-01 .. 2013-12-18
- Global value range: 0 .. 20,641; no value above 32,767
- Per-file maximum: 138 / 2,372 / 20,641 (min / median / max); 154 files exceed 255
- Per-file distinct values: 85 / 811 / 5,317; 38 clear-sky files have fewer than 200
- Zero fraction: 0.120 / 0.261 / 0.529; the mode is 0 in 180 files and 1 in 4
- Timestamp jitter: 2 files (SPF_20080102 with 25 repeated stamps, SPF_20100104 with 29)
- zlsim: OK. The nearest family is `nasa_pds_lro_crater_pha_events_u16` at feature distance 0.0408, but its compression loss is 5.32%, above the 3% threshold. The own compression ratio is 5.44.

## Judge checks

- `gate.py` PASS, no warnings. I ran `verify.sh` myself: exit 0, 184 samples and 101,082,240 bytes, byte-for-byte equal to the independent decode.
- Raw-token cross-check: I compared 300 random (time, gate) positions in 6 random source files against the stored uint16 values, with zero mismatches. The header gates read 00000 / 07620 / 13000, and the stamps run 12:00 .. 17:59 with the correct dates.
- Per-gate scan of all 66,240 profiles, read from the sample bytes:
  - near-range returns at gates 0-4
  - an overlap dip at gates 5-8 (up to 85% zeros)
  - a peak at gates 17-25 (max 20,641)
  - roughly 1/r² falloff
  - noise of mean about 2 above 4 km (max 219 for gates 400-762, max 30 for gates 700-762)

  Profiles with max above 1000 peak only below 2 km. All of this is consistent with a raw lidar signal.
- Width: 1.08% of values exceed 255 and 0.077% exceed 4095. uint16 is the smallest lossless container for these non-negative codes. The low 2 bits of values above 1000 are uniform.
- Excluded-column claims, re-measured on the raw files: max over gates 836-1300 = 36; block max = 51,579; zero values above 21,951 outside the block. The docs state 53-56 always-zero block gates and about 20 non-zero slots per file; the measured figures are 52-59 and 14-21. This imprecision concerns non-emitted columns only.
- Homogeneity: one unit, lattice, cadence and window, all asserted. There is gradual drift: the median of per-file near-range means goes from 64 in 2006 to 106 in 2013, and in 2013 more of the noise floor sits at exactly 0. Both read as aging of the same instrument; the unit and lattice do not change.
- Rights: I opened docs.cloudnet.fmi.fi and confirmed the CC BY 4.0 statement, and checked that the data-portal API docs list `/api/raw-files` with no extra terms. The scripts contain no credentials.
- Novelty: `novelty.py --url` (same host: CHM15k f32 only), `--terms ld40 ceilometer lindenberg backscatter`, and `--type/--instrument/--archive` (one same-type member at 32 bits, no same instrument line). Labelled `new_content_same_modality`.
