# UCSC dm6 phastCons124way wigFix posterior probabilities (exact milli-units, uint16)

These are per-base PHAST phastCons posterior probabilities that a base lies in
a conserved element. They come from the UCSC multiz124way alignment of 123
insect genomes to *D. melanogaster* dm6 (Aug. 2014). The source is the
published fixedStep wiggle text (`wigFix`). The values are stored as the
exact 0..1000 integers that the 3-decimal text denotes. Each sample is one
`fixedStep` section (a contiguous aligned stretch) of one of the 7 main
chromosome sequences.

## Material

- **Quantity**: the posterior probability, from phastCons' two-state
  (conserved / non-conserved) phylo-HMM, that the base belongs to a conserved
  element. The model is `dm6.phastCons124way.mod`. This is a different
  quantity from phyloP: phyloP gives a per-base signed -log10 p-value, while
  phastCons gives an HMM posterior that is smoothed along the sequence.
- **Source text**: each data line is `0.000` .. `1.000`, with exactly 3
  decimals.
- **Conversion**: `int_part*1000 + frac`, using integer arithmetic only,
  written as uint16 little-endian. This is a lossless re-typing of the
  published numbers.
- **Strictness**:
  - every value must match `^[01]\.[0-9]{3}$`, and any value above 1000
    (`1.001`..`1.999`) is fatal;
  - every header must be `fixedStep chrom=<file's chrom> start=<n> step=1`,
    with an optional `span=1`;
  - sections must be increasing and non-overlapping.

  Any deviation is fatal in download, build and verify.
- **Width honesty**: the range is 0..1000 (1001 levels, about 10 bits). It
  does not fit in u8, and uint16 is the natural integer container. In the
  realized build (3,608 samples, 121,153,296 values), 56.9% of values are
  above 255 and all 1001 levels occur. Value 1000 holds 30.5% and 0 holds
  16.7%. The distribution is strongly bimodal at 0 and 1000, with smooth
  transitions between them.
- **Fill / mode share** (realized, all 7 chromosomes): the pooled mode is
  value 1000 at 30.5%. The median per-sample mode share is 20.9%. Six of
  3,608 samples have a mode share of 80% or more; they are kept and reported,
  as the screener asked:
  - `chr3L:24062551` (7,442 bases): value 1000, 93.6%
  - `chrX:23403914` (1,746 bases): value 998, 87.0%
  - `chrX:22127305` (1,480 bases): value 1000, 86.6%
  - `chrY:1028312` (1,359 bases): value 998, 82.3%
  - `chr2R:6318493` (2,249 bases): value 1000, 80.5%
  - `chrX:23369255` (2,860 bases): value 998, 80.1%

  No sample is constant. The full statistics are in
  `filtered/<id>/build_stats.json`.

## Scope and natural record

- Single regime: dm6, multiz124way, phastCons only.
- Sequences: chr2L, chr2R, chr3L, chr3R, chr4, chrX, chrY. These are all 7
  main dm6 chromosome sequences, with no subsetting. chrM, chrUn_* and
  *_random scaffolds are not fetched.
- **Sample = one `fixedStep` section of at least 1,000 bases**. This is the
  same unit and threshold as the accepted hg38 phastCons100way recipe and the
  sibling dm6 phyloP124way draft. The probes confirmed identical section
  boundaries to the phyloP draft (chr4: 85 sections, 68 kept; chrY: 596
  sections, 370 kept). Shorter sections are dropped and counted per
  chromosome in `build_stats.json`.
- Realized output: 3,608 samples, 121,153,296 values, 242,306,592 bytes.
  Sample sizes run from 1,001 to 1,009,678 values (median 4,763.5). 1,947
  short sections (813,209 bases, 0.67% of all bases) were dropped. Kept
  samples per chromosome: chr2L 439, chr2R 840, chr3L 749, chr3R 642,
  chr4 68, chrX 500, chrY 370.

## Pipeline

1. `download.sh`
   - Fetches `README.txt` and `conditions.html` and checks the free-use
     phrases.
   - Fetches `dm6.124way.phastCons/md5sum.txt` (SHA-256 pinned) and checks it
     against the pinned MD5s.
   - Downloads the 7 `<chrom>.phastCons124way.wigFix.gz` files with resumable
     curl (`-C -`, stall-based abort). Total 124,162,936 bytes.
   - Enforces exact size, MD5 and `gzip -t`, and logs SHA-256.
   - Runs the parser self-test (synthetic good input and 22 malformed cases),
     then a strict full parse of every file
     (`wigfix_phastcons.py validate`).
2. `build.sh` re-checks sizes and MD5s, then strictly parses and writes:
   - `samples/<id>/phastcons124way_posterior_milli_u16/<chrom>_<start0>_<end0>.bin`;
   - `index/<id>/samples.jsonl`, with chrom, 0-based coordinates, the wigFix
     start, min/max, distinct count, mode value and count, counts of 0, 1000
     and >255, and sha256;
   - `filtered/<id>/build_stats.json`, with per-chromosome sections and bases
     (kept and dropped), the histogram, mode and fill shares, and the list of
     samples with a mode share of at least 80%.
3. `verify.sh` (`scripts/verify_phastcons.py`) shares no code with the
   builder:
   - streams each file through raw `zlib`;
   - decodes each distinct token by `round(float*1000)` and requires the
     integer to re-format to the exact source text;
   - re-derives sections and the 1,000-base policy, and compares every sample
     byte for byte;
   - checks every index field, index order, stray files and the manifest
     totals;
   - fails if the pooled mode share is 50% or more, if there are fewer than
     900 distinct values, if any value is above 1000, or if more than 1% of
     samples are constant.

## Notes and caveats

- Novelty: the corpus has hg38 phastCons100way and phyloP100way as UCSC's
  7-bit per-block-scaled `.wib` codes (u8). This recipe uses a different
  alignment (124 insects), a different reference, a different file (wigFix
  text) and the exact 0.001 lattice, which needs more than 8 bits. The
  sibling draft `ucsc_dm6_phylop124way_wigfix_conservation_milli_i16` uses
  the same alignment but a different quantity (a phyloP p-value score, signed,
  ±20000). If only one dm6 recipe is wanted, the card prefers phyloP.
- Low cardinality: only 1001 levels, piecewise-smooth and run-heavy. Strict v2
  may place it near other run-heavy low-cardinality u16 families; the gate
  decides.
- License: UCSC's own free-use statement (quoted in `manifest.toml`), not a
  named CC license.
