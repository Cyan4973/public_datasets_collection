# UCSC hg38 phyloP100way wiggle-binary conservation codes (uint8)

Per-base phyloP100way evolutionary-conservation codes, as stored in the UCSC
Genome Browser's wiggle-binary track file
`/gbdb/hg38/multiz100way/phyloP100way.wib`. Each sample is one contiguous aligned
region of hg38 chr17–chr22.

## Material

- **Quantity**: the phyloP score, i.e. the -log10 p-value of a conserved
  (positive) or accelerated (negative) substitution rate at each base, computed
  by PHAST phyloP on the UCSC multiz100way alignment of 99 vertebrates to hg38.
- **Encoding (UCSC `wigEncode`, span = 1)**: one table row covers at most 1024
  bases. Each base is one byte
  `code = trunc(127 * (value - lowerLimit) / dataRange)`, so codes run 0..127,
  and `128` is `WIG_NO_DATA`.
  Decoding is `score ≈ lowerLimit + dataRange * code / 127`, using that block's
  `lowerLimit` and `dataRange`. The Genome Browser serves the track from these
  codes, and the file has not changed since 2015-05-08.
- **Why this is not a local numericization (rule 2)**: the codes are UCSC's own
  pinned machine-facing representation. The recipe copies them byte for byte.
  It applies no delta, DPCM, rescaling, or remap. Hence
  `representation_class = "derived_operational_numeric"`: the quantization is
  UCSC's, not ours. The per-block scale is kept as auxiliary series, so scores
  stay recoverable.
- **Why it is not opaque container bytes (rule 3)**: the `.wib` has no
  structure apart from these codes. The table indexes every byte (chrom,
  chromStart, offset, count), and the recipe decodes and validates each block
  against its row.

## Scope and natural record

- Single regime: hg38, multiz100way, phyloP only. No phastCons, 30way/470way,
  hg19, or mm39.
- Chromosome subset chr17, chr18, chr19, chr20, chr21, chr22. That is 340.7 MB
  of the 2.94 GB file (the whole file would exceed the 1 GB cap). Alt, random,
  chrUn, chrM, and chrY contigs are not included.
- **Sample = one contiguous aligned region**: a maximal run of table rows where
  `chromEnd == next chromStart` and the `.wib` offsets are contiguous. This
  corresponds to one `fixedStep` section of the upstream wigFix file. Gaps in
  the alignment end a region.
- Regions under 1,000 bases are dropped: 1,068 fragments, 143,791 bases, 0.04%
  of the bytes. Many are 1–100 bases, which would give near-constant toy
  samples. The full region list, including short ones, has median 25,592
  bases, so the floor would also pass without the filter.
- Expected output: 3,361 primary samples, 340,536,088 values. The median is
  51,425 values, the range 1,003–1,350,362.

## Pipeline

1. `download.sh`
   - Fetches the schema (`phyloP100way.sql`, SHA-256 pinned) and the license
     documents (free-use phrases checked).
   - Fetches the wiggle table (`phyloP100way.txt.gz`, 90,318,931 bytes,
     SHA-256 pinned) and checks the `.wib` Content-Length (2,944,991,967).
   - `scripts/phylop_wib.py plan` parses the table. It asserts that the
     per-sequence byte ranges tile the whole `.wib` exactly, that each
     chromosome's blocks are offset-contiguous, and that the six ranges match
     the pinned offsets and lengths.
   - Fetches each range with `curl --range` into a `.part` file, with manual
     tail resume (`-C -` does not combine with `-r`). A non-206 reply is
     rejected, and `--max-filesize` blocks a full-file 200 reply. The length
     must match exactly.
   - `validate` checks every block:
     - byte count equals `count`;
     - every code is ≤ 127, with no 128 (validCount == count on every row);
     - `count*lowerLimit + dataRange*sum(codes)/127` falls below `sumData`
       within the truncation window `[0, count*dataRange/127]`, plus slack for
       rounding;
     - the mean deficit per chromosome is within 0.2–0.8 code steps. It is
       about 0.49 on a chr21 probe, as expected for truncation.
   - Expected download: about 431 MB (90.3 MB table + 340.7 MB ranges + about
     30 KB of docs).
2. `build.sh` uses only local files. It re-validates every block, then writes:
   - `samples/<id>/phylop100way_wib_code_u8/chrN_<start>_<end>.bin` (uint8);
   - auxiliary per-block series under the same stem: `block_lower_limit_f64`,
     `block_data_range_f64`, `block_chrom_start_u32`, `block_count_u16`;
   - `index/<id>/samples.jsonl`, with chrom, coordinates, block count, sha256,
     and min/max computed from the stored values;
   - `filtered/<id>/build_stats.json`, with the code histogram and the mode
     share.
3. `verify.sh` runs `scripts/verify_phylop.py`, which shares no code with the
   builder:
   - re-parses the table with `csv` and re-derives the regions and the
     1,000-base policy;
   - re-slices the `.wib` ranges and compares every sample byte for byte;
   - re-checks block sums with an independent mean-based formula, every index
     field, the auxiliary values, stray files, and the manifest totals;
   - rejects constant samples, fewer than 100 distinct codes, or a mode share
     above 50%.

## Notes and caveats

- The codes are truncated, so decoded scores are biased low by about half a
  code step on average. Exact 3-decimal scores exist in the bigWig and wigFix
  files. This recipe deliberately collects the browser's 7-bit representation.
- The code distribution leans to the top of the per-block range. Over the
  full chr17–chr22 build, the mode is code 126 at 3.15% of all bases. All 128
  codes occur, and code 0 holds about 0.11% (377,280 bases). A single 0.5 MB
  chr21 probe had shown 19% for code 126, and the scout's probes 6–10%; those
  were local. The full histogram is in `build_stats.json`.
- Realized: 3,361 regions, 340,536,088 bytes, median 51,425 values per sample
  (range 1,003–1,350,362). The mean truncation deficit is 0.494–0.496 code
  steps on every chromosome.
- The block scale changes every 1024 bases, because each block is scaled to
  its own min and max. This is uniform across the whole track.
- License: UCSC's own free-use statements (quoted in `manifest.toml`), not a
  named CC license.
