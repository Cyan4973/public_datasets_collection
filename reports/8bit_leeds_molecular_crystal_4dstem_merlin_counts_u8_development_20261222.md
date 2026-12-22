# Leeds molecular-crystal 4D-STEM Merlin/Medipix counts uint8 development

## Outcome

Accepted `leeds_molecular_crystal_4dstem_merlin_counts_u8`. It holds native uint8 electron-counting nanobeam diffraction patterns from scanning electron diffraction (4D-STEM) maps of beam-sensitive organic molecular crystals. The source is the University of Leeds deposit *Molecular Crystals 4D-STEM Dataset for Microscopic Dislocation Analysis* (Pham, Koniuch, Wynne, Brown, Collins 2024, doi:10.5518/1589).

How it relates to nearby families:
- **Local `zenodo_astar_niti_sped_patterns_u8` and downstream `sped_diffraction_pattern_u8`:** the same modality (8-bit scanning electron diffraction patterns, `spot_diffraction`). Those are CCD-imaged phosphor-screen precession patterns of a metal.
- **`empiar_13137_empad_ptychography_diffraction_f32`:** 32-bit, analog EMPAD frames of a protein.
- **This recipe:** direct hybrid-pixel counting of a 6-bit Medipix sensor, 2x2-binned, on low-dose organic crystals.

Novelty is therefore `new_content_same_modality`, not `new_modality` as the manifest states. Strict v2 measures it as distinct, verdict OK:
- the nearest family is `noaa_cpc_cmorph_8km_30min_precip_rate_codes_u8`, with fdist 0.391, d_bf 0.327 and c_top3 0.83;
- best depth-3 ratio 22.6 (`zl.sparse_num`);
- production gap -6.14%.

## Source and rights

- Landing page: https://archive.researchdata.leeds.ac.uk/1371/. Three zips are used:
  - anthracene: 1,248,477,235 B
  - p-terphenyl: 2,856,474,762 B
  - wax: 372,014,463 B
- Central-directory offsets, member offsets, sizes and CRC-32 are pinned in `sources.tsv`.
- License: CC BY 4.0.
  - The pinned `README_Pham_2024.txt` (sha256 `9248565733dd432b7f74476af3c6f4e678802eae300a344595248d1b1a845b98`), section 2, says: "Unless otherwise stated, this dataset is licensed under a Creative Commons Attribution 4.0 International Licence".
  - The landing page lists "Creative Commons Attribution 4.0 International (CC BY 4.0)" and DC.rights `cc_by_v4_0` on each zip used.
- Access is anonymous HTTPS with byte ranges.
- Byte-range prefixes only: 738,654,573 bytes (16.5% of the 4.48 GB of the 16 members). The length and sha256 of each prefix are pinned. On disk: 738,965,566 bytes.

## Shape and conversion

Each scan is one HyperSpy 0.11 HDF5 file (`*_binned2.hdf5`, a single zip deflate member). Its dataset `/Experiments/__unnamed__/data` is uint8 of shape (255,255,257,257), chunked (2,4,257,257) under a v1 B-tree, with filters shuffle (an identity for 1-byte values) and deflate.

Conversion steps:
1. Raw-inflate the member prefix.
2. Parse the HDF5 with a pure-stdlib reader (superblock v0, v1 object headers, layout v3).
3. Walk the chunk-leaf sibling chain to the 64 chunks of chunk-row nav_y=32.
4. Inflate each chunk to exactly 528,392 bytes.
5. Drop the padding past nav_x=254.
6. Write each 257x257 pattern unchanged (det_y slow, det_x fast) as one sample.

Scope:
- **Selection:** every probe position of the two complete raster lines nav_y=32 and 33 in each of the 16 native-geometry specimen scans: anthracene 5, p-terphenyl 9, wax 2.
- **Excluded:**
  - theophylline, because its patterns were rotated and resampled (the README confirms the cross gap rotates after calibration);
  - the Au cross-grating and MoO3 calibration scans;
  - the TIFF dose series.
- **Natural record:** `4d_stem_diffraction_frame`, as in `empiar_13137`.

## Accepted output

- Scans: 16 (all native-geometry specimen scans in the deposit)
- Primary samples: 8,160 (510 per scan)
- Values per sample: 66,049 (257x257); primary values and bytes: 538,959,840
- Value range 0..252. Every value 0..252 occurs; 253-255 never do.
- Zero share overall: 94.72%. Per scan: 0.884-0.979.
- Saturated values (252): 92,237 in total, 1,337-8,380 per scan.
- Per-scan median nonzero pixels per pattern: 1,624-7,522.
- Per-scan median counts outside the direct beam: 2,003-14,104.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh** (my own run): passes in 8.8 s. It uses an independent signature-scan chunk locator and plain zlib, byte-compares all 8,160 samples, checks the cross-gap and range invariants, and checks the manifest totals.
- **Build is local-only:** `build.sh` calls only the self-test and `build.py` on local prefixes. No network or credentials in any script.
- **Pins:** `prefix.py check` (the current download.sh's reuse path) validates all 16 prefixes against the `sources.tsv` prefix_bytes/sha256 pins. The pinned total is 738,654,573 bytes, which equals the driver's download log.
- **Independent decode:** my own decoder (raw inflate, my own TREE type-1 leaf parse, zlib) reproduces chunk (32,100) of `pterphenyl_mg31258_20220323_160424` and of `wax_na_20210722_212158`, and chunk (32,252) of `anthracene_mg31872_20221020_211713`, byte for byte against the shipped samples. This confirms the axis order and the padding drop.
- **Bytes:**
  - The histogram decays smoothly from 1 upward. The 252 spike is 4x63, 2x2-binned 6-bit saturation.
  - A small spike at 63 traces to two fixed hot detector pixels, (130,181) and (84,115): a native detector feature.
  - Binned row and column 128 (the cross gap) are zero in every frame.
  - Neighbouring patterns (x vs x+1, y32 vs y33) differ by L1 fractions of 0.21-0.48, so they are Poisson-distinct, not duplicates.
  - 328 direct-beam-only (vacuum) patterns sit at the ends of the mg31258 scan lines. They are natural.
- **Fill warning:** mode share 0.989 in the Strict v2 sample, 0.947 overall. Justified as inherent sparsity: ~1 pA x 1 ms is about 6k electrons over 66k pixels.
- **Homogeneity:** one detector, one dwell, binning and lattice. The 200 kV vs 300 kV scans cannot be told apart from the prefix; this changes camera scale, not the unit or the generation process.
- **Novelty:** `novelty.py --url` crashes inside the tool ("Invalid IPv6 URL"), so I grepped manually. There is no prior Leeds, 10.5518/1589, Medipix or Merlin source locally or in the registry, but `spot_diffraction` already exists at 8 bits both locally and downstream. Label: `new_content_same_modality`. The breadth keys returned here are spot_diffraction / jeol_arm300cf_epsic_merlin_medipix_counting / archive.researchdata.leeds.ac.uk.
- **Manifest inaccuracy to note:** the manifest's `novelty_kind = "new_modality"` and its fresh `measurement_type` overclaim. Both fields are descriptive and non-authoritative, and the registry gets the judge's labels.
