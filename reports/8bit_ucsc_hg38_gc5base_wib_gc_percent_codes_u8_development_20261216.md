# UCSC hg38 gc5Base wiggle-binary GC-percent codes uint8 development

## Outcome

`ucsc_hg38_gc5base_wib_gc_percent_codes_u8` is accepted. It holds UCSC's native 7-bit wiggle-binary codes for the GC percentage of every consecutive 5-base window of the GRCh38 (hg38) reference. There is one sample per main chromosome (chr1–chr22, chrX, chrY).

This is the third UCSC hg38 family, after `ucsc_hg38_phylop100way_wib_conservation_codes_u8` and `ucsc_hg38_phastcons100way_wib_conservation_codes_u8`, but it is a different material in three ways:
- **Source file:** `bigZips/hg38.gc5Base.*` instead of `/gbdb/hg38/multiz100way/*.wib`.
- **Quantity:** GC composition of the reference sequence instead of PHAST conservation scores on a 100-vertebrate alignment.
- **Generation process and span:** `hgGcPercent` plus `wigEncode` with span 5, instead of span 1.

## Source and rights

- **Source:** the UCSC Genome Browser download server, `https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/`.
- **Wiggle table:** `hg38.gc5Base.wig.gz`.
  - 11,686,372 bytes, SHA-256 `63c945a68de779d7b6d621b63fb39c1f4030d2d008f2e4ec4f4739f8c9315412`.
  - 605,224 rows covering 595 sequences, span 5, at most 1,024 windows per row.
- **Wiggle binary:** `hg38.gc5Base.wib`.
  - 619,235,481 bytes, with the Content-Length pinned. Last-Modified is 2019-01-17.
  - 24 byte ranges are fetched, 587,556,191 bytes in total. The 571 alt, random, chrUn, fix-patch and chrM sequences (31,679,290 bytes) are never fetched.
- **Rights:** UCSC's own free-use statements; there is no SPDX identifier. `download.sh` re-checks each of the phrases below. This is the same basis as the accepted phyloP and phastCons recipes.
  - `genome.ucsc.edu/conditions.html`: "The sequence and annotation data displayed in the Genome Browser are freely available for any use", with credit. Track-specific restrictions apply only to externally contributed tracks, and GC Percent is UCSC-computed.
  - `goldenPath/hg38/database/README.txt`: "All the files and tables in this directory are freely usable for any purpose."
  - `goldenPath/hg38/bigZips/README.txt`, on the GRCh38 sequence: "NCBI places no restrictions on the use or distribution of the GenBank data."

## Shape and conversion

- **Natural record:** one main chromosome's gc5Base wiggle track. Each chromosome's table rows are offset-contiguous in the `.wib`, so a sample is exactly one contiguous upstream byte range in genomic order.
  - One byte is one 5-bp window.
  - The 244 assembly gaps between rows have no bytes and are neither emitted nor filled.
- **Encoding:** UCSC `wigEncode`, `code = trunc(127·(pct − lowerLimit)/dataRange)`, with a per-block min-max scale.
  - 96.99% of codes sit in (0,100) blocks, where full windows give codes 0/25/50/76/101/127 for 0/20/40/60/80/100%.
  - 3.00% sit in (0,80) blocks (0/31/63/95/127).
  - 0.015% use other scales.
  - Partial windows next to N-runs give rare intermediate codes.
- **Missing values:** code 128 (`WIG_NO_DATA`) is kept in place. There are 27,739 such bytes (0.0047%) in 423 blocks. In every block the number of 128 bytes must equal count − validCount, and this is checked in download, build and verify.
- **No local transformation:** the codes are copied verbatim, with no remap, rescale or delta.
- **Validation:** every block is checked against its table row:
  - byte count and code range;
  - no-data count;
  - sumData inside the truncation window;
  - a tight check that each code, snapped to its admissible GC fraction 100·j/k (k ≤ 5), sums to sumData.
- **Auxiliary series** (do not count toward acceptance), one value per block: `block_lower_limit_f64`, `block_data_range_f64`, `block_chrom_start_u32`, `block_count_u16`. Together they make percentages and coordinates recoverable.

## Accepted output

- **Primary samples:** 24 (chr1–22, X, Y).
- **Primary values and bytes:** 587,556,191 uint8.
- **Sample sizes:** smallest 5,288,425 (chrY), median 25,494,473.5, largest 48,110,434 (chr2).
- **No-data bytes:** 27,739.
- **Code histogram:**

  | Code | Share |
  |---|---|
  | 50 | 31.48% |
  | 76 | 24.22% |
  | 25 | 22.85% |
  | 101 | 8.94% |
  | 0 | 8.85% |
  | 63 | 1.12% |
  | 127 | 1.07% |
  | 31 | 0.88% |
  | 95 | 0.57% |
  | 128 | 0.0047% |
  | 11 rare partial-window codes | < 0.001% |

- **Mode share:** 0.315 overall, 0.29–0.32 per chromosome. There are 12–18 distinct codes per chromosome.
- **Auxiliary bytes:**
  - lowerLimit: 4,591,312
  - dataRange: 4,591,312
  - chromStart: 2,295,656
  - count: 1,147,828
- **Strict v2:** STRONG.
  - best_bf 3.50 (top operation `zl.tokenize_numeric`), gap_pct −12.64.
  - The nearest family is `hydrosheds_v1_flow_direction_30s_u8` at fdist 0.133, d_bf 16.6% and c_top3 16.8%, so it is not a clone.
  - No redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, with no warnings.
- **Verify:** `verify.sh` returned verify_ok (about 18 s). The csv-based verifier shares no code with the builder. It matched all 24 primary samples byte for byte against the `.wib` ranges, re-checked every block, and checked every auxiliary value, every index field and the manifest totals.
- **Semantic check against the real sequence:** I fetched 5,120-bp hg38 sequences from `api.genome.ucsc.edu/getData/sequence` for four blocks:
  - chr13 at 41,765,545, scale (0,100);
  - chr19 at 15,420,000, scale (0,100);
  - chrX at 103,233,100, scale (0,100);
  - chr4 at 51,500,100, scale (0,80).

  I computed GC% per 5-bp window and encoded it with each block's scale. All 4,096 codes matched exactly. The (0,80) block's highest window is 80% GC, which confirms that the alternate scale is wigEncode's per-block min-max quantizer, not a defect.
- **Byte statistics:** isochore contrast is visible (chr19 GC-rich, chr13 AT-rich), as is the telomeric TTAGGG pattern at the chr1 start. The lag-1 equality rate is about 0.28. Cross-chromosome duplication is 120 of 143,435 4-KB chunks (0.08%), 119 of them the documented chrX/chrY PAR.
- **Novelty:** no recipe uses `bigZips/hg38.gc5Base.*`. The `--type`, `--instrument` and `--archive` lookups found 0 matches each. "GC content" and "GC percent" match only per-genome catalog scalars at 32/64 bits, and downstream u8 has only `genomes_u8` (base letters).
  - `novelty.py --url` crashes on an unrelated staging recipe (`exomol_trans_einstein_a_f32` has an unexpanded `${links[0]}` URL), so I ran `url_matches()` with that recipe filtered out.
- **Rights:** I read all three downloaded license texts myself.
- **Scripts:** no credentials. Network access happens only in `download.sh`.
- **Size:** 587.6 MB is the full main-assembly population and stays under the 1 GB cap. 156 of 851 accepted recipes exceed 500 MB.
