# PRIDE MaxQuant proteinGroups.txt raw per-experiment intensities (int64)

This recipe emits one sample per PRIDE project. Each sample holds the
`Intensity <experiment>` columns of the author-deposited MaxQuant
`proteinGroups.txt`, as native little-endian **int64**, column-major
(experiment 1's protein-group vector, then experiment 2's, ...). These are raw
label-free MS1 protein-group intensities: the summed precursor ion intensity of
the peptides assigned to each protein group, printed by MaxQuant as integers
with mostly 5 significant digits. A 0 means "not quantified".

## Source, license, selection

- PRIDE Archive (EMBL-EBI) REST API v3 plus the public FTP tree (anonymous
  HTTPS; `download.sh` falls back to `http://` because the proxy has
  intermittently refused HTTPS CONNECT to `ftp.pride.ebi.ac.uk`).
- License: every selected project record carries
  `"license" : "Creative Commons Public Domain (CC0)"`. `download.sh` re-fetches
  each record and fails unless that exact value is present.
- `discover.sh` resolved the pinned list `scripts/projects.tsv` on 2026-12-20
  using small requests only (search pages, per-project JSON, file listings, and
  a 256 KiB range probe of each candidate table):

| step | rule | projects |
|---|---|---|
| search | v3 `keyword=proteinGroups`, pageSize 100, paged in default and accession order, union | 2,987 |
| candidates | lists `proteinGroups.txt`; published 2025-01-01..2026-12-20; instruments all in {Q Exactive, Q Exactive Plus, HF, HF-X, Exploris 120/240/480, Orbitrap Fusion, Fusion Lumos, Fusion ETD, Eclipse, Ascend}; no TMT/iTRAQ/SILAC/dimethyl/ICPL/isotope-label method declared | 434 |
| metadata | record license CC0 (all 434 were); exactly one uncompressed `proteinGroups.txt` <= 15,000,000 B (97 larger tables skipped) | 337 |
| header probe | MaxQuant header (Protein IDs, Majority protein IDs, Reverse, contaminant column); no `Reporter intensity*`, `Ratio X/Y*` or `Intensity L/M/H` column; no Perseus `#!` row; >= 5 kept probe rows; integer-only Intensity cells; non-constant | **170** |

Header-probe rejections: 121 non-integer cells, 14 labeled designs, 11 with no
kept rows in the probe, 11 non-MaxQuant layouts, 7 with too few probe rows (very
wide tables), 2 empty, 1 with no contaminant column. The pinned 170 tables total
652,658,815 bytes and carry 2,149 Intensity columns. The largest table is
13.6 MB. Instruments: Q Exactive HF 60, Q Exactive 35, Fusion Lumos 22,
Exploris 480 19, HF-X 10, QE Plus 9, Fusion 8, Eclipse 4, Exploris 240 2,
Fusion ETD 1.

The bound is the publication window, not the floor. The full keyword
population (2015-2026) has about 1,650 modern-Orbitrap projects with a
`proteinGroups.txt`, and the 2025-2026 window keeps the download near 0.65 GB.

## Column and row policy

- Primary columns: every header matching `^Intensity .+` (one per MaxQuant
  experiment), in header order. The bare `Intensity` column is the sum over all
  experiments, on a different scale, and is used only when a table has no
  per-experiment columns (single-experiment designs).
- Never used: `LFQ intensity *` (normalized), `iBAQ *`, `Intensity L/M/H *`
  (SILAC), `Reporter intensity *` (TMT), ratios, counts and scores. Tables with
  SILAC or TMT columns are excluded entirely.
- Rows with `+` in `Reverse`, `Potential contaminant` (legacy `Contaminant`) or
  `Only identified by site` are dropped. The remaining rows are kept in file
  order.
- Exact-integer rule: every kept Intensity cell must match `^[0-9]+$` and fit
  int64. MaxQuant 2.x writes some values as double round-trip text, for example
  `1618199999.9999998` for 1.6182e9. A table with any such cell, or any other
  non-integer text, is **excluded as a whole project**: never rounded, never
  partly kept. The probe already removed 121 tables for this reason. Cells
  beyond the probed 256 KiB can only be checked after download, so `build.sh`
  applies the same rule to the full file and logs each exclusion in
  `filtered/<id>/project_stats.json`. `verify.sh` re-derives that set
  independently.
- Duplicates: a project whose int64 block is byte-identical (MD5) to that of an
  earlier accession is skipped and logged.
- Zeros are genuine "not quantified" entries and are kept (41% of cells in the
  probes).

## Width honesty

The source is integer text. In the probes (190,700 cells from the 170 table
prefixes), 2.2% of cells are >= 2^31, 1.3% are >= 2^32, and the maximum is
5,533,800,000,000. int64 is therefore the smallest native integer container.
Most values still fit in 32 bits, so the upper bytes are mostly zero; that is a
property of the material, not padding added here. Nonzero values have 5
significant digits in 90% of cells, 4 in 9% and 1-3 in the rest, so the decimal
values end in runs of zeros.

## Files

- `discover.sh`: reproducible selection; writes `projects.tsv` to a scratch
  directory, not into the recipe.
- `scripts/projects.tsv`: the pins (accession, fileSizeBytes, archive path,
  Intensity column count, instruments, publication date).
- `scripts/pg.py`: discovery gates, full-table validation, build, and a
  synthetic self-test (column selection, row flags, SILAC/TMT rejection,
  exact-integer rule, int64 packing).
- `scripts/verify.py`: an independent csv-module parser that re-derives the
  policy and compares sample bytes, index fields, the exclusion/duplicate sets,
  floors and manifest totals.

## Outputs

- `samples/pride_maxquant_proteingroups_run_intensity_i64/proteingroup_run_intensity_i64/<PXD>.bin`
- `index/pride_maxquant_proteingroups_run_intensity_i64/samples.jsonl` holds one
  row per sample, with accession, instruments, publication date, runs,
  protein_groups_kept/total, min, max, zero_count, count_ge_2p32, sha256 and
  source_sha256.

## Realized build (2026-12-20)

- Download: 170 tables, 652,658,815 bytes of tables (659,917,331 bytes
  including the API JSON), 1,816 s. HTTPS CONNECT returned 503 several times;
  the http fallback served those files.
- Of the 170 pinned tables: **150 emitted**, 19 excluded as whole projects for
  non-integer text past the probed prefix (17 with MaxQuant 2.x double
  round-trip text such as `1003899999.9999999`, 2 (PXD034009, PXD064519) with
  exponent text such as `2.1988E+11`), and 1 skipped as a byte-identical duplicate
  (PXD046775 = PXD046773).
- Output: 150 samples, 3,164,200 int64 values, 25,313,600 bytes; 1,786
  experiment columns in total. Values per sample range from 10 (PXD074388,
  1 experiment x 10 kept groups) to 203,976, median 12,864.
- Zeros: 33.2% of all values. 66,714 values (2.1%) are >= 2^32; the maximum is
  9,653,300,000,000 (PXD083028).
- Instruments (first listed): Q Exactive HF 53, Q Exactive 32, Fusion Lumos 20,
  Exploris 480 15, HF-X 9, QE Plus 9, Fusion 8, Eclipse 2, Exploris 240 2.
