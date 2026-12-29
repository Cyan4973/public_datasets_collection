# ENA Illumina read-run base yield (base_count) uint64 development

## Outcome

Accepted `ena_portal_illumina_read_run_base_count_u64`. Each value is the
per-run sequencing base yield (`base_count`, the total bases one run delivered)
of a public Illumina read run in the European Nucleotide Archive. There is one
sample per `first_public` month, for the first month of every quarter from
2014-01 to 2026-10.

The local corpus already holds ENA material, but only per-read instrument
signals and qualities: 454 SFF flowgrams (u16), Ion S5 flow signals (i16),
GA II SRF intensities (u16) and FASTQ Phred scores (u8). This recipe adds a
different quantity: run-level instrument output yield, which is natively
64-bit.

The recipe uses the same ENA Portal API that fed the removed
`ena_portal_search` residual, so its shape was checked against that case
law. The removed recipe was a single 500-row search page that mixed
`base_count` with text lengths and collection years. This recipe keeps only
the one genuine measured field and takes it across the whole population:
13.65 million runs over 52 months.

## Source and rights

- Source: ENA Portal API (`https://www.ebi.ac.uk/ena/portal/api/`), `count`
  and `search` endpoints, `result=read_run`,
  `query=instrument_platform="ILLUMINA" AND first_public` within the month,
  `fields=base_count`, `limit=0`, `format=tsv`. Requests are anonymous GETs
  with no API key.
- Download: 52 months, all fetched in full mode with no half-month fallback.
  13,653,205 TSV rows and 288,557,578 bytes. In every month the row count
  equals both the count response and the 2026-12-25 probe count. Per-month
  raw-TSV SHA-256s are in `downloads/<id>/download_inventory.tsv`.
- License: INSDC open-data policy. Today's INSDC page says members "make
  exchanged data freely accessible without restrictive licensing" and commit
  to "free and unrestricted access to INSDC data resources". The EMBL-EBI Terms
  of Use (revised 2026-10-14) say EMBL-EBI "places no additional restrictions on
  the use or redistribution of the data". The accepted ENA recipes use the same
  basis. The sentence quoted in the manifest ("no use restrictions or licensing
  requirements ...") is the historic INSDC statement and no longer appears on
  the redirected page. That is a citation detail, as already recorded for the
  Ion S5 recipe.
- Drift: the read_run table is live. Late-public and suppressed runs can change
  counts on a re-download. The README documents this. `download.sh` enforces
  that rows equal the count, refetches by half-month if a full-month fetch
  fails twice, and stops if a month moves more than 2x from the probe count.

## Shape and conversion

- Natural record: all Illumina runs first made public in one calendar month.
  Each run is a single scalar, so monthly cohorts are the natural grouping, as
  in the accepted RDW and CBP precedents. Months are disjoint: 0 accessions
  appear in more than one month.
- Conversion: split each TSV row on TAB, then `int()` the `base_count`. Rows
  whose value is the ENA "not computed" sentinel `-1` are dropped: 64 rows
  (0.0005%) in 19 months, at most 15 in one month. No row had an empty value.
  Zeros are ENA's stored value and are kept verbatim: 616,547 values (4.52%),
  from 0.26% of a month (2025-10) to 41.8% (2014-07). Rows are sorted by
  (accession prefix DRR/ERR/SRR, integer serial) because the API order is
  unspecified, then packed as little-endian uint64 with `'<Q'`.
- Exclusions: no sibling columns are emitted (`read_count`, lengths,
  `instrument_model`, dates). `run_accession` is used only for ordering.
  Non-Illumina platforms are excluded server-side.

## Accepted output

- Primary series: `base_count_u64` (uint64, little-endian, native_numeric)
- Samples: 52
- Primary values: 13,653,141
- Primary bytes: 109,225,128
- Smallest sample: 17,891 values (2015-01)
- Median sample: 218,579 values
- Largest sample: 1,011,026 values (2023-07)
- Values ≥ 2^32: 11.91%
- Minimum value: 0
- Maximum value: 1,609,240,425,502 (2025-04)
- Aggregate SHA-256 (`build_stats.json`):
  `c86e097ed5ea7d00b258ce559959387945a27828a6875ffa7f98b96112e6e9a2`
- Strict v2: STRONG. Best bruteforce ratio 2.344 (top op `zl.sparse_num`),
  transformer gap -5.05%. The nearest family is
  `xatu_beacon_validator_balances_gwei_u64` at fdist 0.522 (d_bf 0.38). No
  redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/ena_portal_illumina_read_run_base_count_u64`:
  PASS with no warnings.
- `bash staging/ena_portal_illumina_read_run_base_count_u64/verify.sh`:
  VERIFY OK. It re-derives every sample independently with `csv` and
  `array('Q')`, requires byte equality, and checks index statistics, the
  sentinel share, degeneracy bounds and manifest totals. `build.sh` and
  `verify.sh` read only local `.data/downloads` files.
- Bytes: I decoded 10 months spread over 2014-2026 with `struct`.
  - Divisibility shows the reads × cycles lattice. 9-20% of nonzero values
    are divisible by 300 in every month, where chance would give 0.33%.
    Divisibility by 302 rises from 0.7% (2014) to 15% (2024), following the
    move to 2x151 chemistry. Multiples of 250 and 500 are prominent in the
    2014-2016 MiSeq 2x250 era.
  - 85-97% of values in a month are distinct.
  - Neighbouring runs of one submission share magnitudes, which is natural
    ordering structure. Adjacent equal values occur only at zeros.
  - 12 random raw-TSV rows matched their sorted positions in the samples
    exactly.
- Novelty:
  - `novelty.py --type/--instrument/--archive`: 0/0/0 matches.
  - `--terms base_count read_run`: matches only file-discovery metadata in
    accepted ENA signal recipes, plus the unregistered old drafts
    `ena_portal_search` and `ena_runs_portal`.
  - `--url` crashes on a malformed URL in another recipe. A direct manifest
    grep shows no accepted recipe using the portal search endpoint as
    payload.
- Rights: I fetched the INSDC page (via its redirect) and the EMBL-EBI Terms of
  Use with curl myself; the quotes above come from them. The scripts contain no
  credentials, and the recipe holds no personal data.
- Concerns weighed and accepted:
  - Zeros: they mean "statistics not computed", act as an in-place missing
    marker, and stay under 80% in every month.
  - Wide range: the spread across Illumina models (1e5 to 1.6e12) is the
    natural population of one unit.
  - API lineage: the source is shared with a removed residual, but the
    shape differs: one genuine measured field across the whole population.
- Live probe: a small API probe on 2026-12-29 timed out (server load). The
  acceptance rests on the validated local download, not on that probe.
