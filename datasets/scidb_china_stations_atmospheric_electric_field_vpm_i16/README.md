# ScienceDB Chinese-station atmospheric electric field, int16 V/m

Ground field-mill records of the near-surface vertical atmospheric electric
field (potential gradient) from a Chinese atmospheric-electricity station
network, published on Science Data Bank (CAS) under CC BY 4.0:

| DOI | dataSetId | Stations (folder code) | Period | Files | Bytes |
|---|---|---|---|---|---|
| 10.57760/sciencedb.space.02503 (V1) | 166c3a324c394d6c955bcb83fdc7df4f | 123 (363 files), 124 (28, Oct-Nov), 24 (27, Jan; files `EF_024_*`) | 2022 | 418 | 458,320,735 |
| 10.57760/sciencedb.space.0033x (V1) | 01e5136d90c643048addb91e96a7f1b3 | 023, 123, 185 (115 each) | 2025-08-01..11-30 | 345 | 461,175,028 |

Station identification: the 2025 DOI states station 23 = Chuxiong (Yunnan),
123 = Lufeng (Yunnan), 185 = Zhuanghe (Liaoning). The 2022 DOI title names
Chuxiong, Mouding, Lufeng and Dali, but its files only carry codes 123, 124
and 24. Code 123 = Lufeng is corroborated by the 2025 DOI; the mapping of 24
and 124 to Chuxiong/Mouding/Dali is **not stated** in any metadata found
(DataCite, the ScienceDB detail page, Croissant). The recipe only uses the
codes; it does not claim which town each is.

## Material

One primary series, `efield_vpm_i16`: each kept station-day `.dta` file is one
little-endian int16 sample of the field in V/m, in source row order (about
1 Hz, 31K-86K rows per day; a few files are partial days).

Source rows look like `00:00:08  0.243\r\n` (2022: two spaces, trailing zeros
stripped, e.g. `0.27`) or `23:59:58 0.103\r\n` (2025: one space, always three
decimals). Values are kV/m with at most 3 decimals, i.e. an exact 1 V/m
lattice. The conversion is exact string/integer arithmetic:
`V/m = sign * (int(I)*1000 + int(FFF.ljust(3,'0')))`. No float is involved.

Observed quantization: consecutive differences are mostly 0, 2, 3, 5, 7, 8,
10, ... V/m, i.e. the instrument resolves about 2.5 V/m and the publisher
rounds to 1 V/m. The rounding phase differs between DOIs (2022 shows codes like
85/87/90, 2025 like 93/95/98). The recipe emits exactly the published codes and
does not attempt to undo the 2.5 V/m step.

Regimes: fair-weather days are smooth positive fields (tens to a few hundred
V/m, low entropy); disturbed days (cloud, rain, fog, dust) give negative and
fluctuating fields; thunderstorm days give multi-kV/m excursions with abrupt
lightning steps. All are the same quantity, unit and lattice from the same
instrument type; the disturbed days are kept as long as they fit in int16.

## Realized output (build 2026-12-22)

738 samples, 53,941,564 int16 values, 107,883,128 bytes, median 85,518 values
per sample, global range -32,395..29,690 V/m. Kept per DOI/station:
space02503 123: 343, 124: 28, 024: 27; space0033x 023: 115, 123: 110, 185: 115.
25 files excluded (24 int16 overflow, all station 123; 1 thin day), listed in
`manifest.toml`.

## Data quality notes (kept as published)

- Station 185 (Liaoning), roughly 2025-08-01..mid-September plus scattered
  later days: whole days sit near zero (e.g. 2025-08-01: -10..48 V/m, about
  20 distinct codes, mostly -3/0/-5). This looks like a sensor noise floor or
  an unexposed/offline mill rather than a real fair-weather field, which is
  normally around +100 V/m. From about 2025-09-17 the same station shows
  normal positive fair-weather days of +150..+650 V/m.
- Station 124 (2022-10-18..11-14) has a baseline stuck near -100 V/m
  (e.g. 2022-10-18: -115..-23 V/m) and moves to positive values only in
  November. This could be a zero offset or a sign/mounting effect; the source
  does not say which.
- These days are not constant and pass every syntax and range rule, so they
  are emitted exactly as published, with no subjective filter. 31 of the 738
  samples never exceed 100 V/m (24 at station 185, 7 at station 124); they
  are very low-entropy.

## Policy

- Timing: rows are emitted in file order. Duplicate seconds, skipped seconds,
  backwards steps, and the rows from the previous day's last seconds at the
  start of a file (e.g. `23:59:58`) are kept as written. No resampling,
  deduplication or gap filling. Timestamps are not emitted (the index records
  first/last second-of-day and the count of non-unit steps per sample).
- Malformed lines are fatal (download.sh, build.sh and verify.sh). One exception
  is tolerated: a run of NUL bytes that is a pure suffix after the final CRLF
  (logger padding). Exactly one source file has it: `space0033x/EF_123_20251013.dta`
  ends with 160 NUL bytes after its last row (09:25:05). Its MD5 matches the
  ScienceDB listing, so the padding is in the published file. The padding
  is dropped and its length is recorded as `trailing_nul_pad_bytes` in the index.
  A NUL byte anywhere else is still fatal.
- Whole station-day files are excluded, never clipped or trimmed, when:
  - they have fewer than 1,000 rows (thin partial-day files, e.g.
    `EF_123_20220716.dta` with 274 rows);
  - any value lies outside int16 (-32,768..32,767 V/m), e.g.
    `EF_123_20220820.dta` spans -40,857..55,850 V/m (169 rows beyond int16,
    likely saturation/glitch during a storm). Widening the whole family to
    int32 for a handful of days would be hollow;
  - they are constant.
  The realized list is pinned in `manifest.toml`
  `processing.excluded_source_files` and re-derived by `verify.sh`.

## Scripts

- `discover.sh <dir>`: documents how `sources.tsv` was resolved (getAllUrl
  listing + `childrenFileListByPath` size/MD5 + DataCite). Not used by the
  download path.
- `download.sh`: fetches the 763 URLs in `sources.tsv` with resumable curl,
  checks size and MD5 per file, then `efield.py check-download` re-checks
  every file and rejects any line that is not strict `HH:MM:SS value`.
- `build.sh`: parser self-test, then one `.bin` per kept file under
  `samples/<id>/efield_vpm_i16/` and `index/<id>/samples.jsonl`.
- `verify.sh`: independent Decimal-based re-parse of every source file, exact
  byte comparison of every sample, index field checks, exclusion list and
  manifest totals.

## License

CC BY 4.0 (DataCite rightsList of both DOIs; ScienceDB Croissant `license`).
Cite both DOIs (see `manifest.toml`).
