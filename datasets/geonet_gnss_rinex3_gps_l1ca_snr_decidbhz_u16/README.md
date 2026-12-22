# geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16

This recipe collects GPS L1 C/A signal strength, RINEX observation code **S1C**
(carrier-to-noise density C/N0 in dB-Hz). The values come from the geodetic
Trimble receivers of the GeoNet Aotearoa New Zealand continuous GNSS network.
They are decoded from the daily 30-s RINEX 3.05 observation files in the AWS
Open Data bucket `s3://geonet-open-data` and stored as **little-endian uint16
in exact deci-dB-Hz**, one sample per station-day.

## Source

- Bucket: `https://geonet-open-data.s3-ap-southeast-2.amazonaws.com/gnss/rinex/YYYY/DDD/`.
  Each day directory holds RINEX 2 files (`<sta>DDD0.YYo.gz`, ignored) and,
  from 2019 doy 001, RINEX 3.05 long-name files
  `<STA>00NZL_R_YYYYDDD0000_01D_30S_MO.rnx.gz`. The RINEX 3 files are plain
  text (not Hatanaka), gzip-compressed, and were written by t0xConvert and
  gfzrnx.
- Days: **2019 doy 060, 2020 doy 244, 2022 doy 152, 2024 doy 335**. These
  cover four seasons over six years.
  - No files before 2019: the bucket has no RINEX 3 files for those years.
  - No days from 2025 on: those files add BeiDou, Galileo and QZSS and are
    about 7.4 MB instead of about 3.3 MB, with no gain in GPS S1C content.
- Pinned list: `sources.tsv`, resolved by `discover.sh`. The script lists each
  day with S3 ListObjectsV2 (following continuation tokens), then fetches a
  32 KiB gzip prefix of every RINEX 3 file to classify its header.
  - All **736** listed station-days pass (181 / 184 / 180 / 191 per day, 200
    distinct stations, 2,436,210,151 bytes). Each one is RINEX 3.05 `O`,
    receiver `TRIMBLE NETR9` (465) or `TRIMBLE ALLOY` (271), `SIGNAL STRENGTH
    UNIT` = `DBHZ`, has GPS S1C declared, a 30-s interval and its first epoch
    on the file day, and shows only 0.1-lattice S1C in its first epochs.
  - The G obs-type list is `C1C C2W C5X L1C L2W L5X S1C S2W S5X` (S1C at index
    6) in 734 files, and `C1C C2W L1C L2W S1C S2W` (index 4) in 2 files. The
    index is read from each file's own header.
- The objects were regenerated upstream in 2025-10, so they are pinned by key,
  `Size` and single-part `ETag`. `download.sh` checks the MD5 of every file
  against the pinned ETag, plus gzip CRC, the RINEX 3 first line and a full
  header parse.

## License

The data are licensed CC BY 3.0 NZ (<https://creativecommons.org/licenses/by/3.0/nz/>).

- The GeoNet policy page (<https://www.geonet.org.nz/policy>) says: "GeoNet
  content is copyright Earth Sciences New Zealand and is licensed under a
  Creative Commons Attribution 3.0 New Zealand License".
- The AWS Open Data registry entry (<https://registry.opendata.aws/geonet/>)
  and GeoNet's AWS access page say the data are free under the CC3 licence
  and ask users to acknowledge the GeoNet programme and its sponsors.
- Every RINEX header points to the GeoNet data policy and licence.
- The same terms were accepted for
  `geonet_benchmark_seismic_phase_pick_arrival_time_us_i64`, from the same
  bucket under a different prefix.

## Output

- Series `gps_l1ca_s1c_decidbhz_u16` (primary, the only series):
  `samples/<id>/gps_l1ca_s1c_decidbhz_u16/YYYYDDD_<STATION9>.bin`.
- Each sample holds one station-day of GPS S1C values.
  - Satellites are in PRN order (G01..G32), each satellite's tracked epochs in
    time order.
  - Blank fields (untracked satellites, short lines) are skipped, so there are
    no fill values or sentinels.
  - A full day has about 28,000–32,000 values from 31–32 PRNs.
- Value = RINEX F14.3 dB-Hz × 10.
  - The receivers write S1C on an exact 0.1 dB-Hz lattice: every value ends
    in `00`.
  - The code is therefore the published number without its two constant
    trailing zeros. No rounding is involved.
  - Realized codes span 163–543 (16.3–54.3 dB-Hz), 335 distinct values in
    total. That is above the u8 range, and only the low 2 bits of the high
    byte are used.
- Auxiliary files (not series, and not counted toward any floor):
  - `filtered/<id>/segments.jsonl`: per-sample satellite segment table (PRN,
    offset, count).
  - `filtered/<id>/station_days.tsv`: decision and statistics for every
    pinned station-day.
- Index rows also carry the station, year, doy, receiver type and firmware,
  PRN count, epoch count, sha256, source key and ETag.

## Selection and missing values

- Emitted epochs:
  - flag 0 or 1, on the file day, on the 30-s grid, strictly later than the
    last emitted epoch;
  - event epochs (flags 2–6) and their records are skipped.
- A station-day is dropped whole, never partially emitted, if:
  - the header fails;
  - any non-blank GPS S1C is malformed, off the 0.1 lattice, or outside
    10.0–70.0 dB-Hz;
  - the day yields fewer than 10,000 values or fewer than 8 PRNs. This
    removes degenerate short days; a few pinned files are only 4–350 KB.
- GLONASS S-codes and the other GPS S-codes (S2W, S2X, S5X) are excluded.
  They are different signals.

## Realized output (build of 2026-12-22)

- 736 pinned station-days downloaded (2,436,356,781 bytes on disk), 733 kept
  from 199 stations (464 NetR9, 269 Alloy). The 3 dropped for too few values:
  2020/244 HIKB00NZL (107 values, 6 PRNs), 2022/152 RGWC00NZL (4,129) and
  2024/335 VGNG00NZL (3,869). No day was dropped for lattice or range.
- 21,306,095 uint16 values, 42,612,190 bytes. Values per sample run from
  19,402 to 32,048 (median 29,375).

## Verification

`verify.sh` runs `scripts/verify_s1c.py`, which does not import the build
modules. It:

- re-reads every pinned file with its own reader: a token parse of the G
  obs-type list, epoch-block parsing, and a `Decimal` lattice and range test;
- re-makes every keep/drop decision and compares it with `station_days.tsv`;
- byte-compares each kept sample;
- checks the index fields (sizes, counts, min/max, sha256), the segment
  table, and the manifest `sample_count` and `total_size_bytes`;
- rejects degenerate samples: fewer than 50 distinct codes, a range under
  10 dB-Hz, or a maximum ≤ 255.

`build.sh` first runs a synthetic self-test covering S1C on an obs-type
continuation line, short lines, blank fields, an event epoch, off-grid,
repeated and next-day epochs, an off-lattice rejection, receiver and S1C
filters, and prefix classification.

## Relation to existing families

- `noaa_cors_rinex_observations_f64` already holds a
  `gnss_signal_strength_dbhz_f64` series. That series comes from a different
  source (NOAA CORS RINEX, US stations), mixes all S* codes, and is stored at
  a different width (float64).
- `igs_bkg_rinex3_gps_l1_doppler_i32` uses the same station-day,
  satellite-major layout. It comes from a different archive (BKG IGS CRINEX)
  and has a different observable (Doppler D1C, int32).
- `hf_simulamet_jammertest25_gsv_cn0_u8` holds integer dB-Hz from NMEA GSV on
  a consumer module. It differs in source, resolution and width.

No other recipe uses the `gnss/` prefix of `geonet-open-data`.

## Scripts

- `discover.sh`: regenerates `sources.tsv`. It makes metadata requests only:
  listings and 32 KiB range GETs, about 25 MB.
- `download.sh`: resumable curl (`-C -`, stall-based limits), stores
  `downloads/<id>/obs/YYYY/DDD/*.rnx.gz`, about 2.44 GB.
- `build.sh`: `scripts/build_s1c.py` (self-test, then build) using
  `scripts/rnx3s1c.py`.
- `verify.sh`: `scripts/verify_s1c.py`.
