# R2R R/V Endeavor Furuno DS-50 Doppler speed-log water speed int16 development

## Outcome

Accepted `r2r_endeavor_furuno_ds50_doppler_speedlog_water_speed_centiknot_i16`. It holds R/V Endeavor's longitudinal speed through the water, measured by its Furuno DS-50 acoustic Doppler speed log. The values are logged by the NOAA Shipboard Computer System as NMEA `$VDVBW` sentences and stored as exact signed centi-knots in little-endian int16.

This is the first vessel speed-log or speed-through-water family in the corpus. The R2R archive already supplies five accepted recipes: Endeavor gyro heading u16, Sally Ride CTD winch tension i16, SBE911 fluorometer A/D u16, SeaSpy magnetometer f64 and Sikuliaq BGM-3 gravimeter u16. All of them use other devices and other filesets, so the novelty is a new quantity, not a new source or modality.

## Source and rights

- Source: R2R fileset API `https://service.rvdata.us/api/fileset/?device_type=speedlog`, which listed 1,034 speedlog filesets on 2026-12-22.
  - Selection: the 131 R/V Endeavor "Furuno DS-50" raw filesets in R2R format 100165 ("NOAA SCS ... NMEA0183 VBW").
  - 14 of those filesets are not online.
  - 9 are CC0 1.0 and were excluded by the screener's PDM-only instruction.
  - The 29 Falkor SKIPPER EML244 filesets in the same format drop out at the vessel/model filter.
- Pinned: 108 BagIt bags, EN566 (2015-09) to EN726 (2024-12), 319,245,312 tar.gz bytes in total. Each bag's service URL 303-redirects to the R2R Globus HTTPS endpoint.
- Integrity: the exact Content-Length of each bag, plus the size and md5 of all 875 payload members (from each bag's `file-info.txt`) and the tag-manifest md5s.
- License: every pinned bag's `bag-info.txt` reads `R2R-License: Creative Commons - Public Domain Mark 1.0`. download.sh checks this before each fetch (64 KB range GET) and again after it, and build.sh and verify.sh re-check it. Cite one DOI per fileset (`doi:10.7284/<fileset_id>`).

## Shape and conversion

- Natural record: one NOAA SCS log file, `data/SpeedLog-Furuno-VBW_YYYYMMDD-hhmmss.Raw`, normally one UTC day at ~0.5 Hz (about 43,196 lines).
- Line filter: a line is kept only if it has the SCS date,time prefix, a valid NMEA XOR checksum, exactly 10 data fields, field 1 matching `-?\d{1,3}\.\d\d`, and field 3 = `A`.
- Value: `sign*(whole*100+dd)`, computed in integers only, so `-00.00` becomes 0. The raw field is always fixed-width 6 characters, so the 0.01-kn lattice is native.
- Status-V rows (invalid water track) are skipped and counted, not zero-filled.
- Fields not emitted: the transverse water speed, the ground-speed fields (which copy the water speed with status V) and the stern fields.
- Whole-file drops: more than 1% rejected lines, fewer than 1,000 values, a constant value, or a timestamp overlap with a larger kept member of the same date. The overlap rule removes cross-bag turnaround-day copies.
- Ordering: values stay in file order, with no resampling.

## Accepted output

- Source members parsed: 875 (30,340,922 non-empty lines)
- Members dropped: 49
  - 44 had fewer than 1,000 values (restart fragments; 3 were empty).
  - 5 were same-date overlaps: 4 byte-identical cross-bag copies, plus the EN640 copy of 2019-07-09, which is a subset of the EN641 copy.
- Line rejections: 12 bad checksums, nothing in any other category.
- Status-V rows skipped: 25,909
- Primary samples: 826 (108 cruises, 1-27 samples per cruise, 2015-2024)
- Primary values: 30,159,453
- Primary bytes: 60,318,906
- Sample size: minimum 1,088 values, median 43,196, maximum 43,197
- Stored range: -611..1608 centi-knots, 2,067 distinct codes, 1,146,881 negative values
- Strict v2: OK. best_bf is 3.55 (zl.delta_int) and gap_pct is 0.19. The nearest family is tr_train `suitesparse_bcsstk18_gap` (fdist 0.296, d_bf 0.22, c_top3 0.44). There are no redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself: exit 0, 875 members re-derived by the independent regex-free parser, byte-identical, with manifest totals matched. build.sh and verify.sh read only local bags and contain no network calls or credentials.
- Bytes, inspected with stdlib `struct` over all 826 samples:
  - About 19% of values are in 0-1 kn and about 41% in 9-12 kn.
  - Mean |delta| per sample is 2.8/4.4/8.3 codes at p10/median/p90. The largest per-sample mode share is 10.5%; the global mode share is 0.33%.
  - There are no duplicate prefixes.
  - The 21 port-only samples make up 0.9% of values.
  - No sample exceeds 43,197 values, so the 0.5 Hz cadence is homogeneous across years.
  - The EN624 2018-10-10 extremes are one localised status-A plateau and step (915 values), kept as an instrument reading.
- Conversion: my own Decimal-based parser over 36 members (EN619, EN624, EN709) reproduced the stored int16 arrays exactly.
- Rights: I read `bag-info.txt` from all 108 local bags. All are PDM 1.0, Furuno DS-50, format 100165, device type speedlog, raw. A live range GET of EN653/140319 shows the same lines.
- Novelty:
  - `novelty.py --terms` (speedlog, VBW, speed log, Furuno, speed through the water, water speed) matched only this candidate.
  - `--type/--instrument/--archive` returned 0/0/0.
  - `--url` crashes on an unrelated recipe URL, so I grepped manifests for `rvdata` by hand: only the five other-device R2R recipes use it.
  - The vocabulary has no vessel speed-log family. The nearest speed families are road, wheel and train speeds.
