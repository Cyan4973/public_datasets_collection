# ENCODE eCLIP input-normalized peak log2 fold enrichment float64 development

## Outcome

Accepted `encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64` after one repair cycle. The recipe emits one primary float64 series: the per-peak log2 fold enrichment of eCLIP reads over a size-matched input library. It covers every ENCODE3 per-biological-replicate input-normalized CLIPper peak file for the K562 and HepG2 cell lines.

**What the repair changed.** The first build mixed two regimes, 446 ENCODE3 files and 54 ENCODE4 files:

| Regime | Implementation | Print format | Row order | xz ratio |
| --- | --- | --- | --- | --- |
| ENCODE3 (kept) | Perl | at most 15 significant digits | -log10 p descending within each (chrom, strand) block | 10-47x |
| ENCODE4 (dropped) | Python | 17-digit reprs | coordinate-sorted | about 7x, stored or shuffled |

The repair dropped the ENCODE4 files and made `verify.sh` enforce the ENCODE3 regime.

**Relation to existing families.**
- This is the first CLIP-seq (RNA-binding-protein crosslinking) family in the corpus.
- The accepted `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64` covers a different assay and quantity:
  - It holds histone ChIP-seq MACS2 summit fold enrichment, a linear ratio on a `%.5f` (1e-5) lattice.
  - This recipe holds log2 IP/input read-count ratios on a `c + log2(a/b)` lattice, printed with 15 significant digits.
- Strict v2 places the two families far apart: H3K4me3 is not among the 10 nearest neighbours, so its fdist is above 0.767.
- Novelty is labelled `new_content_same_modality`, not `new_modality`, because ENCODE narrowPeak fold enrichment already exists at 64 bits.

## Source and rights

- **Source:** ENCODE portal. Released GRCh38 eCLIP `bed narrowPeak` files with output type `peaks`, from the lab "Gene Yeo, UCSD".
- **Download:** the public `encode-public` S3 bucket (AWS Open Data). Each file is pinned by ENCODE accession, `file_size` and `md5sum` in `sources.tsv`, frozen 2026-12-24.
- **Downloaded:** 446 `.bed.gz` files, 695,922,189 bytes in total (32,782 to 6,866,326 bytes per file).
- **License:** ENCODE Data Use Policy for External Users. The policy reads: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size".
  - `download.sh` re-fetches the policy JSON and fails if this sentence is absent.
  - This is the same basis as the accepted `encode_*` recipes.
- **Safety:** immortalized K562 and HepG2 cell lines only. The files hold intervals and enrichment statistics, with no reads, sequences or genotypes.

## Shape and conversion

**Natural record.** One per-replicate input-normalized peak file of one RBP × cell-line experiment, emitted as one sample.

**Selection** (`scripts/select_files.py`, frozen in `sources.tsv`):
- analysis step `eclip-normalization-step-v-1-0` only;
- `biological_replicates` exactly `[1]` or `[2]`;
- biosample K562 or HepG2;
- exactly two replicate files per experiment;
- no value-based selection.

**Exclusions:**
- the 252 `[1,2]` merged/IDR files, which are thresholded subsets of the same peaks;
- the 54 ENCODE4 files;
- 2 adrenal-gland tissue experiments.

**Conversion.** Each row has 10 tab-separated columns. Column 7 (`signalValue`, log2 fold enrichment) is parsed with `float()` and packed as `<d`, keeping the published stored row order. Each file is 48-59 contiguous (chrom, strand) blocks; within each block rows are sorted by -log10 p descending. As a result, log2FC is non-increasing at a median of 94.2% of adjacent pairs (range 67.9-98.9%).

**Not emitted.** The -log10 p column (capped at 400, about 11% exactly 0.0, and the sort key of the stored order), coordinates, strand and names. These are only validated.

**Missing values.** None are tolerated. Any of the following is fatal in download, build and verify:
- a non-finite or non-numeric column 7 or 8;
- a negative -log10 p;
- a column count other than 10;
- columns 9 and 10 not equal to -1;
- a bad strand;
- `end <= start`.

**Known sub-population difference.**
- The 336 files uploaded in 2016 include negative log2FC rows (0.4-68% per file, median 10.2%).
- The 110 files uploaded in 2018 contain only positive values (per-file minima 2.3e-5 to 0.014).
- No experiment mixes batches.
- The lattice, print format and stored order are identical across both batches.
- The difference is disclosed in the manifest and README.

## Accepted output

| Metric | Value |
| --- | --- |
| Experiments | 223 (150 distinct RBPs) |
| Primary samples | 446 (K562 240, HepG2 206; replicates 1 and 2) |
| Primary values | 58,470,810 |
| Primary bytes | 467,766,480 (little-endian IEEE-754 float64) |
| Values per sample | min 1,750; median 103,936; max 659,586 |
| Value range | -12.5434876292914 to +13.9914174577939 |
| Negative fraction | 0.1448 overall |
| Median per-file extremes | -6.67 / +8.48 |
| Distinct values per file | 458 to 9,799 |
| Top-value share per file | median 0.153; max 0.491 |
| Aggregate decoded SHA-256 (index order) | `8d13f435f99bac9f00a294a723d11816d86e3c237316e090c0899b3d6b83d7a1` |

Strict v2 verdict: STRONG.
- Nearest family: `bkg_igs_galileo_broadcast_ephemeris_f64:galileo_inav_bgd_e5b_e1_s_f64` at fdist 0.433 (d_bf 0.56, c_top3 0.56).
- Own best_bf 21.71 with `zl.tokenize_numeric_sorted`.
- Transformer gap -7.63%.
- The redundant-series, sibling-clone, fill-warning and interleave-warning lists are all empty.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings. The gate median (103,914) is the even-count mean of the two middle values; verify reports the upper median (103,936).
- **Verify:** I ran `bash verify.sh` myself and it exited 0 in 85 s. The script:
  - does not import the build parser;
  - re-hashes md5 and inflates with zlib (multi-member aware);
  - compares the re-derived bytes exactly with the stored samples;
  - recomputes every index field;
  - enforces the analysis step, at most 15 significant digits, and -log10 p non-increasing within every block, in all 446 files.
- **No network in build:** network access is confined to `download.sh` and `discover.sh`. A grep found no credentials.
- **Bytes:** I checked 6 samples across both batches, both cell lines and both replicates.
  - Every value equals `float(token)` of the raw column 7 (0 mismatches).
  - Top values recur at +1 and log2(4/3) offsets, as read-count ratios should.
  - Exponents span 1013-1025.
  - Tokens carry 15 significant digits, so float64 is the honest width.
- **Duplicates:** no two samples share a 200-value prefix. Replicate pairs share no exact values (Jaccard 0.0 in 12 of 12 experiments checked), because each replicate has its own library constant.
- **Rights:** I fetched the live ENCODE citing page JSON with curl (WebFetch got a 403) and confirmed the "without restrictions ... regardless of type or size" sentence. The local copy from `download.sh` contains it too.
- **Novelty:** `novelty.py --terms eCLIP CLIPper crosslink` found only "eclipse" and "ecliptic" substring hits plus 4DN Hi-C. `--type/--instrument/--archive` found zero recipes with the same measurement type or instrument line; the only same-archive recipe is H3K4me3 MACS2. That family is present in the strict_v2 64-bit library and is not among the 10 nearest neighbours.
- **Minor documentation point (not blocking):** the README says negative rows are "about 8-30% per file, where present". The realized p10-p90 among the 336 files with negatives is 3.3-24.8% (full range 0.4-68%). The manifest's median per-file extremes (-6.7 / +8.5) are accurate.
