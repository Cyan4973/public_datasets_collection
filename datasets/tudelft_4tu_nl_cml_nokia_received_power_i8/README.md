# Netherlands NOKIA Commercial Microwave Link Min/Max Received Level, 2014, Int8

Source: *Four-year commercial microwave link dataset for the Netherlands*
(Overeem, Walraven, Leijnse, Uijlenhoet; 4TU.ResearchData, 2024),
doi:10.4121/be252844-b672-471e-8d69-27269a862ec1.v1, **CC BY 4.0** (item
metadata `license: {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/"}`).
The operator is T-Mobile NL, now Odido.

## Material

Cellular-backhaul microwave radios report, for every 15-minute interval, the
minimum and maximum **received signal level** in integer dBm
(`RF_INPUT_LEVEL_MIN`, `RF_INPUT_LEVEL_MAX`). Rain on the path attenuates the
signal. Each link has a stable baseline, typically between -40 and -60 dBm,
with multi-dB dips during rain, plus occasional fades, outages and
re-alignments. One sample is one NOKIA sub-link over calendar year 2014,
written as interleaved signed-int8 `[Pmin, Pmax]` pairs in timestamp order.

## Why `RawCMLdata.zip` and not `IDRawCMLdata.zip`

The item has two bulk archives:

- `IDRawCMLdata.zip` (9.47 GB) is one deflate member. It is the authors'
  RAINLINK-format conversion, mixes NEC rows (0.1 dB lattice) with NOKIA rows
  in time-major order, and can only be decoded from byte 0. A bounded prefix
  therefore yields only the first weeks of 2011, about 25% of it NEC. Its `ID`
  is derived from endpoint coordinates only, so parallel radios on one path
  share an ID.
- `RawCMLdata.zip` (12.57 GB) holds the **original operator export** as one
  gzip CSV per vendor per day (`RawCMLdata/<year>/NOKIA_FH_<M>-<D>-<YYYY>.csv.gz`,
  `NEC_...`). Each member can be fetched on its own with an HTTP range.

This recipe fetches only the 333 NOKIA members of `RawCMLdata/2014/`
(951,749,552 range bytes). That is a full seasonal year of NOKIA data with no
NEC bytes, within the screener's ~1 GB budget. 2014 was chosen over 2011-2013,
which cost 2.1-2.6 GB of NOKIA members each, to stay near that budget. The
network had fewer links in 2014 (about 850-1,650 per day).

Calendar days of 2014 that have no NOKIA member in the archive (32):
2014-05-08, 05-16, 08-04, 08-23 to 09-01, 09-27, 09-29 to 10-02, 10-04,
10-05, 10-18, 11-02 to 11-09, 12-05 to 12-07.

## Scripts

```bash
bash staging/tudelft_4tu_nl_cml_nokia_received_power_i8/download.sh
bash staging/tudelft_4tu_nl_cml_nokia_received_power_i8/build.sh
bash staging/tudelft_4tu_nl_cml_nokia_received_power_i8/verify.sh
```

`download.sh` (curl only):

1. Fetches the item JSON and checks: CC BY 4.0, the DOI, the
   `RawCMLdata.zip` UUID, size 12,570,246,522 and computed MD5
   `66f99c11ab3571137a5448c6abe1ad2a`.
2. Fetches the authors' `RawCML_to_RAINLINKFormat.R`, pinned by MD5.
3. Confirms the archive size with a one-byte range GET (`Content-Range`).
4. Range-fetches the zip64 central directory: 338,812 bytes, pinned by sha256.
   `scripts/zipmember.py plan` checks that each of the 333 members in
   `members_2014.tsv` matches it exactly (name, method, sizes, CRC-32, offset,
   range end).
5. For each member, one range request covers its local header up to the next
   entry. The script checks the local-header signature, name and method,
   inflates it, then checks size, CRC-32, gzip magic and the exact CSV header.
   It stores the inner `.csv.gz`. Re-runs skip members that are already stored.
6. Re-checks every stored member's CRC-32 and writes `inventory.json`.

`build.sh` (`scripts/build.py`, pure stdlib) works from local members only:

- Members are read in date order, rows in file order. A row is kept when it
  has 15 fields, `PERIOD_DURATION == 15`, a timestamp ending in seconds `00`
  (the same selection the authors' R script applies), and both levels are
  plain integers in -128..127. Every dropped row is counted by reason.
- **Sub-link key**: the exact tuple of all nine static descriptor columns
  (`LINK_ID, SITE_ID, SITE/FAR_END lat/lon, FAR_END_SITE_ID, FREQ, NAME`).
  `LINK_ID` plus `SITE_ID` alone is not unique: protected or parallel radios
  (for example `...#1-M` / `...#1-S`) share it and differ only in `NAME`.
- Records are sorted by the source timestamp, which is local Dutch time as
  exported. If a timestamp repeats, the earliest-arriving row is kept and the
  repeat is counted. Sub-links whose repeats exceed 1% of their rows are
  excluded as ambiguous: two radios with identical descriptors. Sub-links
  with fewer than 1,000 records (about 10 days), or with a constant series,
  are excluded and counted.
- Gaps are not filled. Each index row records `record_count`,
  `first/last_local_time`, `missing_steps_in_span`, `gap_count`,
  `duplicate_rows_dropped`, `pmin_gt_pmax_records`, min/max, sha256 and the
  sub-link descriptors (site IDs, coordinates in arc-ms, frequency in kHz,
  `NAME`).
- Sentinel-like levels are kept unchanged and counted in `build_stats.json`:
  -1 dBm, and floors near -100 dBm during outages.
  `ERR_SEC`/`ERR_SEC_SEVERE` are not used to filter: about a quarter of
  rows have nonzero errored seconds.

`verify.sh` (`scripts/verify.py`) re-checks every member's CRC-32. It then
re-derives all samples with an independent parser (`str.split`, a first-wins
dict per sub-link, string-sorted timestamps) and compares the bytes, the index
fields, min/max, the non-constant requirement, uniqueness, the manifest totals
and the floors. It fails if any source line contains a quoted CSV field.

## Homogeneity notes

- **One vendor and one export format.** All rows are NOKIA FlexiHopper and
  MetroHopper radios in one operator network. Every value is an integer on a
  1 dB lattice, the unit is dBm and the interval is 15 minutes. NEC data is
  never fetched.
- **Frequency bands.** Bands differ between sub-links: about 66% are 37-39
  GHz, about 24% are 25-26 GHz, and a few are 18-19 GHz or 58 GHz. The
  quantity, unit, lattice and generation process are the same, so bands are
  kept together. Each sample is one sub-link, so bands are never mixed within
  a sample. The frequency of each sample is in the index.

## Self-test (author phase)

`zipmember.py` was run on real probe ranges: three 2014 members and the real
central directory. It accepted the valid members and rejected a truncated
range and a bit-flipped range (CRC-32).

`build.py` and `verify.py` were run on those three real days plus a synthetic
member and an empty gzip member. The synthetic member covered: shuffled
timestamps, a repeated timestamp (first arrival won), and one row each for
period 5, non-zero seconds, a decimal level, a blank level, an out-of-range
level and a malformed row. It also had an ambiguous doubled sub-link, a
constant sub-link and a short sub-link. Every case behaved as specified.
`verify.py` reproduced every sample byte-exactly and caught a one-byte tamper.
In those three real days it also flagged 2 real ambiguous sub-links.

## Realized output

Build of 2026-11-30, from the 333 downloaded members (954,358,211 bytes under
`.data/*/<id>`). Statistics are in
`$DATA_DIR/filtered/<id>/build_stats.json`.

- Source rows read: 36,177,327. Rows dropped by the row filters: **0**. Every
  2014 row has 15 fields, period 15, seconds 00 and integer levels in range.
- Distinct sub-link keys: 1,720. Excluded: 88 with fewer than 1,000 records
  (20,840 rows) and 1 ambiguous key (57,449 rows; two radios with identical
  descriptors). Constant series: 0.
- **Samples: 1,631. Values: 72,198,076 int8, the same number of bytes.**
  Records per sample: min 1,240, median 26,787, max 31,928. The 2014 grid has
  35,040 steps, of which 31,964 distinct timestamps occur. Median values per
  sample: 53,574.
- Retained samples have no duplicate timestamps and no Pmin > Pmax records.
- Time window: local 2014-01-01 00:00 to 2014-12-31 23:45. Median coverage
  within each sample's span is 91%, with a median of 94 gaps per sample. Most
  gaps are the 32 missing days plus short reporting gaps. They are not filled.
- Values run from -127 to +6 dBm, and the most common levels are -44 to -55
  dBm. Sentinel-like values are kept as the source has them: 9,582 values at
  -1 dBm, 667,831 values at or below -95 dBm (448,405 at or below -100,
  outage or fade floors), and a single +6 dBm value in one sample.
- Bands per sample (GHz, truncated): 37-39: 1,211; 25-26: 306; 18-19: 50;
  57-58: 32; others (14-17, 24, 27, 31-32, 36, 40): 32.
- Signal character: consecutive Pmin deltas are 0 in 83.7% of records, ±1 in
  12.5% and |Δ| ≥ 2 in 3.8%. These are smooth, low-entropy series with rare
  rain or fade excursions.
- `ERR_SEC` was nonzero in 8,921,713 of the 36,177,327 rows (24.7%). These
  rows are not filtered.
