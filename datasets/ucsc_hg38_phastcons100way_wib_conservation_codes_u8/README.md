# UCSC hg38 phastCons100way wiggle-binary conservation codes (uint8)

Per-base phastCons100way conserved-element posterior-probability codes. They are
stored in the UCSC Genome Browser's wiggle-binary track file
`/gbdb/hg38/multiz100way/phastCons100way.wib`. Each sample is one contiguous
aligned region of hg38 chr15–chr22.

## Material

- **Quantity**: the phastCons score. This is the posterior probability that a
  base lies in a conserved element. PHAST phastCons computes it with a
  two-state (conserved / non-conserved) phylo-HMM over the UCSC multiz100way
  alignment of 99 vertebrates to hg38. Scores lie in [0, 1]. They form long
  smooth runs: near 0 in neutral DNA, saturating near 1 inside conserved
  elements.
- **Encoding (UCSC `wigEncode`, span = 1)**:
  - One table row covers at most 1024 bases.
  - Each base is one byte, `code = trunc(127 * (value - lowerLimit) / dataRange)`.
    Codes run 0..127, and `128` is `WIG_NO_DATA`.
  - Decoding is `p ≈ lowerLimit + dataRange * code / 127`, using that block's
    `lowerLimit` and `dataRange`. lowerLimit is 0 in 93.9% of all table rows.
  - The Genome Browser serves the track from these codes. The file has not
    changed since 2015-05-08.
- **Representation**: the codes are UCSC's own pinned machine-facing
  representation, copied byte for byte. The recipe applies no rescaling by
  lowerLimit/dataRange, and no delta or remap. Hence
  `representation_class = "derived_operational_numeric"`, the same reasoning as
  the accepted phyloP100way recipe. The per-block scale is kept as auxiliary
  series, so probabilities stay recoverable.
- **Not opaque container bytes**: the `.wib` holds nothing but these codes. The
  table indexes every byte (chrom, chromStart, offset, count). Each block is
  decoded and validated against its row.

## Relation to the accepted phyloP100way recipe

`ucsc_hg38_phylop100way_wib_conservation_codes_u8` uses the sibling file
`phyloP100way.wib` (2,944,991,967 bytes, indexed by `phyloP100way.txt.gz`).
This recipe uses a different file, `phastCons100way.wib` (2,944,992,024 bytes),
indexed by a different table, `phastCons100way.txt.gz`. The two scores come
from different PHAST programs:

- phyloP gives per-site likelihood-ratio −log10 p-values for
  conservation/acceleration. They are signed and noisy, with no smoothing
  between sites.
- phastCons gives HMM posteriors. They are smoothed along the sequence, in
  [0, 1], and mostly at or near 0.

The two recipes share the alignment, so the aligned-region lattice is nearly
the same. For example, chr17 starts at the same `.wib` offset in both files.
The values differ, and so do the byte statistics:

- phyloP's full chr17–chr22 histogram peaks at code 126 (3.15%), and code 0
  holds 0.11%.
- phastCons code 0 held 30% of a 2 MB chr21 probe and 53% of a 12-region
  chr21/chr22 probe, with a geometric decay over codes 1..10 and a spike at 127.

### Authoring pre-gate (12 probe regions, about 750 KB)

At authoring, Strict v2 metrics (`tools/autocollect/strict_v2.py` functions)
were computed on 12 probe regions spread over chr21 and chr22, then compared
with the 8-bit library:

| Family | fdist | best_bf |
|---|---|---|
| this candidate | | 3.75 |
| local phyloP100way recipe | 0.92 | 1.43 |
| downstream `phylop100way_wib_code_u8` | 1.02 | 1.38 |
| nearest overall (local SNOTEL hourly snow depth) | 0.36 | |

- The phyloP gaps are far above the 0.15 clone threshold.
- SNOTEL is also not a clone (fdist ≥ 0.15).

### Build-phase Strict v2 gate (full build, `zlsim.py gate`)

- Verdict: **STRONG**, with no redundant series, sibling clones, fill
  warnings, or interleave warnings.
- Candidate: best_bf 3.60 (top op `zl.sparse_num`), gap +1.07%, mode share
  0.566 on the gate's sample windows.
- Nearest neighbors in the 497-family 8-bit library:
  - SNOTEL hourly snow depth u8: fdist 0.411, d_bf 0.014, c_top3 0.086.
    Not a clone, because fdist is far above 0.15. The compressed-size
    behavior is similar (best_bf 3.65), but the features are not.
  - GoldenCheetah cadence u8: fdist 0.431.
  - USCRN 5-minute relative humidity u8: fdist 0.493.
- Explicit check against phyloP (pairwise, same standardized space):

| Family | fdist | rank of 497 | d_bf | c_top3 | best_bf |
|---|---|---|---|---|---|
| local `ucsc_hg38_phylop100way_wib_conservation_codes_u8` | 0.819 | 161 | 0.920 | 0.921 | 1.43 |
| downstream `tr_ood:phylop100way_wib_code_u8` | 0.837 | 172 | 0.957 | 0.958 | 1.38 |

  phyloP is not WEAK and not close. The compressibility is 2.5× different,
  and phyloP is not among the 160 nearest families.

## Scope and natural record

- Single regime: hg38, multiz100way, phastCons only. No phyloP, 7way, 20way,
  30way, 470way, hg19, or mm39.
- Chromosome subset chr15, chr16, chr17, chr18, chr19, chr20, chr21, chr22.
  That is 500.7 MB of the 2.94 GB file (the whole file would exceed the 1 GB
  cap). Alt, random, chrUn, chrM, chrX, and chrY contigs are not included.
- **Sample = one contiguous aligned region**: a maximal run of table rows where
  `chromEnd == next chromStart` and the `.wib` offsets are contiguous. This
  corresponds to one `fixedStep` section of the upstream wigFix file. Gaps in
  the alignment end a region, and nothing is concatenated across gaps. This is
  the same rule as the phyloP recipe.
- **Missing values**: code 128 (`WIG_NO_DATA`) is never emitted. Regions are
  split at every run of 128 bytes, and each piece is checked against the rules
  below.
  - In the pinned table, validCount == count on all 2,896,485 rows, so no 128
    byte is expected.
  - The count seen is reported (`no_data_bytes_seen` in `build_stats.json`).
  - Any mismatch between 128 bytes and validCount is fatal in download, build,
    and verify.
  - Both `scripts/phastcons_wib.py` and `scripts/verify_phastcons.py`
    implement the split. It was exercised on a synthetic table during
    authoring.
- Pieces under 1,000 bases are dropped: 1,565 fragments, 206,349 bases, 0.04%
  of the bytes. Constant pieces would also be dropped (none expected; the count
  is reported).
- Realized output (build 2026-12-15): 4,792 primary samples, 500,508,737
  values. The median is 53,974.5 values, the range 1,002–1,530,480.
  - The auxiliary per-block series cover 491,210 blocks.
  - Samples per chromosome: chr15 671, chr16 760, chr17 729, chr18 550,
    chr19 813, chr20 502, chr21 321, chr22 446.
  - No 128 bytes were seen, so the split never fired. No constant pieces.
- Realized byte statistics (`build_stats.json`):
  - All 128 codes (0..127) occur.
  - Code 0 is the mode at 57.45% overall. Per chromosome it runs from 49.9%
    (chr19) to 60.3% (chr20).
  - Per-sample code-0 fraction: min 0.12%, median 52.9%, max 84.8%. Six of
    4,792 samples reach 80% or more. The series as a whole is below the 80%
    fill flag (`fill_warning_ge_0_80 = false`).
  - Code 127 (saturated) is 2.65% overall.

## Pipeline

1. `download.sh`
   - Fetches the schema (`phastCons100way.sql`, 1,824 bytes, SHA-256 pinned)
     and the license documents (free-use phrases checked).
   - Fetches the wiggle table (`phastCons100way.txt.gz`, 79,425,908 bytes,
     SHA-256 pinned, gzip-tested) and checks the `.wib` Content-Length
     (2,944,992,024).
   - `scripts/phastcons_wib.py plan` parses the table and asserts that:
     - the per-sequence byte ranges tile the whole `.wib` exactly;
     - each chromosome's blocks are offset-contiguous;
     - every lowerLimit/dataRange lies in [0, 1];
     - the eight ranges match the pinned offsets and lengths.
   - Fetches each range with `curl --range` into a `.part` file, with manual
     tail resume. A non-206 reply is rejected, and `--max-filesize` blocks a
     full-file 200 reply. The length must match exactly, and the total must be
     500,715,086.
   - `validate` checks every block:
     - byte count equals `count`;
     - the number of 128 bytes equals count − validCount;
     - `valid*lowerLimit + dataRange*sum(codes)/127` falls below `sumData`
       within the truncation window, plus slack for rounding;
     - the mean deficit per chromosome is within 0.1–0.9 code steps. It was
       0.39 on a 2 MB chr21 probe, lower than phyloP's 0.49 because many bases
       sit exactly at the block minimum 0.
   - Expected download: about 580.2 MB (79.4 MB table + 500.7 MB ranges + about
     36 KB of docs).
2. `build.sh` uses only local files. It re-validates every block, then writes:
   - `samples/<id>/phastcons100way_wib_code_u8/chrN_<start>_<end>.bin` (uint8);
   - auxiliary per-block series under the same stem: `block_lower_limit_f64`,
     `block_data_range_f64`, `block_chrom_start_u32`, `block_count_u16`;
   - `index/<id>/samples.jsonl`, with chrom, coordinates, block count, sha256,
     min/max, and the per-sample `code0_fraction` and `code127_fraction`;
   - `filtered/<id>/build_stats.json`, with the code histogram, the overall and
     per-chromosome code-0 fraction, the mode share, the fill flag (≥ 80%), and
     the drop counts.
3. `verify.sh` runs `scripts/verify_phastcons.py`, which shares no code with
   the builder:
   - re-parses the table with `csv` and re-derives the regions, the 128-split,
     and the 1,000-base and constant policy;
   - re-slices the `.wib` ranges and compares every sample byte for byte;
   - re-checks block means with an independent formula, every index field
     (including the code-0 fraction), the auxiliary values, ordering, stray
     files, and the manifest totals;
   - rejects constant samples, any emitted code above 127, fewer than 100
     distinct codes, or a mode share of 95% or more. It prints a fill warning
     at 80% or more.

## Notes and caveats

- The codes are truncated, so decoded probabilities are biased low by under
  half a code step on average. Exact 3-decimal scores exist in the bigWig and
  wigFix files. This recipe deliberately collects the browser's 7-bit
  representation.
- The distribution is mode-0 heavy: code 0 is 57.45% overall, per sample
  0.12–84.8% (median 52.9%). Six samples reach 80% or more. The series is
  below the 80% fill flag.
- Each block is scaled to its own min and max, so the block scale changes
  every 1024 bases. This is uniform across the track.
- License: UCSC's own free-use statements, not a named CC license. Sources:
  - `goldenPath/hg38/database/README.txt`: "All the files and tables in this
    directory are freely usable for any purpose." This directory holds the
    table that indexes the `.wib`.
  - `goldenPath/hg38/phastCons100way/README.txt`: "All the files in this
    directory are freely available for public use."
  - `https://genome.ucsc.edu/conditions.html`: "The sequence and annotation
    data displayed in the Genome Browser are freely available for any use".
