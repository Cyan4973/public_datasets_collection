# ODRÉ / RTE CWE flow-based CNEC PTDF FR->BE (int32, 1e-5 units)

RTE publishes on ODRÉ, for every market time unit (hour) of the CWE flow-based
day-ahead capacity calculation, the zone-to-zone PTDFs of each French Critical
Network Element & Contingency (CNEC). This recipe collects **one column**,
`ptdf_fr_be`: the per-unit change of the flow on the branch per 1 MW of
FR->BE exchange. One sample is the complete hourly J-1 history of one physical
CNEC record across the CWE flow-based era (2019-12-31 23:00 to 2022-06-08 21:00
UTC). Values are stored exactly as signed int32 counts of 1e-5.

- Source: `monitoring-capacites-echanges-cwe` (2020, 571,431 rows) and
  `monitoring-capacites-echanges-cwe-2021-2022` (930,776 rows), ODRÉ Explore
  API v2.1. Both are frozen; data was last modified in 2023-07. The Core-era successor
  dataset (from 2022-06) has a different, EIC-keyed PTDF schema and is excluded.
- License: Licence Ouverte v2.0 (Etalab), read from the `license` field of
  both dataset metadata records and re-checked by `download.sh`.

## Download

`download.sh` fetches the two metadata JSONs and 32 monthly CSV exports
projected server-side to six columns (`pas_de_temps_concerne_mtu`,
`nom_de_la_cnec`, `code_eic_de_la_cne`, `code_eic_de_la_contingence`,
`echeance`, `ptdf_fr_be`). The ODS export is generated on the fly and ignores
`Range`, so it is split by UTC month (2-8 MB each) instead of resumed. Each
month is validated before it is kept: BOM, exact header, every timestamp inside
the month in UTC, and the row count pinned from the ODS aggregate API. Total is
about 170 MB. A sha256 inventory of the realized files goes to
`logs/<id>/download_sha256.txt`.

All three time frames and both directions are downloaded on purpose. That way
the build can record, in `ingest_stats.json`, how the dropped aliases relate to
the kept ones.

## Record definition (dedup of CNEC aliases)

`nom_de_la_cnec` is free operator text. One physical element and contingency
appears under several aliases:

| alias axis | what probing showed (June 2020, June 2021) | treatment |
|---|---|---|
| time frame `- 1'`, `- 10'`, `- 20'` | N state: all three identical. N-1: **not** identical. Exp BE-FR CNECs have 1'=10'≠20'; Imp French CNECs have 1'≠10'=20'. The differences reach 0.15, reflecting post-curative topologies. | keep **1'** only. It is always present and always has the most rows. |
| direction `Exp` / `Imp` | **Not** exact negations: Exp N Avelin Avelgem 0.24189 against Imp −0.24279. Exact negation in 3 of 4,968 common hours, with a max \|Exp+Imp\| of 0.0189. | near-mirror sibling. Keep **one direction per (CNE EIC, contingency EIC)**: the one with more published hours, Exp on ties. |
| annotations (`refPra`, `avant RDCR`, `(-> 03/07)`, `NEW`, `RVU`, …) | the same EIC pair under a different label, mostly over disjoint periods | merged into the EIC-keyed record. If aliases disagree in the same hour, the alias with the most hours wins and the hour is counted in `conflict_hours`. |

Record key = (direction, `code_eic_de_la_cne`, `code_eic_de_la_contingence`).
An empty contingency means the N state.

**Missing contingency EIC on N-1 rows.** From 2022-01 to the end of the era,
RTE left `code_eic_de_la_contingence` empty on *every* N-1 row; before that it
was empty only sporadically. Dropping these rows would cut every N-1 record at
2021-12. Instead, the build recovers the contingency EIC from rows with the same
(`code_eic_de_la_cne`, CNEC name without the time-frame suffix) that do carry
it. Recovery happens only if that mapping is unique. Over the full era, the 179
(CNE EIC, name) keys that carry a contingency map to exactly one EIC each, so
there is no ambiguity. Results across all time frames: 165,783 J-1 rows
recovered, 39,688 unrecoverable and dropped (date-annotated aliases such as
`... -> 17/06` that never carried the EIC). Verify applies the same rule with
its own implementation.

Rows are dropped and counted when:
- `echeance` is not `J-1`
- the name is `Not provided` or has no direction/state token
- the CNE EIC is missing
- the name says N but a contingency EIC is set (never happens), or the name
  says N-1, the contingency EIC is empty, and the name-based recovery above
  fails
- the PTDF is empty

The 2020 and 2021-22 datasets do not overlap in time and are joined on the EIC
key. Records with fewer than 168 hourly values (one week), or with a constant
value, are dropped. The screener expected exact copies and negations; the data
contradicts that (see the table), and the build re-measures it over the full
era in `ingest_stats.json`.

## Conversion and output

`Decimal(text).scaleb(5)` must be integral and |value| ≤ 100,000; it is packed
as `<i4`. Hours are sorted in UTC. Missing hours are not filled: each sample is
the sequence of published hours. Realized scope: **45 samples, 409,142
values, 1,636,568 bytes**, with a median of 7,755 values (range 185 to 21,056)
and 68,226 distinct values across the series. 11 samples are N state and 34 are
N-1; 13 are Exp and 32 are Imp.

Full-era alias statistics (`filtered/<id>/ingest_stats.json`):
- Exp/Imp: 13 EIC pairs publish both directions. They share 73,800 hours, of
  which 1,228 are exact negations, with a max \|Exp+Imp\| of 0.12559.
- Time frames, within the selected keys: N state 10' and 20' always equal 1'.
  For N-1, 10' differs from 1' in 88,282 of 275,719 hours, and 20' differs in
  252,604 of 275,321 hours.
- 16 hours in kept records had conflicting aliases and were resolved by alias
  priority.

Width: observed |PTDF| reaches 0.4615 (46,150 units, 17 bits). About 7% of raw rows
exceed the int16 range, so int32 is the smallest standard width that holds the
lattice exactly.

## Verify

`verify.sh` re-derives every record with a second implementation (DictReader,
its own grouping, a float-rounding cross-check against the Decimal path). It
then checks:
- payload bytes and the sample set
- index typing, sha256, min/max and value counts
- the manifest `sample_count` and `total_size_bytes`
- median ≥ 1,000 values and the aggregate floor
- no constant or all-zero sample, |v| ≤ 100,000, and at least 1,000 distinct
  values across the series

## Known limitations

- 45 natural records: the source publishes only ~25 distinct French CNEC
  element/contingency pairs per month.
- Records are EIC-keyed, so an EIC re-coding splits one physical element into
  two records that do not overlap in time. Example: `Avelin Mastaing 2` was CNE
  17T-FR-00000001G until 2020-03-31, then 17T-FR-00000055U. The two records
  share no hours and no values; they are not merged.
- Several short records (185 to ~600 hours) are temporary operator CNECs
  (RDCR or outage configurations). They are kept because they pass the
  one-week floor.
- The post-curative 10'/20' N-1 values and the opposite-direction aliases are
  real, distinct published numbers. They are excluded as correlated siblings,
  not because they are copies.
- The other hub PTDFs (`ptdf_fr_de`, `ptdf_be_nl`, …) are siblings of this
  column and are not collected.
