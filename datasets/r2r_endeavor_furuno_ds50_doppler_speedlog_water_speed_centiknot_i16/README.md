# R2R R/V Endeavor Furuno DS-50 Doppler speed log, longitudinal water speed (int16)

This recipe collects R/V Endeavor's (URI) longitudinal speed through the water,
measured by its Furuno DS-50 Doppler sonar speed log and logged by the NOAA
Shipboard Computer System (SCS) as NMEA `$VDVBW` sentences. The data come from
the raw speedlog filesets of the Rolling Deck to Repository (R2R). Each SCS log
file `data/SpeedLog-Furuno-VBW_YYYYMMDD-hhmmss.Raw` becomes one little-endian
`int16` sample of signed centi-knots. A full UTC day holds about 43,200 values
at 0.5 Hz.

## Material

- Instrument: Furuno DS-50 Doppler sonar speed log (acoustic water-track and
  bottom-track) on R/V Endeavor. R2R format 100165, "NOAA SCS ... NMEA0183 VBW
  format", process type raw, R2R device type `speedlog`.
- Line format (CRLF):
  `09/02/2015,13:22:23.125,$VDVBW,-00.01,-00.02,A,-00.01,-00.02,V,-00.02,V,000.00,V*59`
  holds the SCS date and time, then the VBW sentence (longitudinal and
  transverse water speed, water status, longitudinal and transverse ground
  speed, ground status, stern transverse water/ground speeds with statuses)
  and its XOR checksum. Speeds are always printed with two decimals:
  `ddd.dd` when positive, `-dd.dd` when negative.
- Primary series `longitudinal_water_speed_centiknot_i16`: field 1 x 100 as
  an exact signed integer (ahead positive, astern negative). Transit legs are
  noisy plateaus around 900-1300 (9-13 kn). Station and berth days sit near 0
  with small negative excursions. Manoeuvres give ramps and steps. Probes:
  -224..1333, 700-1,370 distinct codes per ~100k values, mean |delta| 3-8
  codes.
- No other series. The transverse water speed and the ground-speed fields are
  not emitted: the ground fields carry status V throughout the probes, and the
  transverse component is a different, small-amplitude regime. The candidate
  is scoped to the longitudinal water speed only.

## Scope and selection

- The R2R fileset API (`/api/fileset/?device_type=speedlog`, 1,034 filesets
  on 2026-12-22) lists 131 Endeavor "Furuno DS-50" raw filesets in format
  100165 (EN566, 2015-09, to EN736, 2025-09). The 29 Falkor "SKIPPER EML244"
  (electromagnetic log) filesets in the same format are excluded by the
  vessel/model filter.
- 14 of the 131 are not online. The API reports `is_bagged=false`, and the
  service answers "ERROR: fileset not found or not online": EN654, EN665.9,
  EN667y, EN681, EN685, EN697, EN713, EN719, EN728, EN729, EN731, EN732,
  EN733, EN736.
- 9 online bags declare CC0 1.0 (EN697A, EN697B, EN697C, EN723, EN725,
  EN727, EN730, EN734, EN735). The screening instruction for this candidate
  was to use only "Creative Commons - Public Domain Mark 1.0" bags, so they
  are left out even though CC0 is equally permissive. No bag in this group
  declares CC BY-NC-SA. All exclusions are listed in `skipped.tsv`.
- That leaves 108 bags (EN566-EN726, 2015-09 to 2024-12), 875 log files,
  2,578,978,568 bytes of ASCII, and 319,245,312 bytes of tar.gz. Each bag
  logs 0-2 days outside its depart..arrive dates (35 such days in total, see
  `sources.tsv`, `days_outside_cruise`). Port days are part of the instrument's
  natural record and are kept.
- Overlaps: 4 members are byte-identical copies of a day in the previous
  cruise's bag (EN639 2019-05-30, EN641 2019-07-06..08; see `files.tsv`,
  `duplicate_of`). Some turnaround days appear in two bags with different
  content, and loggers restart within a day (e.g. EN675 has five files dated
  2022-02-03). The build groups members by file date and drops any member
  that shares a timestamp with a larger kept member of its group, so no
  reading is emitted twice. Restart fragments that share no timestamp are
  kept if they have at least 1,000 values.
- Realized output (build 2026-12-22, `filtered/.../build_stats.json`): 826
  samples, 30,159,453 int16 values, 60,318,906 bytes, from 875 members
  (30,340,922 lines). 49 members dropped: 44 with fewer than 1,000 values
  (restart fragments and near-empty files, 3 empty) and 5 for overlapping a
  larger kept member of the same date (the 4 byte-identical copies plus one
  turnaround day where the EN640 copy of 2019-07-09 shares timestamps with the
  larger EN641 copy; see `file_decisions.tsv`).
  No file dropped as constant or for the 1% rejection limit. Line rejections
  overall: 12 bad checksums, nothing else. 25,909 status-V rows skipped.
  Stored range -611..1608 (the extremes are both in EN624 2018-10-10), median
  43,196 values per sample, 1,146,881 negative values.
- `sources.tsv` pins each bag: cruise, fileset, service URL, resolved Globus
  URL, Content-Length, Payload-Oxum, cruise dates and license. `files.tsv`
  pins each payload member's size and md5 from the bag's own `file-info.txt`
  (checked equal to `manifest-md5.txt`). `discover.sh` with
  `scripts/discover.py` regenerates all three tables from the API, 64 KB bag
  heads and HEAD requests.

## Scripts

- `download.sh`: for each pinned bag it first range-GETs 64 KB and checks
  `bag-info.txt`: the license must be PDM 1.0, the model Furuno DS-50, the
  format 100165, the process type raw, the device type speedlog, and the
  cruise and fileset must match. `file-info.txt` must also equal the pinned
  rows. Only then does it fetch the bag with resumable curl (`-C -`,
  stall-based `--speed-limit/--speed-time`, no max-time), and it checks the
  exact size. Finally it streams every bag (`tarfile` `r|gz`) and checks the
  tag-manifest md5s, the exact payload member set with sizes and md5s, and
  that each non-empty member starts with a `$VDVBW` line.
- `build.sh` (`scripts/speedlog_build.py`): streams each bag without
  extracting anything and re-checks `bag-info.txt` and every member's md5.
  Each line goes through a strict regex: SCS date and time, `$VDVBW`, NMEA
  XOR checksum, exactly 10 data fields, field 1 matching `-?\d{1,3}\.\d\d`,
  field 3 `A` or `V`. Only `A` rows are kept. `V` rows (invalid water track;
  about 0-1.5% of lines, sometimes with non-zero speeds) are skipped and
  counted. The value is `sign * (whole*100 + decimals)`, computed in integers
  and range-checked into int16. Output goes to
  `samples/<id>/longitudinal_water_speed_centiknot_i16/<cruise>_<stamp>.i16`.
  A whole file is dropped, never clipped, when it has more than 1% rejected
  lines, fewer than 1,000 kept values, a constant value, or a same-date
  overlap. Per-file counts go to `filtered/<id>/file_decisions.tsv`, drops to
  `dropped_files.tsv`, and totals to `build_stats.json`. Index min/max are
  computed from the stored int16 bytes.
- `verify.sh` (`scripts/speedlog_verify.py`): re-reads the bags and re-parses
  them with an independent byte-splitting parser that uses no regex. The
  checksum uses `functools.reduce`, the speed is read by concatenating whole
  and decimal digits, and the same-date overlap rule has its own code. It
  then checks the sample bytes, the index fields (sha256, and min/max from
  the stored dtype), the manifest `sample_count`/`total_size_bytes`, and the
  floors, and it rejects constant, near-constant (<3 distinct) and duplicate
  samples.

All scripts honour `DATA_DIR` (default `.data`, relative to the repo root or
absolute) and log to `$DATA_DIR/logs/<id>/`.

## Author-phase probes (2026-12-22)

- 1 MB range reads of 8 bags spread over 2015-2025 (EN566, EN614, EN642,
  EN663, EN691, EN709, EN727, EN735) showed the same 13-field line layout in
  every year, with zero malformed or checksum-failing lines. `V` rows were
  4-1,428 per ~100k lines.
- On 25 real members, the build parser and the verify parser produced
  identical arrays. A synthetic-bag self-test covered `-00.01`, `-00.00`,
  `327.67` (kept), `327.68` (rejected out of range), a bad checksum, a V row,
  a cross-bag superset day (the smaller copy was dropped), a disjoint restart
  file (kept), a 50-line fragment, an empty file, and a file with more than
  1% garbage. It also checked that a tampered sample byte fails verify.
- Early Strict v2 gate (`zlsim.py gate` on a scratch manifest pointing at 22
  probe days, 693,170 values): verdict OK, not redundant. The nearest is
  `nasa_pds_messenger_mag_edr_raw_counts_i16:sample_z_i16` at fdist 0.371.
  Own best ratio 3.71 (`zl.sparse_num`), production gap -0.26%, mode share
  0.03.
- `novelty.py`: the screener found no speed-log, VBW or vessel
  speed-through-water family. The other R2R recipes are different devices:
  gyro heading u16, gravimeter u16, winch tension i16, fluorometer A/D u16,
  magnetometer f64.

## Notes and risks

- One vessel, one sensor model, one logger and format, and one field and
  unit. Port days and underway days are two regimes of the same sensor
  stream, and both are kept as natural records.
- The 1,000-value floor drops short logger-restart fragments (about 33
  minutes at 0.5 Hz).
- Citation: one DOI per fileset (`doi:10.7284/<fileset_id>`), Rolling Deck to
  Repository (R2R) Program.
