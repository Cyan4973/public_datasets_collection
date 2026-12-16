# Roadmap ChromHMM 18-state chromatin-state bins uint8 development

## Outcome

Accepted `encode_roadmap_chromhmm18_state_bins_u8`. It is one whole-genome uint8 sample per Roadmap reference epigenome, holding the native ChromHMM state number (1..18) of the Roadmap **18-state expanded model** for every 200-bp bin of hg19 chr1..chr22 and chrX.

This is the first chromatin-state segmentation in the corpus. The ENCODE host is already used, but for different quantities:
- `encode_methylation_pct_u8`: per-CpG methylation percent
- `encode_atac_fold_change_signal_f32`: ATAC fold-change signal

The novelty is honestly a **new quantity**. Categorical label streams already exist, for example `uci_mhealth_activity_state_u8` and the segmentation label maps.

## Source and rights

- **Source:** ENCODE portal, `type=Annotation`, `annotation_type=chromatin state`, `award.project=Roadmap`.
  - 98 annotations, all "ChromHMM 18-state model for ...".
  - Each has one hg19 `bigBed bed9` (`E###_18_core_K27ac_dense.bb`), award ROADMAP, lab Anshul Kundaje.
  - File status is *archived*: superseded in the portal's view, but still downloadable.
- **Selection:** sort by ENCSR accession, then take ranks `round(i*97/39)` for i = 0..39. The 40 picks are frozen in `sources.tsv` with ENCODE md5 and size.
- **Download:** 308,910,183 bytes (40 files, 4.9-10.7 MB each). All files resolve to `s3://encode-public`.
- **License:** ENCODE Data Use Policy for External Users: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions."
  - `/about/data-use-policy` adds "available for unrestricted use immediately upon release".
  - The AWS Open Data registry entry for `encode-public` ("Released and archived ENCODE data") gives the same sentence as its license.
  - `download.sh` fails if the sentence disappears from the citing page.
  - This is the same basis as the two accepted ENCODE recipes.
  - It is a policy statement rather than a CC licence, and the Roadmap consortium's own policy page was unreachable (HTTP 503).

## Shape and conversion

- **Natural record:** one epigenome's genome-wide dense segmentation, i.e. one bigBed.
- **Decoder:** `scripts/bigbed.py`, pure stdlib. It reads the header, chrom B+ tree, R-tree leaves and zlib blocks, and self-tests on synthetic bigBeds (including negative cases) at every download and build.
- **Value:** the leading integer of the `N_Mnemonic` field, unchanged. Each segment writes that value `(end-start)/200` times, which restores ChromHMM's native per-bin label sequence.
- **Fatal checks:**
  - every kept chromosome must equal its hg19 size
  - segments must tile each chromosome from 0 with no gaps or overlaps
  - every boundary must be a multiple of 200
  - state names must be the 18 model mnemonics
  - the record count must match the header
- **Bin grid:** floor(size/200) bins per chromosome. ChromHMM never labels the trailing partial bin; `tail_truncations` = 0 in all 40 files.
- **Chromosome layout:** chrY and chrM are decoded and validated but not emitted, so male and female epigenomes share one layout of 15,181,508 bins.

## Accepted output

| | |
|---|---|
| Series | `chromhmm18_state_u8`, primary, uint8 little-endian, native_numeric |
| Samples | 40 (one per epigenome: ESC/iPS, ESC-derived, blood, fetal and adult tissues, primary cultures, A549, HepG2) |
| Values per sample | 15,181,508 (identical layout) |
| Primary values / bytes | 607,260,320 |
| Segments per sample | 331,210-735,853 |
| Distinct states | 18 in every sample |
| Per-sample mode (state 18 Quies) share | 0.393 (E017) to 0.797 (E038) |
| Pooled state fractions | Quies 64.4%, TxWk 11.8%, ReprPCWk 7.8%, Het 5.1%, Tx 3.4%, EnhWk 2.0%, others < 1.2% each |
| Aggregate SHA-256 (index order) | `210b0f193b9b871c6f0f2ae88ef670c9fd33e79d86ae0dd40c4838cfa6c107d0` |
| Strict v2 | STRONG; nearest `noaa_asos_1min_pg2_temperature_dewpoint_i8:dew_point_temperature_degf_i8` (fdist 0.418, d_bf 1.26, c_top3 1.42); best_bf 28.46 (`zl.range_pack`), gap_pct 19.49 |

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/encode_roadmap_chromhmm18_state_bins_u8` passes with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself; it exits 0.
  - All 40 samples are byte-identical to the independent sequential-zlib re-derivation.
  - The sha256, index fields, manifest totals (40 / 607,260,320) and the 1..18 range all match.
  - The degeneracy checks pass: at least 12 states, mode share < 0.95, at least 50k runs.
  - `build.sh` only reads `.data/downloads` after checking size and md5.
- **Bytes:** I inspected E038, E040, E047, E017, E118 and E003 with stdlib Python.
  - The histograms are plausible and all 18 states are present.
  - Run lengths: median 4-6 bins, p99 218-754, maximum 105,249.
  - The longest run lies exactly at hg19 chr1:121.49-142.54 Mb, the centromere/heterochromatin gap. This confirms the karyotype offsets and 200-bp coordinates.
  - zlib-9 ratios are 17-34×. That is long-run categorical material, not degenerate.
- **Near-duplicates:** the closest pair (T-helper naive E038 vs CD8 naive E047) agrees on 84% of bins overall but only 45% outside shared quiescent bins. Distant pairs agree on 45-54% overall.
- **Rights:** I read the saved citing-encode JSON and the live `/about/data-use-policy`, and fetched the AWS Open Data `encode-public` registry entry. All 40 file JSONs give `s3_uri` in `encode-public`. There are no credentials in the scripts and no personal data: these are model labels, with no sequence or genotype.
- **Novelty:** `novelty.py` found no URL match apart from the shared ENCODE host. The terms chromhmm, chromatin state, 18-state and Quies match no recipe, registry, ledger or downstream entry, and the breadth-key lookups return 0 members. The driver's redundant, sibling, fill and interleave lists are all empty.
- **Volume:** all 98 epigenomes would be about 1.49 GB, over the 1 GB cap. Forty evenly spaced epigenomes (607 MB from a 309 MB download) is a coherent bounded subset well above the sample-count guidance.
- **Residual caveats:**
  - The files are ENCODE-*archived*, so link rot is possible later, but they are md5-pinned.
  - The rights basis is a policy statement shared with the existing ENCODE precedents.
