# STRING v12.5 core-Archaea protein association combined_score (uint16)

This recipe takes STRING's combined functional-association confidence score
(`combined_score`, an integer per-mille probability from 150 to 999) for every
protein-pair row in the complete network file of each of the **77 'core'
archaeal organisms** in STRING v12.5. Each organism network file becomes one
little-endian `uint16` sample.

## Attribution (CC BY 4.0)

The data come from **STRING v12.5** (https://string-db.org/), protein.links.v12.5
files dated 2026-08-01. Licence: Creative Commons Attribution 4.0
(https://string-db.org/cgi/access). The access page says: "All data and download
files in STRING are freely available under the Creative Commons Attribution 4.0
(CC BY 4.0) licence. When using the data, please credit STRING and indicate any
changes or additions you made to the data". The grant explicitly covers "tables,
data files, individual scores and data points".

Cite: Szklarczyk D, Nastou K, Koutrouli M, et al. *The STRING database in 2025:
protein networks with directionality of regulation.* Nucleic Acids Res.
2025;53(D1):D730-D737.

Changes made: this recipe keeps only the `combined_score` column, converted from
decimal text to binary uint16 in the original row order. The protein identifier
columns are dropped.

## Scope

- Organisms: every `species.v12.5.txt` row (sha256-pinned) with
  `STRING_type == core` and `domain == Archaea`. That gives 77 taxids, listed in
  `organisms_pinned.tsv` with exact byte sizes taken from the server directory
  listing (`discover.sh` documents how). Periphery organisms are excluded
  because their networks are built with reduced evidence. Bacteria and
  Eukaryotes are excluded too: they are other populations with much denser
  networks.
- Download: 77 files, 117,380,541 bytes (152 KB to 4.9 MB each).
- Output (realized 2026-12-22): 77 samples, 24,540,808 uint16 values,
  49,081,616 bytes. Smallest sample 31,498 values (taxid 1801632), median
  264,534, largest 997,706. Every file was confirmed symmetric (each link in
  both directions with the same score).

## Format and conversion

Each `{taxid}.protein.links.v12.5.txt.gz` file is a space-separated table with
the header `protein1 protein2 combined_score`. Rows are sorted by protein1 and
then by protein2. Every undirected link appears in both directions: on the
probed file, the counts of rows with p1 < p2 and p1 > p2 are equal, and every
score is symmetric. **No deduplication is done.** Every row is kept verbatim in
native order, so the sample is the file's natural record with no local
reordering. Each score therefore appears twice per sample, exactly as it does
upstream. `build_stats.json` and the index record the per-file counts of rows
with protein1 < protein2 and protein1 > protein2.

Validation runs in download, build and verify:

- the header must match exactly;
- each row must have exactly 3 fields;
- both protein ids must carry the file's `{taxid}.` prefix;
- each score must be an integer with 150 <= v <= 999.

Any violation is fatal. There are no missing values.

## Scripts

- `download.sh`: fetches the species table and checks its sha256 and the
  77-taxid selection. It asserts the CC BY 4.0 text on the licence page. It
  fetches the 77 files with resumable, stall-bounded curl, checks each exact
  pinned size and runs `gzip -t`. Then it validates every row and writes
  `downloads/<id>/inventory.tsv` (sha256 and row count per file).
- `build.sh`: local only. It re-checks the sha256 and row counts against the
  inventory and writes `samples/<id>/<id>/{taxid}.bin`, `index/<id>/samples.jsonl`
  (with min, max, distinct count, mode fraction and high-score fractions per
  sample) and `filtered/<id>/build_stats.json`.
- `verify.sh`: re-parses every file independently with a regex over the whole
  decompressed text and compares the result byte-exactly against each sample.
  It also checks the index fields, the stats totals and the manifest
  `sample_count`/`total_size_bytes`. It rejects any sample with fewer than 100
  distinct values or with one value at 80% or more of the sample.

## Notes

- No auxiliary series. Protein ids and pair indices are not emitted.
- Only one STRING score column is collected. The per-channel scores in
  `protein.links.detailed` are deliberately not added, because they would make
  sibling series.
- Distribution (probed on taxid 1801632): 849 distinct values, mode 773 at
  1.4%, 25% of rows >= 700. The 150-160 floor region is dense, and there are
  recurring prior-like values (for example 773).
