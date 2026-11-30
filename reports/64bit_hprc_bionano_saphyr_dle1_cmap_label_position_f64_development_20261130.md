# HPRC Bionano Saphyr DLE-1 consensus-map label position float64 development

## Outcome

Accepted `hprc_bionano_saphyr_dle1_cmap_label_position_f64`. It holds the label positions of Bionano optical genome maps: for each de novo assembled consensus map, the bp coordinate of every fluorescently labelled CTTAAG (DLE-1) site. Values are taken from the `Position` column of the CMAP 0.2 files written by the Solve 3.5 RefAligner assembler for the HPRC year-1 individuals on the CC0 AWS Open Data bucket `s3://human-pangenomics`.

This is the corpus's first optical-mapping family, at any width and in either the local or the downstream corpus. The two accepted HPRC recipes (`hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8`, `hprc_revio_fiberseq_hifi_pulse_width_u8`) use sequencing reads from other bucket directories and hold different quantities. The vocabulary's `genomic_positions` entries are 32-bit catalog coordinates (somatic mutations, KEGG genes), not instrument measurements.

## Source and rights

- Objects: all 30 `working/HPRC/<sample>/raw_data/bionano/<sample>_Saphyr_DLE1_<job>.cmap` keys in the bucket. `discover.sh` lists all 398 `working/HPRC/` sample prefixes.
  - Total 2,927,482,128 bytes, LastModified 2020-11-14.
  - Pinned in `scripts/cmaps.tsv` by key, size and 2-part (64 MiB) multipart ETag.
  - `download.sh` HEAD-checks size and ETag, recomputes the multipart ETag from the bytes, parses every file in full against the CMAP contract, and records SHA-256 in `inventory.tsv`. `build.sh` and `verify.sh` re-check the SHA-256.
- The sibling `.bnx.gz` raw-molecule files (about 2 GB each) are not downloaded.
- License: CC0 1.0. The AWS Open Data registry entry `hpgp-data.yaml` states `License: "[Creative Commons CC0 1.0 Universal](...)"` for `arn:aws:s3:::human-pangenomics`. `download.sh` re-fetches it and requires that line and the ARN on every run. This is the same evidence as the two accepted HPRC recipes.
- Safety: the DNA comes from openly consented 1000 Genomes / HPRC lymphoblastoid cell lines. Only consensus label coordinates (about 5 kb spacing) are emitted: no sequence, reads or genotypes.

## Shape and conversion

- Header contract, enforced per file by both build and verify:
  - `CMAP File Version: 0.2`, `Label Channels: 1`, `Nickase Recognition Site 1: cttaag;bngflgr001`;
  - RefAligner `SVNversion=10436` / `RefAligner.cpp 10409` (Solve 3.5 branch);
  - the fixed 17-column `#h`/`#f` layout.
  - Only the hostname (saphyr1a-d, bionanophi1-2) and the map count (385-598) vary between files.
- Natural record: one consensus map (CMapId), the assembler's contig-equivalent. It is an ordered label sequence from near 0 to ContigLength. Emitting one sample per file would concatenate independent maps, so each map is its own sample.
- Primary: `Position` (column 6) of rows with `LabelChannel` == 1, in SiteID order.
  - Parsed with `float()` and written as little-endian IEEE-754 binary64. No delta, rescaling or re-ordering.
  - The `#f` line declares the column as float. Values carry one decimal and reach 1.38e8, so float32 cannot hold them.
- The `LabelChannel` == 0 end-of-map sentinel row (SiteID NumSites+1, Position == ContigLength) is checked, dropped and documented in `missing_value_policy`.
- Whole maps with fewer than 1,000 labels are dropped; no map is split, truncated or merged. This follows the dandi_000021, Pfam profile-HMM and HPRC ONT precedents.
  - 10,283 of 13,746 maps are dropped, mostly short unphased (X0) fragments with a median of about 50-130 labels.
  - The dropped maps hold 4.0% of labels.
- Allele structure (not stated in the recipe README): Solve 3.5 runs a haplotype-aware assembly. CMapIds `N1`/`N2` are the two allele maps of one locus, and `N0` maps are unphased. 3,204 of the 3,463 samples are in complete X1/X2 pairs. Each allele is a separate record in the source product, so both are kept.

## Accepted output

- Files / individuals: 30 / 30
- Maps walked: 13,746; kept: 3,463 (103-137 per individual); dropped below 1,000 labels: 10,283
- Labels: 31,367,832 total; 30,119,404 kept (96.02%)
- Primary bytes: 240,955,232 (one series, `dle1_consensus_map_label_position_f64`)
- Sample length: minimum 1,003, p05 1,339, median 7,366, p95 20,472, maximum 28,028
- Value range: 20.0 to 138,211,571.6 bp; 0 equal adjacent positions
- Breadth (zlsim, measured by the driver): OK. Nearest family `jpl_gnssro_cosmic1_l1b_excess_phase_f64` (distance 0.0526, compression loss 0.186). The most compression-similar family is `dandi_000021_allen_npx_unit_spike_times_f64` (distance 0.0995, loss 0.045).

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: exit 0, `verify_ok samples=3463 values=30119404 bytes=240955232 median=7366 maps_dropped_below_1000=10283 hprc_samples=30`.
  - verify uses its own byte-level parser, not `scripts/cmap.py`, and compares every sample byte for byte.
  - `build.sh` and `verify.sh` contain no network calls.
- Bytes: decoded 8 samples with `struct` (6 random, plus the largest and smallest).
  - All values are exact multiples of 0.1 bp and strictly increasing.
  - First labels sit at 7-90 kb; the last label is within kb of ContigLength.
  - Label spacing: minimum about 450 bp (the optical resolution limit), median 3.7-4.8 kb, maximum 43-173 kb.
  - Float32-exact: 4-22%; integral: 9-11%.
  - No exact duplicate samples (SHA-256).
- Independence of maps:
  - Across two individuals, 0 of 963,173 exact 0.1 bp delta triples match. The maps are independent de novo measurements, not copies of a reference digest.
  - Within an individual, allele partners share relative spacing. After a per-segment offset, about 70% of a map's labels have an exact counterpart in the partner and about 91% are within 50 bp.
  - Because the offsets differ, only 0.22% of all float64 values recur exactly in another map of the same individual.
  - 146 samples share an identical leading stretch with their partner (median 36, maximum 129 values).
  - The redundancy is therefore semantic, in the delta domain, not byte duplication. It is recorded here because the recipe README does not mention it.
- Rights: fetched `hpgp-data.yaml` myself; it is byte-identical to the downloaded copy, with CC0 1.0 for `arn:aws:s3:::human-pangenomics`. The credential scan of all scripts was clean.
- Novelty:
  - `novelty.py --url` matches only the candidate itself.
  - The terms bionano, saphyr, cmap, optical map, genome map, DLE1, bnx and refaligner give no recipe, registry or downstream hits. The ledger hits are the unrelated N-CMAPSS 'cmap' substring and the screened-out GIAB Irys BNX candidate.
  - `--type` finds 0 and `--instrument` finds 0; `--archive` finds the two HPRC sequencing recipes.
  - Labelled `new_modality`.
- Extraction ratio is about 1/12. The absolute kept signal (241 MB) is large and no leaner source exists (the BNX molecule files are larger), so the ratio is tolerated under the criteria.
