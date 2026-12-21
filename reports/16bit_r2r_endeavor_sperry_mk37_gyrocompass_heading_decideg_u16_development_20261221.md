# R2R R/V Endeavor Sperry MK-37 gyrocompass heading uint16 development

## Outcome

Accepted `r2r_endeavor_sperry_mk37_gyrocompass_heading_decideg_u16`. It holds the native true heading of gyrocompass #1 (a Sperry MK-37) aboard R/V Endeavor (URI). The NOAA Shipboard Computer System (SCS) logs it at about 12 Hz as NMEA `$HEHDT` sentences, and it is stored as exact 0.1-degree integer codes (0..3599) in little-endian uint16.

It is the first gyrocompass or vessel-heading family in the local corpus. Heading as a quantity already exists at 16 bits as the J2735 GNSS vehicle heading (`usdot_amcd_bsm_heading_speed_codes_u16`, 0.0125-degree lattice), and at 32 bits as AIS heading. This family is therefore new content in a known modality. It comes from a different instrument, lattice and dynamics, and Strict v2 measures it as STRONG.

## Source and rights

- Source: Rolling Deck to Repository (R2R), raw gyrocompass filesets. R2R format 100167, "NOAA SCS NMEA0183 HDT format", process type raw.
- Selection: the Gyro1 BagIt bag of 15 hand-pinned Endeavor cruises, one to three per year from 2017 to 2024: EN599, EN613, EN619, EN637, EN643, EN650, EN659, EN662, EN664, EN675, EN682, EN696, EN703, EN707, EN726.
  - These are mostly port-to-port transits, plus one Gulf of Maine survey (EN707).
  - Bags dominated by port days (e.g. EN724) are skipped.
  - Format-100052 bags (EN591, EN593) are excluded.
  - The Gyro2 bag of each cruise (a second MK-37 on the same ship) is a sibling stream and is not collected.
- Download: 15 bags, 515,269,806 bytes of tar.gz (4.88 GB of ASCII), with 121 payload members.
- Integrity: R2R publishes no tarball sha256. download.sh pins the exact Content-Length, the BagIt tag-manifest md5s, and the size and md5 of every payload member (`files.tsv`).
- License: every pinned bag's `bag-info.txt` reads `R2R-License: Creative Commons - Public Domain Mark 1.0`.
  - download.sh checks this with a 64 KB range GET before each fetch and again after the download, and the build re-checks it.
  - Older Endeavor bags declaring CC BY-NC-SA 3.0 US (e.g. EN551) are excluded.
  - R2R asks users to cite the fileset DOI (`doi:10.7284/<fileset_id>`).

## Shape and conversion

- Natural record: one NOAA SCS log file, `data/Gyro1-HDT_YYYYMMDD-hhmmss.Raw`. That is normally one UTC day; logger restarts produce extra partial files.
- Line format: `MM/DD/YYYY,hh:mm:ss.sss,$HEHDT,157.9,T*25`.
- Lines are kept only when they have:
  - the SCS date,time prefix;
  - the `HEHDT` sentence;
  - a matching NMEA XOR checksum;
  - a 1-3 digit heading with exactly one decimal;
  - the `T` flag.
- Code = `whole*10 + decimal`, written as `<H` in file order, with no resampling, gap filling or de-duplication. A printed 360.0 would be stored as 0; none occurred.
- Duplicate timestamps (1,449,022, mostly in the 2022+ logs) are logger bursts of distinct successive samples, and they are kept in order. Backward steps (6) are also kept.
- Whole files are dropped, never clipped, for fewer than 1,000 values, more than 1% rejected lines, or a constant heading.

## Accepted output

- Source members parsed: 121. Non-empty lines: 114,073,157.
- Rejected lines: 1 malformed. There were 0 bad checksums, 0 bad decimals, 0 out-of-range values and 0 360.0 wraps.
- Members dropped: 2 EN675 logger-restart fragments, of 900 and 395 lines.
- Primary series `gyro1_true_heading_decideg_u16`:
  - Samples: 119
  - Values: 114,071,861
  - Bytes: 228,143,722
  - Minimum sample: 4,986 values
  - Median sample: 1,044,131 values
  - Maximum sample: 1,047,343 values
- Value range: 0..3599.
- Distinct codes per sample: 24..3496, median 824. 21 samples use fewer than 100 codes: berth or alongside days, plus three restart fragments.
- Maximum mode share: 0.218.
- Strict v2: STRONG.
  - Own best_bf: 4.725, top operation `zl.range_pack`.
  - Production gap: -15.95%.
  - Nearest family: `mitbih_arrhythmia_physionet:mitbih_v2_1d_var` (fdist 0.34, d_bf 0.20, c_top3 0.21; not a clone).
  - No redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py` passes with no warnings.
- I ran `verify.sh` myself: it finished in 8m45s with exit 0, checking 121 members, 119 samples and 228,143,722 bytes. It uses an independent parser with no regex.
- `build.sh` reads only local bags (tar `r|gz` streaming). Network access is confined to `download.sh` and to the metadata-only `discover.sh`.
- I streamed `bag-info.txt` from all 15 local bags. Every one declares PDM 1.0, Sperry MK-37, format 100167, raw and gyrocompass.
- The R2R fileset API record for 157637 confirms Endeavor / Sperry MK-37 / format 100167 / DOI 10.7284/157637.
- A grep of the recipe scripts for credentials came back clean.
- I decoded all 119 samples with `struct`/`array`:
  - There are no non-wrap deltas above 5 degrees, so there is no interleaved second gyro.
  - Wraps occur only on near-north headings.
  - The berth-day jitter of ±0.6 degree at 12.8 Hz is genuine: I read it in the raw lines, with valid checksums.
  - The 2022+ duplicate timestamps carry distinct values: they are logger bursts, not repeated records.
- My own minimal comma-split parser re-derived EN707_20230820 (1,044,709 values) and EN643_20190809 (1,044,645 values) byte for byte.
- Novelty:
  - `novelty.py --terms` and `--type/--instrument/--archive` find no gyrocompass or vessel-heading family. The three accepted R2R recipes are different devices (winch tension, gravimeter, magnetometer).
  - `novelty.py --url` crashed on an unrelated malformed corpus URL ("Invalid IPv6 URL"), a tooling issue. A manual grep of the `datasets/` and `staging/` manifests for rvdata and globus finds only those three R2R recipes.
- `scripts/__pycache__` is recreated whenever a script imports `r2r_bag.py`, and it is covered by the global `__pycache__` rule in `.gitignore`.
