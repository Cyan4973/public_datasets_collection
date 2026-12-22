# ODRÉ / RTE CWE flow-based CNEC PTDF FR->BE int32 development

## Outcome

Accepted `odre_rte_cwe_flowbased_cnec_ptdf_fr_be_i32`, the first operational
market-coupling grid-sensitivity family in the corpus. Each sample is one
French Critical Network Element & Contingency (CNEC): its hourly day-ahead
(J-1) flow-based zone-to-zone Power Transfer Distribution Factor FR->BE, as
published by RTE for the CWE flow-based era. Values are stored exactly as
signed int32 counts of 1e-5.

The closest existing material is unrelated. Grid frequency, interconnector
MW flows, EIA-930 balances and the synthetic DeepMind OPFData ACOPF solutions
(64-bit) are not TSO-computed linear flow sensitivities. Novelty kind:
`new_quantity`.

## Source and rights

- Source: ODRÉ (Open Data Réseaux Énergies) Opendatasoft Explore API v2.1
  - `monitoring-capacites-echanges-cwe`: 571,431 rows, 2019-12-31T23:00Z to
    2020-12-31
  - `monitoring-capacites-echanges-cwe-2021-2022`: 930,776 rows, to
    2022-06-08
- Both datasets are frozen: data last modified in 2023-07. CWE flow-based
  ended when Core flow-based went live.
- Download: 32 UTC-monthly six-column projected CSV exports, 162,718,223
  bytes. Each month is checked for the BOM, the exact header, in-month UTC
  timestamps and a pinned row count. A sha256 inventory goes to the logs.
- License: Licence Ouverte v2.0 (Etalab). Both metadata records state
  `license = "Licence Ouverte v2.0 (Etalab)"`, link to the Etalab v2.0 PDF,
  and name RTE as publisher; `download.sh` re-checks all three fields. The
  licence permits reuse, redistribution and commercial use with attribution.
- No credentials and no personal data: the content is grid-model
  sensitivities of transmission assets.

## Shape and conversion

- Natural record: one physical CNEC record, keyed by (direction, CNE EIC,
  contingency EIC; empty contingency = N state). It is the time-ordered
  sequence of the hours actually published; gaps are not filled.
- Kept rows:
  - `echeance == J-1`, 1' time frame aliases only. In N state, 10'/20' always
    equal 1'. In N-1 they carry post-curative topologies (they differ in 88k
    and 253k of about 275k hours) and are excluded as correlated siblings.
  - One direction per (element, contingency) pair: the one with more hours,
    Exp on ties. Exp/Imp are near-mirrors, exactly negated in only 1,228 of
    73,800 common hours, with max |Exp+Imp| = 0.12559.
- Missing contingency EIC: RTE left the N-1 contingency EIC empty from 2022-01
  onward. It is recovered from rows with the same (CNE EIC, time-frame-stripped
  name), only when that mapping is unique: 179 keys, 0 ambiguous, 165,783 rows
  recovered, 39,688 unrecoverable dropped.
- Records under 168 hours (30 of them, 1,414 values) and constant records are
  dropped. 16 hours where aliases conflict are resolved by alias priority.
- Excluded columns: the other 51 hub PTDF columns (linear-combination
  siblings), the MW margins, and the Core-era dataset (different schema).
- Conversion: `Decimal(text).scaleb(5)` must be integral with |v| ≤ 100,000,
  then it is packed `<i4`. The source publishes exactly 5 decimals. The
  observed raw maximum |PTDF| is 0.46150, and 6.56% of raw rows fall outside
  int16, so int32 is the smallest exact standard width.

## Accepted output

- Primary samples: 45 (11 N-state, 34 N-1; 13 Exp, 32 Imp)
- Primary values: 409,142
- Primary bytes: 1,636,568
- Sample length: min 185, median 7,755, max 21,056 values
- Value range: -38,337 .. 46,114 (1e-5 units); 68,226 distinct values
- Values outside int16: 22,628 (5.53%)
- Span: 2019-12-31T23:00Z .. 2022-06-08T21:00Z
- Strict v2: OK. Nearest is
  `physionet_senssmarttech_ads1298_raw_ecg_lead2_counts_i32` (fdist 0.221,
  d_bf 12.1%, c_top3 12.6%). best_bf 3.456 with top op `zl.delta_int`;
  gap_pct 0.01.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself: `verify_ok`
  with all of the numbers above.
- `build.sh` and `scripts/odre_ptdf.py` contain no network calls; they read
  only local monthly CSVs.
- License: I read `metas.default.license`, `license_url` and `publisher` in
  both locally fetched metadata JSONs.
- Bytes: I decoded all samples with `struct`. Every stored value is one of the
  values published at its hour for its key (45/45 hour-aligned). Every raw
  value is on the 1e-5 lattice with at most 5 decimals.
  - Hour-to-hour deltas: median |d| 28, p99 1,104; 1.3% zero steps.
  - Bits 16-31 are pure sign extension (0x0000 or 0xFFFF). This is the minimal
    exact standard width, not a widened code: int16 cannot hold 5.5% of the
    values.
- Alias audit: listing every alias per kept record shows the sign changes
  occur inside a single source alias. No record mixes opposite-orientation
  (O-E/E-O) aliases.
- Pairwise near-duplicates over common hours:
  - One pair matches heavily: a 284-value temporary record (Avelin Gavrelle
    under Lonny Vesle) equals the N-state Avelin Gavrelle record in 60% of
    hours.
  - Every other pair is at or below 10% exact equality; the smallest mean
    absolute difference is 125 units. These records are correlated N/N-1
    siblings, not clones.
- Novelty:
  - `novelty.py` term and host queries matched only this candidate.
    `--type/--instrument/--archive` returned 0/0/0.
  - Full-URL queries crash inside `urlparse` (a tool bug, not a recipe
    problem), so I confirmed with a grep of manifests and the registry.
- Notes for the record:
  - The payload is modest at 1.6 MB, but it is the complete CWE-era
    population of French CNEC records for this column.
  - One EIC re-coding splits the Avelin Mastaing 2 N-1 record into two records
    that never overlap in time (CNE 17T-FR-00000001G until 2020-03-31, then
    17T-FR-00000055U).
