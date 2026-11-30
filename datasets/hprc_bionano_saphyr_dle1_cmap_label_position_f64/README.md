# HPRC Bionano Saphyr DLE-1 consensus-map label positions (float64)

Label positions (bp) of Bionano optical genome maps: for each de novo assembled
consensus map, the coordinate of every fluorescently labelled CTTAAG (DLE-1)
site, as written in the `Position` column of the CMAP 0.2 file produced by the
Solve 3.5 RefAligner assembler. One float64 sample per consensus map.

- Source: Human Pangenome Reference Consortium, AWS Open Data bucket
  `s3://human-pangenomics`, `working/HPRC/<sample>/raw_data/bionano/<sample>_Saphyr_DLE1_<job>.cmap`.
- License: CC0 1.0. The AWS Open Data registry entry
  (`awslabs/open-data-registry/datasets/hpgp-data.yaml`, resource
  `arn:aws:s3:::human-pangenomics`) states
  `License: "[Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/deed.en)"`.
  `download.sh` re-checks this on every run.
- Scope: all 30 Saphyr DLE-1 `.cmap` objects in the bucket (30 HPRC year-1
  individuals; discover.sh lists all 398 `working/HPRC/` sample prefixes),
  2,927,482,128 bytes, LastModified 2020-11-14.

## Homogeneity

All 30 headers match: `CMAP File Version: 0.2`, `Label Channels: 1`,
`Nickase Recognition Site 1: cttaag;bngflgr001`, RefAligner SVN 10436
(Solve 3.5 branch, `RefAligner.cpp` r10409, avx2 build), and the same 17-column
`#h`/`#f` layout. Only the per-job hostname (saphyr1a-d, bionanophi1-2) and the
map count (385-598) differ. Every file is one individual's de novo
assembly. One unit (bp), one 0.1 bp text lattice, one generation process.

## Record boundary

The natural record is one consensus map (CMapId). It is the assembler's
contig-equivalent: an independent ordered label sequence, starting near 0 and
ending at ContigLength. A per-file sample (one individual's whole map set)
would be a concatenation of these records. Rule 8 rules that out, so the
recipe emits one sample per map.

Map sizes are very skewed. A boundary walk over 415 of HG00438's 417 maps gave
NumSites min 9, p25 64, median 116, p75 1,835 and max 24,940; 299 maps
have fewer than 1,000 labels. Maps with NumSites < 1,000 (short consensus
fragments) are therefore dropped whole, as below the per-sample floor. The
accepted `dandi_000021_allen_npx_unit_spike_times_f64` drops units with fewer
than 1,000 spikes the same way. The kept maps carry 96% of the labels.
The exact dropped map/label counts are in
`filtered/<id>/ingest_stats.json`. No map is split, truncated or merged.

## Realized output

- 3,463 samples (of 13,746 maps; 10,283 maps below 1,000 labels dropped),
  103-137 per individual, all 30 individuals.
- 30,119,404 label positions kept out of 31,367,832 (96.0%); 240,955,232 bytes.
- Labels per sample: min 1,003, p05 1,339, median 7,366, p95 20,472, max 28,028.
- No equal adjacent positions in any kept map.

## Conversion

- Skip `#` header lines; split rows on tabs (17 fields).
- Keep rows with `LabelChannel` (col 5) == `1`; emit `Position` (col 6) via
  `float()` as little-endian IEEE-754 binary64, in file order (SiteID order).
- The `LabelChannel == 0` row ending each map is the end-of-map sentinel
  (SiteID NumSites+1, Position == ContigLength). It is checked, then dropped.
- No delta encoding, rescaling or re-ordering. Maps keep the file's order,
  which is not sorted by CMapId.
- Values reach about 1.1e8 bp with one decimal (10 significant digits). They
  are not integral and mostly not float32-representable, so float64 is the
  honest width.
- StdDev, Coverage, Occurrence, ChimQuality, SegDup/Fragile, OutlierFrac,
  ChimNorm and Mask are not emitted.

## Files

- `discover.sh`: documents how `scripts/cmaps.tsv` was resolved (S3 ListObjectsV2).
- `scripts/cmaps.tsv`: 30 pinned keys, sizes, multipart ETags (2 parts of 64 MiB).
- `scripts/cmap.py`: stdlib CMAP 0.2 parser plus contract checks (used by download/build).
- `download.sh`: CC0 check, HEAD pin check, resumable curl, multipart-ETag
  recomputation, full structural parse, `inventory.tsv` with SHA-256.
- `build.sh`: writes the samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent byte-level parser. It re-derives every sample and
  compares bytes, index fields, the 30-individual scope and the manifest
  totals, and rejects constant or degenerate samples.

## Caveats

- This is a derived consensus product (assembler output), not raw molecule
  images. The raw `.bnx.gz` molecule files (~2 GB each, integer-ish positions)
  are not used.
- Extraction ratio is about 1/12 (2.9 GB of text for roughly 240 MB of float64).
- Long monotone ramps per sample. Their compression similarity to other
  monotone f64 families is untested until the zlsim gate runs. The values are
  deliberately not transformed.
