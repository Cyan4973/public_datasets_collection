# UCSC dm6 phyloP124way wigFix conservation scores (exact milli-units, int16)

Per-base PHAST phyloP conservation scores on the UCSC multiz124way alignment
of 123 insect genomes to *D. melanogaster* dm6 (Aug. 2014). They come from
the published fixedStep wiggle text (`wigFix`) and are stored as the exact
milli-unit integers that the 3-decimal values denote. Each sample is one
`fixedStep` section (a contiguous aligned stretch) of the 7 main chromosome
sequences.

## Material

- **Quantity**: the phyloP score, i.e. the signed -log10 p-value of conserved
  (positive) or accelerated (negative) substitution rate at each base. It is
  computed by PHAST phyloP with the `dm6.phyloP124way.mod` tree model. UCSC
  clips scores to [-20, 20]. The bigWig total summary (header of
  `dm6.phyloP124way.bw`) reports min -20.0, max 20.0, and 123,478,525 scored
  bases genome-wide.
- **Source text**: each data line is a decimal with exactly 3 fractional
  digits, e.g. `0.579`, `-6.021`, `20.000`, `-0.000`.
- **Conversion**: `sign * (int_part*1000 + frac)`, using integer arithmetic
  only, written as int16 little-endian. This is a lossless re-typing of the
  published numbers. The only text distinction lost is `-0.000` vs `0.000`
  (both 0). The `-0.000` count is recorded: 349 on chr4 and 581 on chrY in
  the probes.
- **Strictness**:
  - every value must match `^-?(0|[1-9][0-9]*)\.[0-9]{3}$` and lie within
    ±20.000;
  - every header must be `fixedStep chrom=<file's chrom> start=<n> step=1`,
    with an optional `span=1`;
  - sections must be increasing and non-overlapping.

  Any deviation is fatal in download, build, and verify. No
  `s.replace('.', '')` shortcuts.
- **Saturation**: ±20.000 are kept as published. In the probes, +20.000 was
  2.9% of chr4 and 0.7% of chrY values (1.6% combined). -20.000 is about
  1e-6. The realized share is written to `build_stats.json` and is well below
  the 80% fill flag.

## Scope and natural record

- Single regime: dm6, multiz124way, phyloP only. No phastCons, other
  assemblies, or other alignments.
- Sequences: chr2L, chr2R, chr3L, chr3R, chr4, chrX, chrY. These are all 7
  main dm6 chromosome sequences, with no subsetting. chrM (circular
  mitochondrion), chrUn_* and *_random scaffolds are not fetched.
- **Sample = one `fixedStep` section**: UCSC starts a new section at every
  alignment gap. This follows the accepted hg38 phyloP100way precedent. No
  sections abutted in the probes; abutting sections are counted, not merged.
- Sections under 1,000 bases are dropped and counted per chromosome in
  `build_stats.json` (sections and bases). Probes: chr4 dropped 17 of 85
  sections (6,867 of 1,151,725 bases); chrY dropped 226 of 596 sections
  (106,033 of 1,642,643 bases).
- Realized output (build 2026-12-21): 3,706 samples, 121,153,104 values,
  242,306,208 bytes of int16. Sample length 1,001 to 875,265 values
  (median 4,969.5). Of the 121,966,505 wigFix bases on the 7 chromosomes,
  1,948 short sections holding 813,401 bases (0.67%) were dropped.

  | chrom | sections | kept | short dropped (bases) |
  |-------|---------:|-----:|----------------------:|
  | chr2L | 648 | 457 | 191 (78,717) |
  | chr2R | 1,425 | 858 | 567 (234,328) |
  | chr3L | 1,227 | 768 | 459 (182,755) |
  | chr3R | 987 | 666 | 321 (135,345) |
  | chr4 | 85 | 68 | 17 (6,867) |
  | chrX | 686 | 519 | 167 (69,356) |
  | chrY | 596 | 370 | 226 (106,033) |

- Realized value statistics: 25,329 distinct values, min -20000, max
  20000. The mode is the +20.000 clip, at 2.32% of values. -20.000 is
  5.5e-7 and exact 0 is 0.63%. There were 30,501 `-0.000` tokens, all
  mapped to 0.

## Pipeline

1. `download.sh`
   - Fetches `README.txt` and `conditions.html` and checks the free-use
     phrases.
   - Fetches `dm6.124way.phyloP/md5sum.txt` (SHA-256 pinned) and checks that
     its entries match the pinned MD5s.
   - Downloads the 7 `<chrom>.phyloP124way.wigFix.gz` files with resumable
     curl (`-C -`, stall-based abort). Total 266,425,994 bytes.
   - Enforces exact size, MD5, and `gzip -t`, and logs SHA-256.
   - Runs the parser self-test (synthetic good and malformed inputs), then a
     strict full parse of every file (`wigfix_phylop.py validate`).
2. `build.sh` re-checks sizes and MD5s, then strictly parses and writes:
   - `samples/<id>/phylop124way_milli_i16/<chrom>_<start0>_<end0>.bin`;
   - `index/<id>/samples.jsonl`, with chrom, 0-based coordinates, the wigFix
     start, min/max, distinct count, clip counts, and sha256;
   - `filtered/<id>/build_stats.json`, with per-chromosome section and base
     counts (kept and dropped), `-0.000` counts, the full value histogram,
     the mode share, and the clip shares.
3. `verify.sh` (`scripts/verify_phylop.py`) shares no code with the builder:
   - streams each file through raw `zlib`;
   - decodes each distinct token by `round(float*1000)` and requires the
     integer to re-format to the exact source text;
   - re-derives sections and the 1,000-base policy, and compares every sample
     byte for byte;
   - checks every index field, index order, stray files, and the manifest
     totals;
   - rejects constant samples, fewer than 10,000 distinct values, or a mode
     share of 50% or more.

## Notes and caveats

- Novelty: the corpus has hg38 phyloP100way and phastCons100way as 7-bit
  per-block wiggle codes (u8), and Ensembl GERP as f32. This recipe is a
  different alignment (124 insects), a different reference, a different file
  (wigFix text), and the exact 0.001 lattice, which needs 16 bits. There is
  no 16-bit conservation family locally or downstream.
- The scores are close to iid at the base level, apart from repeated plateau
  values and the +20 saturation runs in highly conserved stretches.
- License: UCSC's own free-use statement (quoted in `manifest.toml`), not a
  named CC license. `credits.html` lists only acknowledgments for
  *D. melanogaster*.
