# NOAA NEFSC bottom-trawl survey length frequencies (SVLEN LENGTH, integer cm, uint8)

Measured body lengths in 1-cm classes from the NOAA Northeast Fisheries Science
Center (NEFSC) standardized bottom-trawl surveys of the Northeast US continental
shelf: the Fall survey (1963-2025, InPort 22560) and the Spring survey
(1968-2026, InPort 22561). Each sample is one survey cruise (`CRUISE6`). It holds
the `LENGTH` value of every row of the `UNION_FSCS_SVLEN` length-frequency table
for that cruise, in published row order.

## Source

| resource | bucket object | generation | bytes | GCS md5 (b64) |
|---|---|---|---|---|
| Fall | `nmfs_odp_nefsc/PARR/PEMAD/ESB/22560/22560_NEFSCFallFisheriesIndependentBottomTrawlData.zip` | 1773259069591344 | 24,733,173 | `jk215g2WGeJnOfegLQf35w==` |
| Spring | `nmfs_odp_nefsc/PARR/PEMAD/ESB/22561/22561_NEFSCSpringFisheriesIndependentBottomTrawlData.zip` | 1782398640410418 | 21,997,123 | `kN4zrB3GWw3PU0tUMXZE3A==` |
| Support tables | `nmfs_odp_nefsc/PARR/PEMAD/ESB/SVDBS/SVDBS_SupportTables.zip` | 1678463161517223 | 28,344 | `AbcEfWoXKHctxz1n3epmHA==` |

NEFSC refreshes these zips in place, so `download.sh` fetches them with
`?generation=` and fails on any size or MD5 mismatch. If NEFSC deletes an old
generation, the download fails instead of silently changing the data. Re-pinning
then means updating the generation, size and MD5 values, and the expected cruise
lists in `scripts/nefsc_svlen.py`.

Each survey zip has `SVBIO`, `SVCAT`, `SVLEN`, `SVSTA` and `SVDBS_CRUISES` CSVs.
The build reads only `SVLEN`, `SVSTA` (for per-cruise vessel codes) and
`SVDBS_CRUISES`.

## Rights

This is a U.S. Government work (NOAA NMFS NEFSC) and is in the public domain
under 17 U.S.C. 105. The InPort record 22560 states:

- Data Use Constraints: "User must read and fully comprehend the metadata prior
  to use. Applications or inferences derived from the data should be carefully
  considered for accuracy. Acknowledgement of NOAA/NMFS/NEFSC, as the source from
  which these data were obtained in any publications and/or other
  representations of these, data is suggested."
- Generic NEFSC boilerplate: "Data Access Policy: Available to qualified
  researchers." Its Data Access Procedure begins "Formal request in writing ...".
  Step 4 of the same procedure reads: "If data can be released, the data is
  downloaded and packaged for delivery electronically; or the requester may be
  directed to where the data is available online."
- The same record lists the exact anonymous bucket URL used here as its official
  "Distribution 1 ... Download URL". It answers "Do these Data Comply with the Data
  Access Directive?: Yes" and "Is Access to the Data Limited Based on an Approved
  Waiver?: No".

So the conflict resolves as follows. The written-request procedure is generic
center boilerplate for data that is not public, such as the "additional
non-representative tows [that] are available upon request only". The audited
standard-tow tables fetched here have been released for anonymous online
download by NOAA itself.

Acknowledgement: data from NOAA/NMFS/Northeast Fisheries Science Center, Fall
and Spring Bottom Trawl Surveys (InPort 22560, 22561).

## Quantity, units and lattice

InPort entity 33602 (`UNION_FSCS_SVLEN`) defines `LENGTH` as follows: "Measured
length of species in centimeters (cm). Measure method differs by species". The
column is NUMBER(5,2) with unit of measure cm. Most taxa are measured in whole
1-cm classes. Some are not. A probe of the 1963 Fall cruise showed American
lobster (SVSPP 301) with carapace size classes 4.3, 5.1, 5.9, ..., 12.2 cm, a
different lattice. Policy, identical in build and verify:

- A species whose non-blank `LENGTH` values are non-integer in at least 1% of
  its in-scope rows (pooled across both zips) is a sub-centimetre species. It
  is excluded entirely, and the drops are counted per species in
  `filtered/<id>/ingest_stats.json`.
- In the remaining species, blank, malformed, non-integer, zero and >255 values
  are dropped and counted per cruise. Values are never rounded or clamped.
- The build is fatal if all drops exceed 8% of in-scope rows, or if row-level
  drops (all reasons except species exclusion) exceed 1%.
- `EXPNUMLEN` (expanded count at length) is not emitted.

## Scope and sample boundary

- Cruises: rows of each zip's `SVDBS_CRUISES.csv` with `PURPOSE_CODE` 10 ("NMFS
  NEFSC BOTTOM TRAWL SURVEY") and that zip's season. That gives 62 Fall cruises
  (196307..202504; there was no Fall 2020 survey) and 59 Spring cruises
  (196803..202602). The cruise sets of the two zips must be disjoint; overlap is
  fatal.
- One sample per cruise, the natural survey unit. Cruises with fewer than 1,000
  kept values are not emitted and are listed in `ingest_stats.json`.
- Row order is the published file order: station > species > catch sex >
  ascending length. The data is never re-sorted. Rows repeated within a tow for
  different catch sexes are native and kept. The index records counts of
  same-length rows split by catch sex, and of fully repeated
  (ID, SVSPP, CATCHSEX, LENGTH) keys.
- The vessel and gear changed in 2009: R/V Albatross IV / Delaware II with the
  Yankee 36 trawl before, R/V Henry B. Bigelow with the 4-seam 3-bridle net
  after. This changes size selectivity but not the unit or the lattice. Each
  index row records `year`, `era` and the per-station `vessels` code counts from
  `SVSTA.SVVESSEL`.

## Output

- `samples/<id>/svlen_length_cm_u8/<SEASON>_<CRUISE6>.u8.bin`: raw uint8, one
  byte per kept SVLEN row.
- `index/<id>/samples.jsonl`: the standard fields plus `cruise6`, `season`,
  `year`, `era`, `vessels`, `dropped`, `max_length_raw`, `min`, `max`,
  `distinct_values`, `sha256`, `cruise_blocks`, `dup_key_rows` and
  `sex_split_same_length_rows`.
- `filtered/<id>/ingest_stats.json`: global drop counts, excluded species,
  dropped cruises and series statistics.

## Realized output (first build, 2026-12-22)

- 121 samples (62 Fall, 59 Spring), 3,209,436 uint8 values = 3,209,436 bytes.
  Per-cruise values: min 8,782 (Spring 202302, a Bigelow cruise of only 77
  stations), median 24,080, max 50,724. Median 21,966 before 2009 (87
  cruises) and 40,750 from 2009 (34 cruises). No cruise fell below 1,000, and
  every in-scope cruise has SVLEN rows. Stored values span 1..255 with 249
  distinct values.
- In-scope SVLEN rows: 3,383,054. Dropped: 173,618 (5.13%).
  - Species exclusion (sub-cm lattice), 173,554 rows: American lobster 301
    (98,226 rows, 88% non-integer), northern shrimp 306 (57,371 rows, 97%),
    Jonah crab 312 (17,789 rows, 44%), ridged slipper lobster 302 (81 rows,
    9%), ocean quahog 409 (87 rows, 21%). All are crustaceans or bivalves
    measured as carapace or shell size on a finer lattice.
  - Row-level drops, 64 rows (0.002%): 28 values >255 (genuine large sharks,
    rays and sturgeon, up to a 914 cm basking shark), 26 non-integer values in
    kept species (Atlantic rock crab, sea scallop, lady crab, surfclam, from
    1974-1981 and 1990; the largest raw value, 999.9 for a Jonah crab, belongs
    to an excluded species anyway), and 10 zeros.
  - The overall cap was raised from the authoring estimate of 5% to 8% after
    this build, because the five excluded species alone account for 5.13%. The
    1% cap on row-level drops is unchanged.
- Native repeats are kept: 63,544 rows repeat a length already seen for the
  same station and species under another catch sex, and 2,346 rows repeat a
  full (ID, SVSPP, CATCHSEX, LENGTH) key.
- Raw source errors are not filtered beyond the policy above. For example, one
  229 cm sand perch (SVSPP 530) record is implausible but within range, so it
  is kept.

`verify.sh` checks that `sample_count` and `total_size_bytes` in
`manifest.toml` match the output.

## Scripts

- `download.sh`: curl with `-C -` resume and a stall timeout, pinned
  generations, size and MD5 checks. `scripts/nefsc_svlen.py check-zip` then
  checks members, CRCs, headers and in-scope cruise lists.
- `build.sh`: runs the self-test (synthetic zips through both the build and
  verify derivations), then `build`.
- `verify.sh`: an independent re-derivation (`csv.DictReader` by header name,
  `Decimal` parse, independent sub-cm species detection). It compares bytes and
  index metadata, rejects degenerate samples (fewer than 10 distinct values, or
  one value above 50%), and checks floors and manifest totals.

All Python runs with `python3 -I`, standard library only.
