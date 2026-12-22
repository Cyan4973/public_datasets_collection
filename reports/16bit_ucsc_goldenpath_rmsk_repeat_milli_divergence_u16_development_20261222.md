# UCSC goldenPath RepeatMasker milliDiv uint16 development

## Outcome

Accepted `ucsc_goldenpath_rmsk_repeat_milli_divergence_u16`. The recipe takes the native integer `milliDiv` column of the UCSC Genome Browser `rmsk` table (the RepeatMasker annotation) for 7 vertebrate assemblies and emits one little-endian uint16 sample per main chromosome.

`milliDiv` is the base-mismatch divergence of each annotated repeat copy from its Repbase/Dfam library consensus, in parts per thousand. It acts as a per-element evolutionary age: young copies sit near 0 and old ones at 200–400.

This family is distinct from the accepted `ucsc_goldenpath_2bit_softmask_block_start_u32`:
- That recipe reads u32 interval start coordinates from the `.2bit` record headers.
- This one reads a per-element alignment statistic from a different file, `database/rmsk.txt.gz`.

Neither the local corpus nor the downstream corpus holds a repeat-divergence quantity at any width.

## Source and rights

- **Source:** `https://hgdownload.soe.ucsc.edu/goldenPath/<db>/database/rmsk.txt.gz`, plus the matching `rmsk.sql` schema and `bigZips/README.txt`.
- **Pins:** Content-Length and Last-Modified are pinned and re-checked by HEAD. SHA-256 is pinned from the 2026-12-22 driver download, because UCSC publishes no checksum for `database/` dumps.

| assembly | clade | bytes | Last-Modified | SHA-256 (prefix) |
|---|---|---|---|---|
| hg38 | primate | 155,633,856 | 2022-10-19 | db60e6aa… |
| mm39 | rodent | 142,017,372 | 2020-07-30 | fae94642… |
| canFam6 | carnivore | 126,520,408 | 2021-05-13 | e8473e66… |
| bosTau9 | ruminant | 149,380,558 | 2019-06-07 | 36a67afd… |
| monDom5 | marsupial | 208,577,204 | 2009-07-20 | b5104f55… |
| xenTro10 | amphibian | 64,092,597 | 2021-02-23 | e936c41b… |
| danRer11 | teleost | 118,116,022 | 2017-11-01 | cd5a58a0… |
| total | | 964,338,017 | | |

- **UCSC conditions:** `genome.ucsc.edu/conditions.html` says "The sequence and annotation data displayed in the Genome Browser are freely available for any use with the following conditions: Usage restrictions for genome sequence data are noted within the species sections on the Credits page. ... To check for restrictions associated with a particular annotation data set, review the Genome Browser description page associated with the track."
- **Track page:** the rmsk track description (kent `src/hg/makeDb/trackDb/rmsk.html`) gives only RepeatMasker, Repbase and Dfam credits. It states no use restriction.
- **READMEs:** `download.sh` requires a pinned free-use phrase in each bigZips README.
  - 6 assemblies: "NCBI places no restrictions on the use or distribution of the GenBank data".
  - monDom5: "All files in this directory are freely usable for any purpose".
  - It also fails on "Toronto" or "reserve the right".
- **Precedent:** this is the same rights basis as the accepted UCSC recipes. The 12-assembly credits audit of the softmask recipe covers all 7 assemblies.
- **Safety:** no SPDX identifier, no credentials, no personal data.

## Shape and conversion

- **Natural record:** one main chromosome of one assembly, i.e. the contiguous run of rmsk rows for that chromosome. Every chromosome forms exactly one run in its file.
  - Main chromosome means a name matching `^chr([0-9]+[A-Z]?|[0-9]+[LR]|X|Y|Z|W)$`, the softmask recipe's rule.
  - chrM, chrUn, `_random`, `_alt` and `_fix` contigs are dropped, as is any chromosome under 1,000 rows (none were dropped for that reason).
  - Per-assembly chromosome counts are pinned: 24/21/39/30/9/10/25.
- **Conversion:** the milliDiv column position is read by name from each `rmsk.sql`. Every row must match the schema's 17 columns. Each value is parsed with `int()`, checked to lie in 0..1000, and packed as `<H`, with no scaling, delta or remap. Rows keep file order.
- **Ordering:** genoStart is non-decreasing within each chromosome, with one documented exception. The 2009 monDom5 dump has 5 local backsteps of at most 5 bp (chr1 ×3, chr3, chr5), which are kept in file order. Any backstep over 1,000 bp is fatal in both build and verify.
- **Classes:** all repClasses are kept, identically for every assembly.
- **Excluded columns:** milliDel, milliIns and swScore are left out as sibling or proxy columns of the same rows.

## Accepted output

- Samples: 158 (hg38 24, mm39 21, canFam6 39, bosTau9 30, monDom5 9, xenTro10 10, danRer11 25)
- Primary values: 34,198,369
- Primary bytes: 68,396,738
- Value range: 0..772
- Smallest sample: hg38 chrY, 42,178 values
- Median sample: 162,275.5 values
- Largest sample: monDom5 chr1, 1,647,543 values
- Kept rows per assembly: hg38 5,317,286; mm39 5,312,475; canFam6 4,721,904; bosTau9 5,468,048; monDom5 7,477,087; xenTro10 2,417,249; danRer11 3,484,320
- Aggregate SHA-256 of the sample payloads in index order: `4f8d6b1d571b0111e15497d445db2b5fd2d416c384783dd233289336ae7afebc`
- Strict v2: OK. best_bf 1.92 (zl.entropy), gap_pct -0.49. Nearest family is `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16` (fdist 0.252, d_bf 0.112, c_top3 0.195, not a clone). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave PASS with no warnings.
- **verify.sh:** I ran `bash staging/<id>/verify.sh` myself: exit 0 in 45 s.
  - It re-hashed all 7 downloads against the pins.
  - It re-derived all 158 samples through an independent `gzip -dc` path and matched them byte for byte.
  - It confirmed the index counts and the min/max computed from the stored values.
- **Local-only build:** `build.sh`, `rmsk.py build` and `verify_rmsk.py` contain no network calls.
- **Bytes:** I inspected 8 samples with `struct`, plus aggregates over all 158.
  - The first hg38 chr1 values (13, 114, 251, 294) equal the raw `rmsk.txt.gz` rows ((TAACCC)n, TAR1, L1MC5a, MER5B).
  - Per-assembly means are 180–199 for the mammals and 131–134 for frog and fish. Zero fraction is 2.3–8.8%, under 0.2% of values exceed 400, and lag-1 autocorrelation is 0.08–0.20.
  - The top value fills at most 9.4% of any sample, and all 158 sample hashes are unique.
  - About 29% of values exceed 255, so the 16-bit width is honest.
- **Rights:** I fetched conditions.html and the kent rmsk.html myself and grepped all 7 downloaded READMEs for their pinned phrases.
  - The general "research purposes only" advisory on conditions.html was already accepted for the earlier UCSC recipes.
- **Novelty:**
  - `novelty.py --terms` finds only the softmask recipe, on the word "RepeatMasker". Nothing downstream.
  - `--type/--instrument/--archive` returns 0/0/0, and the vocabulary has no repeat-divergence type.
  - `--url` crashes on an unrelated malformed corpus URL (a known tool bug), so I grepped all manifests for `rmsk` instead: no other recipe.
- **Minor notes, not blocking:**
  - The manifest's representation_notes say "0..~700", while the realized maximum is 772. The README's realized section states it correctly.
  - The kept output is about 7% of the download. This is tolerated: the absolute kept signal is large and no leaner product exists.
