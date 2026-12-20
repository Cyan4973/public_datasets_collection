# UCSC goldenPath .2bit soft-mask block start uint32 development

## Outcome

Accepted `ucsc_goldenpath_2bit_softmask_block_start_u32`. It is the native `maskBlockStarts` arrays of 12 UCSC goldenPath reference assemblies, one sample per main chromosome. Each value is the 0-based bp start of a soft-masked (lower-case) interval, i.e. a RepeatMasker interspersed/low-complexity repeat or a Tandem Repeats Finder repeat with period ≤ 12.

This is new content in the existing genomic-positions modality. The modality already holds `gdc_somatic_mutations`, `kegg_hsa_genes` and the 4DN Hi-C pos1 recipe. What is new is the source and process: repeat-landscape interval starts of reference assemblies. No local recipe reads a `.2bit` file or soft-mask annotation. The existing UCSC recipes are 8-bit wiggle tracks and quality scores.

The recipe was accepted after one repair cycle. The first judge review found calJac4 kept despite the WashU reserved-publication notice in its README. The repair:
- dropped calJac4;
- added a fatal reservation/Toronto wording guard (`check_license.py`);
- pinned a per-assembly `starts_sha256` content digest, since UCSC publishes no checksums.

## Source and rights

- **Source:** `https://hgdownload.soe.ucsc.edu/goldenPath/<db>/bigZips/<db>.2bit` for hg38, panTro6, gorGor6, ponAbe3, mm39, canFam6, bosTau9, equCab3, oviAri4, monDom5, xenTro10 and danRer11.
- **Identity pins:** each file's Content-Length and Last-Modified are pinned and checked by HEAD (2008–2021 vintages).
- **Access:** HTTP Range requests only, 882 of them in total:
  - header and index;
  - per chromosome, an 8-byte prefix, the record head and the mask arrays.
- **Range bytes:** 358,341,696. The packed DNA payload is never fetched.
- **UCSC conditions:** `genome.ucsc.edu/conditions.html` says "The sequence and annotation data displayed in the Genome Browser are freely available for any use with the following conditions: Usage restrictions for genome sequence data are noted within the species sections on the Credits page."
- **Per-species grants:** every kept species section on `credits.html` has a free-use data-use paragraph, which `download.sh` pins. For example: "The mouse genome data may be freely downloaded, used in analyses, and repackaged in databases if the data provider is properly acknowledged". hg38 is the GRC reference.
- **READMEs:** 11 of 12 bigZips READMEs state "NCBI places no restrictions on the use or distribution of the GenBank data". monDom5's says "All files in this directory are freely usable for any purpose."
- **Excluded on rights:**
  - susScr11 and rheMac10: Toronto Statement wording.
  - rn7: Baylor conditions-of-use pointer.
  - felCat9: no assembly-specific grant.
  - calJac4: WashU reserved-publication notice.
- **Excluded for homogeneity:** galGal6, at 5,506 blocks/Mb against 1,156–1,716 for the kept assemblies.
- **Precedent:** the same UCSC free-use basis covers the accepted `ucsc_hg38_gc5base_*`, `ucsc_hg38_phylop100way_*`, `ucsc_hg38_phastcons100way_*` and `ucsc_galgal3_quals_*` recipes. There is no SPDX identifier.

## Shape and conversion

- **Natural record:** one `.2bit` v0 sequence record, i.e. one main chromosome (`^chr([0-9]+[A-Z]?|[0-9]+[LR]|X|Y|Z|W)$`). `_random`, `_alt`, `_fix`, `chrUn*` and `chrM` are dropped.
- **Conversion:** the `maskBlockStarts` array (documented LE uint32) is copied verbatim. There is no delta, remap or width change.
- **Not emitted:** `maskBlockSizes` stays in the u16 range, so it would be a hollow 32-bit series. It and the N-block arrays are used only for validation.
- **Validation:** applied in download, build and verify (independent struct code).
  - Signature 0x1A412743 LE, version 0, reserved words 0.
  - Record length `16+8n+8m+ceil(dnaSize/4)` tiles exactly to the next index offset.
  - maskBlockCount > 0 and block sizes > 0.
  - Blocks are strictly ascending, disjoint and non-adjacent, with ends ≤ dnaSize.
  - Per-assembly pins: seqCount, index length, chromosome count, mask-block total, fetched bytes and starts_sha256.

## Accepted output

| assembly | chroms | values | mean start delta bp | blocks/Mb |
|---|---|---|---|---|
| hg38 | 24 | 3,985,624 | 758.3 | 1290.6 |
| panTro6 | 25 | 3,928,876 | 721.0 | 1387.0 |
| gorGor6 | 24 | 3,803,333 | 724.9 | 1379.4 |
| ponAbe3 | 24 | 3,913,534 | 721.3 | 1386.3 |
| mm39 | 21 | 4,009,333 | 663.4 | 1472.2 |
| canFam6 | 39 | 3,662,619 | 630.9 | 1585.1 |
| bosTau9 | 30 | 4,118,558 | 638.2 | 1566.9 |
| equCab3 | 32 | 3,225,241 | 747.0 | 1338.8 |
| oviAri4 | 27 | 4,068,798 | 635.3 | 1574.1 |
| monDom5 | 9 | 6,008,189 | 581.9 | 1715.5 |
| xenTro10 | 10 | 1,675,356 | 865.1 | 1156.0 |
| danRer11 | 25 | 2,168,299 | 620.3 | 1612.0 |

- **Primary samples:** 290
- **Primary values:** 44,567,760 uint32 LE
- **Primary bytes:** 178,271,040
- **Sample sizes:** minimum 27,575 values (panTro6 chrY), median 123,440.5, maximum 1,323,756
- **Value range:** maximum value 748,054,983 (monDom5 chr1); every sample's maximum exceeds 2^24
- **Strict v2:** OK
  - Own best depth-3 ratio 2.958 (`zl.sparse_num`), production geomean 2.913, gap −0.93 %.
  - Nearest neighbours:
    - `local:arxiv_cs_lg_2024q1_metadata:arxiv_cs_lg_published_at_u32`: fdist 0.232, d_bf 0.044, c_top3 0.045.
    - Falcon4i EER: 0.274.
    - `tr_train:gdc_ssm_position_u32`: 0.277.
    - Hi-C pos1: 0.49.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- `python3 tools/autocollect/gate.py staging/ucsc_goldenpath_2bit_softmask_block_start_u32` passed with no warnings, and the totals match the manifest.
- `bash staging/.../verify.sh` passed for all 12 assemblies (verify_ok 290 / 44,567,760 / 178,271,040).
- Offline build: build.sh, twobit.py and verify_softmask.py contain no network calls. No credentials appear in any script.
- **Byte inspection** with stdlib `struct`/`array`, from `/tmp/autocollect/<id>/`:
  - 10 samples decoded: strictly ascending, every value below dnaSize.
  - Primate delta modes at ~305–316 bp, the Alu length.
  - Delta entropy 10.4–10.9 bits; no duplicate sample sha256.
  - Log2-binned delta histograms over all 44.6M values are nearly identical across the 12 assemblies (median bin 9, p90 bin 11, binned entropy 2.48–2.62). The clade mix is therefore one regime.
- **Independent ground truth:** UCSC REST `getData/sequence` for hg38 chr1:11494–11514 returned `TTGGTCTCAGtagactccta`. The lowercase run starts at 11504, which matches the sample's second value (the first is 10000, the end of the telomeric N gap).
- **Rights:** I read the cached conditions.html, every kept species' credits.html data-use paragraph, and all 12 READMEs. A grep for restrict/reserve/publish/Toronto/condition/notice found no reservation clause in any kept README.
- **Novelty:** checked with `novelty.py --terms`, `--vocabulary` and `--type/--instrument/--archive`, plus a manual manifest grep for hgdownload/goldenPath/.2bit. `--url` crashes on an unrelated malformed corpus URL (tool bug). No `.2bit` or soft-mask recipe exists; genomic_positions holds gdc/kegg only; same instrument line and archive return 0.
