# LLNL LAST Lassen: per-job per-node InfiniBand traffic counters (uint64)

Per-(job allocation, compute node) InfiniBand data counters of the LLNL Lassen
supercomputer (IBM AC922, POWER9 + NVIDIA V100, Mellanox EDR InfiniBand),
recorded by IBM Cluster System Management (CSM) from 2018-08 to 2020-11. Source:
LLNL Livermore Archive for System Telemetry (LAST),
`Lassen-Supercomputer-Job-Dataset`, CC BY 4.0, release LLNL-MI-861648.

## Source and license

- Repository: https://github.com/LLNL/LAST/tree/main/Lassen-Supercomputer-Job-Dataset
- `final_csm_allocation_node_history.csv`: Git LFS object, 715,091,060 B,
  sha256 `d521b564…eccc`. One row per (allocation, node). Columns used:
  `allocation_id`, `ib_tx`, `ib_rx`.
- `final_csm_allocation_history_hashed.csv`: Git LFS object, 361,768,711 B,
  sha256 `8d2429f0…c190`. Only `allocation_id` and `begin_time` are used, to
  assign each allocation to a calendar month.
- The license comes from the dataset folder README ("### License: Creative
  Commons Attribution 4.0 International Public License, Release Number:
  LLNL-MI-861648"), with the CC BY 4.0 legal code (`LICENSE.md`) in the same
  folder. Cite: "Monitoring Large Scale Supercomputers: A Case Study with the
  Lassen Supercomputer", IEEE Cluster 2021, DOI:10.1109/Cluster48925.2021.00057.
- `final_csm_step_history.csv` (2 GB) is not downloaded.

## Quantity and unit

The IBM CSM database appendix
(https://cast.readthedocs.io/en/latest/csm/csmdb/csm_db_appendix.html,
`csm_allocation_node_history`) defines the fields as:

- `ib_tx`: "total count of data octets transmitted on all port VLs (1/4 of a
  byte) during the allocation"
- `ib_rx`: "total count of data octets received on all port VLs (1/4 of a
  byte) during the allocation"
- "Negative values represent the start reading, indicating the end was never
  writen to the database."

These values are deltas of the InfiniBand port data counters over a job's
lifetime, in CSM-reported counter units. The InfiniBand PortXmitData and
PortRcvData counters count 4-octet words, which is presumably what "1/4 of a
byte" means. No unit conversion is applied. About a quarter of the values are
multiples of 4, so the data sits on no byte lattice either.

## Samples

One sample per series per calendar month of allocation `begin_time`. A sample
holds the counter of every node row of every allocation that began in that
month, in published node-history row order (allocation_id ascending, which is
chronological). Single allocations (1 to ~4,000 nodes) are too small to be
samples, so the month is the natural record boundary, as in the Eagle
per-submit-month job recipe. Output files:
`samples/<id>/ib_tx_u64/YYYY-MM.u64` and `samples/<id>/ib_rx_u64/YYYY-MM.u64`,
raw little-endian uint64.

## Missing-value policy (identical in build and verify)

- `ib_*` that is blank or `NA`: dropped, counted as `missing`.
- `ib_*` that is negative (CSM start-reading sentinel): dropped, counted as
  `negative_start_reading`.
- `ib_*` that is >= 2^62: dropped, counted as `int64_overflow_artifact`.
  On the pinned data this hits 80 rows per series (1 in 2018-10, 79 in
  2018-12). Every such value lies within 5e14 of 2^63-1 (about 9.22e18),
  while the largest kept value is about 5.75e14 (ib_rx; about 1.50e14 for
  ib_tx) and no value falls between 1e15 and 9.2e18. These look like int64 overflow or reset artifacts of the
  CSM end-minus-start delta. EDR line rate rules out ~9e18 four-byte words
  for any job.
- Node rows of allocations without a valid `begin_time`: dropped, counted as
  `no_allocation_begin_month`.
- Zero is a valid counter value and is kept. Non-integer text is fatal.

Counts are listed per month in the index field `skipped` and in
`filtered/<id>/ingest_stats.json`.

## Month retention

- Stub rule: drop a month whose joined node-row count is below 0.05 × the
  median month count. The first month, 2018-08, has about 10 test
  allocations.
- Degenerate rule: drop a month where more than 50% of valid `ib_tx` values
  are 0 or 720, the placeholder readings of the earliest test allocations.

Dropped months and their reasons are recorded in `ingest_stats.json`.

## Realized scope (pinned inputs)

- 1,467,746 allocations have a valid `begin_time` (none invalid); all
  6,800,926 node rows join to a month.
- 28 months found. 2018-08 is dropped by the stub rule (10 node rows). No month
  triggers the degenerate rule: the highest 0/720 share in a kept month is
  0.2% (2019-01).
- 27 samples per series (2018-09 .. 2020-11), 59,746 .. 608,182 values each,
  median 223,833.
- Per series: 6,647,631 values, 53,181,048 B. Dropped per series: 127,264
  missing, 25,941 negative, 80 overflow artifacts.
- Total primary output: 54 samples, 106,362,096 B.

## Homogeneity notes

One machine, one telemetry framework, one table, one counter definition.
`ib_tx` and `ib_rx` are separate series, never interleaved. They belong to
the same regime, so the plan was to keep only `ib_tx` if Strict v2 flagged
them as sibling clones. It did not (`sibling_clones: []`): best brute-force
ratios are 2.28 (tx) and 2.17 (rx), and the nearest reference neighbours
differ. Rows where tx == rx make up 0.06% of the values. Both are kept. GPFS, energy, CPU and memory columns are deliberately excluded:
they have different units and lattices, and GPFS is -1 in early rows.

## Scripts

- `download.sh`: curl only. It fetches README/LICENSE and the LFS pointers
  (the oid/size must match the pins), then resumably downloads both LFS
  objects (`-C -`, stall limits, no `--max-time`), checks sha256 against the
  pinned oids, and validates headers and row counts.
- `build.sh`: runs `scripts/build_lassen_ib.py` (csv.reader).
- `verify.sh`: runs `scripts/verify_lassen_ib.py`. This is an independent
  decoder (csv.DictReader by column name for the allocation table, raw line
  splitting by header index for the node table, struct `<Q`) that
  checks bytes, index fields, retention, drop counts, degeneracy and
  manifest totals.
