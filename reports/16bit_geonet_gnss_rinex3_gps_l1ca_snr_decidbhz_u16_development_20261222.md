# GeoNet cGNSS GPS L1 C/A S1C signal-strength uint16 development

## Outcome

Accepted `geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16`. It holds GPS L1 C/A carrier-to-noise density C/N0 (RINEX 3 observation code S1C, `SIGNAL STRENGTH UNIT = DBHZ`), recorded every 30 s by the Trimble NetR9 and Trimble Alloy geodetic receivers of the GeoNet Aotearoa New Zealand continuous GNSS network. Values are stored as exact deci-dB-Hz little-endian uint16, one sample per station-day.

How it differs from existing families:
- `noaa_cors_rinex_observations_f64`: US CORS RINEX 2 files, all S* codes mixed, widened to float64.
- `hf_simulamet_jammertest25_gsv_cn0_u8`: integer dB-Hz from NMEA output of a consumer module.
- `igs_bkg_rinex3_gps_l1_doppler_i32`: uses the same station-day, satellite-major layout, but a different archive and observable (Doppler).

No 16-bit GNSS signal-strength family exists locally or downstream. Novelty kind: new content in a known modality (new source and new receiver class).

## Source and rights

- Source: AWS Open Data bucket `s3://geonet-open-data`, prefix `gnss/rinex/YYYY/DDD/`, files `<STA>00NZL_R_YYYYDDD0000_01D_30S_MO.rnx.gz`.
  - Plain RINEX 3.05, not Hatanaka.
  - Written by t0xConvert and gfzrnx, regenerated upstream in 2025-08/2025-10.
- Selection: 736 objects pinned by key, Size and single-part ETag (the object's MD5) in `sources.tsv`.
  - Days and file counts: 2019 doy 060 (181), 2020 doy 244 (184), 2022 doy 152 (180), 2024 doy 335 (191).
  - 2,436,210,151 bytes.
- Licence: CC BY 3.0 NZ.
  - GeoNet policy page: "GeoNet content is copyright Earth Sciences New Zealand … licensed under a Creative Commons Attribution 3.0 New Zealand License". The page lists the continuous GNSS RINEX dataset.
  - AWS registry: the data are free under CC3 NZ, include GNSS RINEX, and need no AWS account.
- Header licence notes:
  - 583 file headers point to the GeoNet policy.
  - 153 LINZ PositioNZ station headers say the data are "licensed for re-use under the Creative Commons Attribution 4.0 International licence". That is also permissive with attribution, and the citation acknowledges LINZ.
  - The manifest's claim that "every RINEX header carries the same pointer" is therefore not exact. The difference only adds a more permissive grant.
- Same bucket and terms as the accepted `geonet_benchmark_seismic_phase_pick_arrival_time_us_i64`.

## Shape and conversion

Natural record: one station-day observation file, 2,880 epochs at 30 s.

Extraction:
- Each file is streamed through gzip.
- The GPS S1C column index is read from the file's own `G SYS / # / OBS TYPES` record: index 6 in 734 files, index 4 in 2 files.
- Field j occupies columns [3+16j, 3+16j+14) of each GPS record.
- Every F14.3 value must end in `00`, so code = dB-Hz × 10 is exact and involves no rounding.

Ordering and missing values:
- Values are ordered satellite-major (G01..G32), each satellite's epochs in time order. This is the same transposition as the accepted IGS D1C recipe.
- Blank fields are skipped, with no fill.
- Only epochs with flag 0 or 1, on the file day, on the 30-s grid and strictly increasing are emitted.

A station-day is dropped whole if any value is off the lattice, malformed, or outside 10–70 dB-Hz, or if it has fewer than 10,000 values or fewer than 8 PRNs.

Per-PRN segment offsets are written to `filtered/<id>/segments.jsonl` as auxiliary bookkeeping only.

## Accepted output

- Station-days pinned and downloaded: 736.
- Kept: 733, from 199 stations.
  - By receiver: 464 TRIMBLE NETR9 (firmware 5.22, 5.35, 5.45) and 269 TRIMBLE ALLOY (5.42, 5.43, 5.45, 6.14).
- Dropped for too few values: 3 (2020/244 HIKB 107, 2022/152 RGWC 4,129, 2024/335 VGNG 3,869). None was dropped for lattice or range.
- Primary values: 21,306,095.
- Primary bytes: 42,612,190.
- Values per sample: 19,402 / 29,375 / 32,048 (min / median / max).
- Code range 163–543 (16.3–54.3 dB-Hz), 335 distinct values, value entropy 7.40 bits.
  - Mode 470, holding 1.6% of values.
  - p1 / p50 / p99: 315 / 439 / 508.
- Compression on spot samples: zlib -9 about 1.9–2.0×, xz -9 about 2.5–2.6×.
- Strict v2: OK.
  - Nearest family: `local:covertype_uci:cov_col_09`, fdist 0.2312.
  - best_bf 3.06, top operation `zl.tokenize_numeric_sorted`, Transformer gap -1.26%.
  - No redundant, sibling-clone, fill or interleave flags.

Known source characteristic: below about 33 dB-Hz, firmware older than 6.14 writes S1C on a sparse 10·log10(integer) subset of the 0.1 lattice (23.8, 24.6, 25.3, 25.9, 26.4, 26.8 …). I confirmed this in the raw RINEX strings. Alloy 6.14 (83 samples) fills that range densely. Unit, lattice, cadence and converter are the same, and less than 1% of values fall in that tail.

## Judge checks

- `gate.py`: PASS, no warnings. Primary values 21,306,095, bytes 42,612,190, 733 samples, median 29,375, width [16].
- `verify.sh`, re-run by me: exit 0.
  - Decisions: keep 733, drop_few_values 3.
  - The independent reader byte-compared every sample and checked the index, segment table, decisions and manifest totals.
- Local-only build: `build.sh`, `build_s1c.py`, `rnx3s1c.py` and `verify_s1c.py` make no network calls. The download log shows 736 files, each validated by MD5 against the pinned ETag, gzip test and header parse.
- Bytes: I decoded all 733 samples with stdlib `struct`.
  - Global and per-firmware histograms, delta distributions, per-sample min/max/PRN/epoch counts, and sha256 uniqueness (all distinct).
  - Two co-temporal stations' G05 segments are equal at only 1–3% of positions, so there are no near-duplicates.
  - Segment heads show physical elevation arcs with tracking noise.
- Raw trace: on KAIK00NZL 2022/152 I parsed the header and G01 S1C myself. The first 1,098 sample values match exactly. Header: RINEX 3.05 O, TRIMBLE ALLOY 5.45, DBHZ, INTERVAL 30.
- Rights: I fetched the GeoNet policy and the AWS registry pages myself, and tallied the licence comments in all 736 headers (583 GeoNet pointer, 153 LINZ CC BY 4.0).
- Credentials: none. The only "token" strings are S3 continuation-token parameter names.
- Novelty:
  - `novelty.py --url` crashes inside the tool (Invalid IPv6 URL in an existing recipe), so I replaced the URL check with a grep of manifests and download scripts. The only other recipe from geonet-open-data is the seismic benchmark, under a different prefix.
  - `--terms`, `--type/--instrument/--archive` and `--vocabulary` show GNSS C/N0 only at u8 (Jammertest) and f64 (NOAA CORS), locally and downstream.
- Homogeneity: per receiver and firmware, the median is 437–441 for all firmware except NetR9 5.35 (one sample, 462), and about 49% of codes are odd everywhere. The only sub-regime is the low-tail density difference described above.
- Minor non-blocking notes:
  - The manifest's licence note overstates header uniformity (see above).
  - The origins note says BeiDou/Galileo appear "from 2025", but some 2022 Alloy files already carry them. This has no effect on the GPS S1C payload.
  - `scripts/__pycache__` is regenerated by the build but is gitignored repo-wide.
