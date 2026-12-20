# GRACE-FO Level-1A LRI phasemeter accumulator, GRACE C quadrant 0 (uint64)

Raw 64-bit phase accumulator of photodiode quadrant 0 of the GRACE-FO Laser
Ranging Interferometer (LRI) phasemeter on GRACE C (GRACE-FO 1). It comes from
the JPL Level-1A RL04 product `LRI1A` (DOI 10.5067/GFJPL-L1A04), mirrored
anonymously by GFZ ISDC. Each sample holds one UTC day: 822,906-834,970 records (25,027,939 values,
200,223,512 bytes over 30 days)
at ~9.664 Hz (103,476,821-822 ns steps), stored as little-endian `uint64` in
record order.

## Material

- Source member: `LRI1A_<date>_C_04.txt` inside
  `https://isdc-data.gfz.de/grace-fo/Level-1A/JPL/INSTRUMENT/RL04/<year>/gracefo_1A_<date>_RL04.ascii.LRI.tgz`.
- Value: `(phase0_int << 32) | phase0_frac`. The header documents the two
  columns as "Upper 32 bits from quadrant0 of photodiode (counts)" and
  "Lower 32 bits from quadrant0 of photodiode (counts)". Both are decimal
  uint32 words, and recombining them restores the native 32.32 fixed-point
  accumulator.
- Behaviour, from probes on real days: the per-record increment of `phase0_int`
  is about 34,000-47,000 counts and follows the orbital Doppler modulation.
  The lower word is full-entropy. `phase0_int` is kept in about
  [2^30, 3*2^30] and drops by 2^31 about every 53,000 records (~1.5 h). The
  u64 therefore shows a native sawtooth over roughly 4.6e18..1.4e19, about 16
  drops per full day. The recipe keeps that sawtooth: no unwrapping,
  differencing or reconstruction.
- Not emitted:
  - Quadrants 1-3 share the upper word and differ by about 3e5 in the lower
    word, so they are redundant siblings.
  - `piston_phase` is a float average of the four quadrants.
  - The GRACE D member comes from the transponder side, a different
    generation process.
  - The flags, SNR and noise columns, and the time tags. Gaps and the first
    and last time tags are recorded in the index.

## One regime: GRACE C as LRI reference

The LRI runs one satellite as the cavity-stabilised reference ("master") and
the other as an offset-phase-locked transponder. Over a reference day, the
phasemeter phase carries the inter-satellite Doppler. Over a transponder day,
the phase ramps at an almost constant rate: on 2022-06-14 the `phase0_int`
increment p1/p50/p99 was 40,420/40,421/40,421. Those are different
generation processes, so only reference days are kept.

The role was mapped on 2026-12-20 from the GRACE C housekeeping member
`LHK1A_<date>_C_04.txt` (first 512 KiB of 126 tarballs, every 10th candidate,
plus each day of both boundary weeks). On reference days `pdh_error_max`
(cavity Pound-Drever-Hall lock error) is nonzero and occasional
`role: master` records appear. On transponder days `pdh_error_max` is always
0 and `role: transponder` records appear. GRACE C was the transponder from
2022-02-23 (a mixed day) through 2022-09-16 (a mixed day). The window
2022-02-22..2022-09-17 is excluded from the selection.

On every day, build and verify re-check the role and fail on a mismatch:
- no `role:` record other than `role: master`;
- `pdh_error_max` nonzero in at least 90% of at least 100 reports;
- in every window of 6,000 consecutive nominal steps, the 5-95% spread of the
  `phase0_int` increment exceeds 50 counts. Reference days show at least
  ~340 counts and transponder days about 1.

## Selection

`discover.sh` and `scripts/select_days.py` take every
`gracefo_1A_<date>_RL04.ascii.LRI.tgz` dated 2019-01-01..2022-12-31 whose
listed size is at least 90M, minus the swap window. Tarballs without LRI data
are about 11M and partial-LRI days fall in between. That leaves 1,120
candidates. The script keeps 30 of them at evenly spaced positions:

- 26 days from 2019-01-01 to 2022-01-30;
- 2022-10-13, 2022-11-21 and 2022-12-31.

`sources.tsv` pins name, size, Last-Modified, ETag and the sha256 of the
validated 2026-12-20 download (enforced by download.sh and build.sh). The total download is
3,201,306,437 bytes (102.6-119.2 MB per file), about 6.7 MB kept per day. The
download/kept ratio is poor (~6%) because each tarball also carries the
LHK1A housekeeping, the LLT1A members and the GRACE D phase. No leaner
anonymous source exists (PO.DAAC requires an Earthdata login).

Known variation within the regime: the four files 2019-01-01..2019-06-14
use the older `prod_flag` layout `0000000111111111`, without the
fftSnr/noise columns; files from 2019-07-22 on use `0000111111111111`, and
2021-08-04 mixes both within the day. The L1A software_version differs
between processing epochs. Neither changes the phase0 columns. Both are
recorded per sample in the index.

Instrument restarts inside the window are kept as published (no row is
dropped):
- 2021-08-04: the LRI1A file starts at ~00:20:48 UTC (822,906 records). Its
  first three records are a relock transient (`phase0_int` 4,291,153,953 then
  871,819, then 155,286). After that the accumulator climbs from near 0 into
  the usual band over ~28,000 records, so this sample spans 6.7e14..1.84e19.
- 2021-09-19 opens with `phase0_int` ~3.47e8, below the band, and climbs into
  it over ~17,700 records.
- 2021-10-30, 2022-01-30 and 2022-12-31 are 1,400-6,200 records short of a
  full day, because the file starts late or ends early. No sample has an
  internal time gap.
- All other days stay within about 120 records per day outside
  [2^30, 3*2^30], those just above 3*2^30 before each wrap. Apart from the
  2^31 wraps, every `phase0_int` step lies in (30,000, 50,000) counts, except
  the 3 transient steps on 2021-08-04.

## Scripts

- `download.sh` fetches the 30 pinned LRI tarballs: resumable `curl -C -`
  into a `.part` file, stall-based abort, no `--max-time`. It checks size and
  gzip magic, then runs `scripts/lri.py validate-downloads`: md5 of every
  member against the in-tarball `checksum`, LRI1A header identity
  (title/platform/source/DOI/license/date/num_records) and the LHK1A role
  check.
- `build.sh` runs the synthetic self-test, then streams each tarball and parses
  LRI1A with the column layout derived from the header and `prod_flag`. It
  writes one `.u64le.bin` per day plus
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` independently re-derives every sample (random-access tar, regex
  row parser, `struct.pack('<Q')`) and byte-compares. It also re-checks the
  role from housekeeping and from the stored payload, plus the index fields,
  stored-dtype unsigned min/max, gaps, distinct hashes, floors and manifest
  counts.
- `discover.sh` documents how `sources.tsv` was resolved and is not part of
  the acceptance path.

## Missing values

There is no fill value. A row whose `prod_flag` lacks both phase0 words is
excluded and counted; a row with only one of the two words is fatal. Gaps
are not filled; they are listed. `qualflg` and `prod_flag` patterns are counted,
never used to drop rows. Structural violations (token count, time order,
day window, num_records, word range) are fatal.

## License

The NASA Earth Science data policy applies. Each member header declares
`license: https://science.nasa.gov/earth-science/earth-science-data/data-information-policy`.
The Earthdata Data Use Guidance designates NASA-led mission data without a
marked restriction as CC0. Cite DOI 10.5067/GFJPL-L1A04.
