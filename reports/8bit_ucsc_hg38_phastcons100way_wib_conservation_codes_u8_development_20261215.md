# UCSC hg38 phastCons100way wiggle-binary conservation codes uint8 development

## Outcome

Accepted `ucsc_hg38_phastcons100way_wib_conservation_codes_u8`.

The recipe collects the per-base 7-bit phastCons100way conserved-element posterior codes, as stored in the UCSC Genome Browser's wiggle-binary track file. Each sample is one contiguous aligned region of hg38 chr15–chr22.

**Novelty.** This is `new_quantity`.
- The accepted `ucsc_hg38_phylop100way_wib_conservation_codes_u8` uses the same alignment and the same storage format. Its statistic is different: PHAST phyloP per-site −log10 p-values, from a different file and table.
- phastCons is a smoothed two-state phylo-HMM posterior in [0, 1].
- On 1,269 region stems the two recipes share, only 0.3–0.4% of codes are equal.

**Breadth.** Strict v2 measured `STRONG`.
- Candidate: best_bf 3.60, top op `zl.sparse_num`, transformer gap +1.07%.
- Nearest family: local `nrcs_snotel_hourly_snow_depth_u8` (fdist 0.411, d_bf 0.014, c_top3 0.086). It is not a clone because fdist is ≥0.15.
- phyloP is at fdist 0.819 locally and 0.837 downstream.

## Source and rights

- **Index table:** `goldenPath/hg38/database/phastCons100way.txt.gz`
  - 79,425,908 bytes, SHA-256 `83783ee8b543538028f85a6cb201ba30ab7ec1901197cbd0ce337188016c6cb5`.
  - 2,896,485 rows over 356 sequences, all span=1.
  - validCount == count on every row.
  - Schema `phastCons100way.sql`: 1,824 bytes, SHA-256 pinned.
- **Payload:** `gbdb/hg38/multiz100way/phastCons100way.wib`
  - 2,944,992,024 bytes, Last-Modified 2015-05-08. There is no upstream checksum. Content-Length is pinned and checked.
  - The table's per-sequence ranges tile the whole file exactly.
  - Only the chr15–chr22 ranges are fetched: 500,715,086 bytes in eight HTTP Range requests, each pinned by offset and length.
- **License:** UCSC's own free-use statements; there is no SPDX identifier. The same basis as the phyloP recipe.
  - `database/README.txt`: "All the files and tables in this directory are freely usable for any purpose."
  - `phastCons100way/README.txt`: "All the files in this directory are freely available for public use." It refers assembly-specific restrictions to the Credits page. Those are species-assembly terms and do not apply to UCSC's derived annotation on GRCh38.
  - `conditions.html`: annotation data is "freely available for any use", with credit to the contributor. Restrictions apply only to externally contributed tracks, and phastCons100way is UCSC-generated.
- **Citation:** Siepel et al. 2005 (PHAST phastCons) and the UCSC Genome Browser.

## Shape and conversion

- **Encoding.** UCSC `wigEncode` (span 1) stores one byte per base: `code = trunc(127·(v − lowerLimit)/dataRange)`, in 0..127.
  - Each table row covers a block of at most 1024 bases with its own `lowerLimit` and `dataRange`.
  - Every block with dataRange > 0 contains code 0 and code 127 (min-max quantizer).
- **Representation.** The codes are copied verbatim. This is a pinned derived operational representation (rule 2), the same class as the phyloP precedent.
- **Sample definition.** One sample is a maximal run of rows with `chromEnd == next chromStart` and contiguous `.wib` offsets, i.e. one fixedStep section. Nothing is concatenated across alignment gaps.
  - 6,357 regions in total; 4,792 emitted.
  - 1,565 fragments under 1,000 bases dropped (206,349 bases, 0.04%).
  - 0 constant pieces.
- **Missing values.** `WIG_NO_DATA` (128) never occurs, and would be split out and never emitted. A disagreement between 128 bytes and validCount is fatal.
- **Auxiliary series** (do not count toward acceptance): per-block `lowerLimit` (f64), `dataRange` (f64), `chromStart` (u32) and `count` (u16), so probabilities stay recoverable.
- **Caveats.**
  - Truncation biases decoded probabilities low. The per-chromosome mean deficit is 0.2614–0.3105 code steps.
  - Exact 3-decimal floats exist in UCSC's bigWig/wigFix files. A float recipe from those would be the same track at another width, so it would not be new.
  - The chr15–chr22 subset is a byte-budget choice within the 1 GB cap.
  - The README's mention of a 0.39 mean deficit refers to an authoring probe, not the realized build.

## Accepted output

- Blocks validated in download: 492,775. Blocks in emitted samples: 491,210.
- Primary samples: 4,792 (chr15 671, chr16 760, chr17 729, chr18 550, chr19 813, chr20 502, chr21 321, chr22 446).
- Primary values and bytes: 500,508,737.
- Sample size: minimum 1,002, p10 4,553, median 53,974.5, p90 270,691, maximum 1,530,480 values.
- Code distribution:
  - All 128 codes occur.
  - Mode is code 0 at 57.45%, then code 1 6.47%, code 2 3.64%, code 127 2.65%.
  - Code-0 share per chromosome: 49.9%–60.3%. Per sample: 0.12%–84.8% (median 52.9%); 6 samples are at ≥80%.
  - No fill warning for the series.
- Auxiliary bytes: lowerLimit 3,929,680; dataRange 3,929,680; chromStart 1,964,840; count 982,420.
- Aggregate SHA-256 of the primary samples, concatenated in index order: `5cf9d3928d790d90543c240d619d002bc3f3d1342dcff5fc4441dc4be04bf1f3`.

## Judge checks

- **Gate.** `gate.py`: PASS, no warnings.
- **Verify.** `verify.sh`, run by the judge: VERIFY OK, exit 0. The csv-based verifier is independent of the builder. It re-derived every region on all eight chromosomes and matched every primary and auxiliary sample byte for byte, plus the index fields and the manifest totals.
- **Local-only build.** `build.sh`, `phastcons_wib.py` and `verify_phastcons.py` make no network calls. No credentials appear in any script.
- **Bytes**, inspected with stdlib Python:
  - 30 random samples: 127–128 distinct codes, H0 2.1–6.5 bits, zlib ratio 0.21–0.65.
  - Values form smooth posterior ramps.
  - Full block pass: min-max quantizer confirmed on all 491,210 blocks. Only 3 blocks have zero range, and they are all zeros.
  - One duplicate payload pair: two 4,671-base chr21 p-arm regions at 5.89 Mb and 8.16 Mb, the known GRCh38 chr21 duplication. This is natural source content.
- **Decode check** against UCSC's live REST API (`getData/track`, phastCons100way, dataTime 2015-05-08). `lowerLimit + dataRange·code/127` matched:
  - chr22:49,860,076–49,862,124 on 2,048 of 2,048 bases;
  - chr16:3,297,461–3,300,509 on 3,048 of 3,048 bases;
  - maximum absolute error 5e-7, the API's print precision.
- **Comparison with phyloP.** On shared stems, only 0.3–0.4% of codes are equal, and the zlib ratios are 0.36–0.41 vs 0.59–0.66. This is not a slice or width variant of the phyloP file.
- **Rights.** I read the three downloaded license documents myself. The free-use phrases are present and cover the database directory that holds the indexing table, and the track directory.
- **Novelty.**
  - `novelty.py --url` for the .wib, table and directory: only path siblings of phyloP (different files) and this staging recipe.
  - `--terms phastCons`: no match locally, in the registry, the ledger or downstream.
  - `--type`: phyloP only. `--instrument` and `--archive`: 0/0.
