# CombPlex MIBI-TOF raw single-antibody ion-count images uint8: development report

## Outcome

`bia_sbiad873_combplex_mibitof_raw_ion_counts_u8` is accepted. It collects the raw multiplexed ion beam imaging (MIBI-TOF) single-antibody channel images of the CombPlex MIBI compression experiment (Ben-Uri, Ben Shabat, ..., Keren, Weizmann Institute; bioRxiv 2023, doi:10.1101/2023.09.09.556962), deposited in the EMBL-EBI BioImage Archive as S-BIAD873.

Each sample is one field of view (FOV) imaged in one antibody mass channel. Each value counts the secondary ions detected from one pixel at the mass of that antibody's lanthanide tag. The ions are produced by the Ionpath MIBIscope (O2+ primary ion beam, time-of-flight SIMS) from a stained human cancer tissue section.

No MIBI-TOF family exists anywhere in the local or downstream corpus. The closest family is `idc_htan_wustl_imc_marker_ion_counts_u16`, which differs in three ways:
- it is laser-ablation imaging mass cytometry, a different instrument line;
- it keeps only the dense Histone H3 channel;
- it is stored at 16 bits.

That recipe deliberately dropped the sparse 8-bit-range antibody markers, so this family is a new source and instrument line inside the metal-tagged tissue-imaging modality (novelty kind `new_source`).

## Source and rights

- **Source:** `https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/873/S-BIAD873/Files/CombPlex_data/MIBI_compression_experiment/Raw/<FOV>/<channel>.tiff`, anonymous HTTPS.
- **Selection evidence:** `File List.json`, with 24,547 entries. The Raw/ folder holds 390 entries over 48 FOVs. The rest of the deposit is CODEX fluorescence material, a different modality, plus the processed Clean/ trees.
- **Download:** 322 TIFFs × 2,097,422 bytes = 675,369,884 bytes.
- **Pins:** every TIFF is pinned by SHA-256 in `scripts/raw_tiffs.tsv`.
  - 13 pins come from author-phase probes.
  - 309 were recorded from the first verified autocollect download on 2026-12-23. BIA publishes no checksums, so these pins are tamper-evident from that download onward rather than independent provenance. The EMPIAR recipe was accepted on the same basis.
- **Licence:** CC BY 4.0. The BioStudies study record (`/api/v1/studies/S-BIAD873`) carries the study attribute `License = "CC BY 4.0"` with the URL `https://creativecommons.org/licenses/by/4.0/legalcode`. The licence applies to the whole study. `download.sh` fails unless the attribute, the URL, the accession and the CombPlex title are present.
- **Attribution:** the paper plus the S-BIAD873 accession.
- **Safety:** the specimens are de-identified human tissue sections and the samples hold counts only. Depositor e-mails in the study JSON are never emitted.

## Shape and conversion

- **Natural record:** one `Raw/<FOV>/<channel>.tiff`, a 1024×1024 image of one channel of one FOV. One TIFF becomes one sample, with no tiling or concatenation.
- **Decode:** the TIFF must be a little-endian baseline file written by tifffile with exactly these properties (all checked):
  - one IFD at offset 8 with exactly 14 tags in the expected order;
  - 1024×1024, BitsPerSample 16, SampleFormat 1, Compression 1, Photometric 1, SamplesPerPixel 1;
  - one strip at offset 270 of 2,097,152 bytes;
  - ImageDescription `{"shape": [1024, 1024]}`, Software `tifffile.py`, a 20-byte DateTime tag, and no next IFD.
- **Narrowing:** the strip is read as 1,048,576 `<H` values. Every value must be ≤ 255 (fatal in build and verify, never clipped), and the values are written as uint8 in stored row-major order.
- **Width:** uint16 is only the export container. The counts are small integers (global max 143), and uint8 is the narrowest width that holds them exactly. No scaling, offset, background removal or denoising is applied.
- **Excluded, with documented reasons:**
  - the 57 combinatorial-channel images (`144_*`, `147_*`, `153_*`): each pixel sums 2–4 antibody tags, and they compress differently (Strict v2 probe: best ratio 4.24 vs 6.06);
  - the Clean/ tree, a processed generation;
  - the 4 compressed `dsDNA.tif` files;
  - the 7 single-antibody images of `Slide_238_440-2`, which are byte-identical copies of those of `Slide_238_250-2`.

  FOV `Slide_238_404-1` carries only combinatorial channels.
- **Degeneracy checks (fatal in build and verify):** fewer than 4 distinct values, maximum below 3, zero fraction above 0.995, more than 1000 constant rows, or a duplicate pixel payload.

## Accepted output

- **Series:** `mibi_single_antibody_ion_counts_u8` (primary, native_numeric, uint8, little-endian).
- **Primary samples:** 322 × 1,048,576 values (shape [1024, 1024]).
- **Primary values and bytes:** 337,641,472.
- **FOVs:** 46.
- **Per channel:** CD45, CD8, HLA-DR, Ki67, Pan-Keratin and SMA have 46 images each; dsDNA has 42; p53 has 4.
- **Per-image range:** maximum 9–143, mean 0.0196–10.71 counts/pixel, zero fraction 0.245–0.982, order-0 entropy 0.136–4.39 bits.
- **Zeros:** the global zero share is 0.761.
- **Per-channel means:** dsDNA 0.70–10.7, SMA 0.22–7.9, Pan-Keratin 0.03–4.1, CD45 0.09–2.4, HLA-DR 0.08–2.2, CD8 0.03–0.81, Ki67 0.02–0.33, p53 0.06–0.24.
- **Aggregate SHA-256** of the sample bytes in index order: `18932cd27747b61482164b6b5ae732368b0c8a4632c240ecbcf71bf4aa8891df`.
- **Strict v2 (full output):** verdict OK, not redundant, with no sibling or interleave warnings.
  - Best depth-3 ratio 8.50 (top operation `zl.sparse_num`), production gap -1.88%.
  - Nearest families:

| Family | Pool | fdist | d_bf |
|---|---|---|---|
| `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8` | local | 0.228 | n/a |
| `usgs_bbs_fifty_stop_bird_counts_u8` | – | 0.255 | 0.26 |
| `bbs_stop_count_u8` | TR OOD | 0.284 | – |
| `chemin_eda_coka_photon_count_map_u8` | TR OOD | 0.314 | 0.57 |
| `meped_tel0_p3_codes_u8` | TR OOD | 0.323 | 0.087 |

- **Fill warning (mode share 0.91):** justified. On the 12-file Strict v2 subset zeros take 0.91 of values; over the full output they take 0.761. Each zero is a measured pixel with no ion detected at that mass, not padding. The CheMin photon-count-map and DANDI threshold-crossing recipes were accepted on the same reasoning at mode shares of 0.93–0.95.

## Judge checks

- **Mechanics:** `gate.py staging/<id>` passes with no warnings (322 samples, median 1,048,576 values, width 8).
- **Reproducibility:**
  - I ran `verify.sh` myself: exit 0, 39 s.
  - `verify.sh` independently re-unpacks every strip with `struct '<1048576H'`, byte-compares each sample, recomputes stats, `samples.jsonl` and `ingest_stats.json`, and enforces all 322 pins and the manifest totals.
  - `build.sh` reads only `.data/downloads`.
  - The download log shows 503 retries, recovery in pass 2 and completion at pass 5, the 675,369,884-byte inventory, and zero `WARNING` lines (no value > 255).
- **Pins:** all 322 rows are filled, and they equal `source_inventory.json`.
- **TIFF structure:** I dumped the IFD of 3 TIFFs (first, middle and last pin) with my own `struct` code. The tags match the documented layout, every high byte sampled is 0, and each sample equals its strip's low bytes.
- **Bytes:**
  - Histograms of 6 samples, spanning all density regimes and p53, are Poisson-like with geometric tails.
  - Lag-1 spatial correlation runs from 0.13 to 0.95, and 8×8 block maps show tissue morphology.
  - Raw artifacts are present, such as an elevated first row and background steps, which is consistent with "Raw".
- **Near-duplicates:** I computed pairwise 32×32 block-sum correlation over all 51,681 pairs.
  - The top same-channel pair (serial sections of core B427, SMA) has pixel correlation 0.45 and 51% equal pixels: distinct acquisitions.
  - The top cross-channel pair (SMA vs dsDNA in `Slide_238_429-1`, pixel correlation 0.87) has means of 0.33 vs 2.81: physical co-localisation or crosstalk, not copies.
- **Rights:** I read the downloaded study JSON myself. It has accno S-BIAD873 and `License = CC BY 4.0` with the legalcode URL. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` (mibi, combplex, S-BIAD873, ion beam, MIBI-TOF, MIBIscope, secondary ion, cytometry, imaging mass, lanthanide) finds only the 99mTc-MIBI SPECT recipe and the 16-bit IMC Histone H3 recipe.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
  - `--url` crashes on a malformed corpus URL ("Invalid IPv6 URL"). Instead I grepped `datasets/`, the staging manifests, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv`; no S-BIAD873 or CombPlex path exists outside this recipe and its own ledger row.
- **Scope:** I re-derived the File List breakdown. MIBI material exists only in `MIBI_compression_experiment`: Raw has 390 files over 48 FOVs, Clean has 2,635 processed files. Every non-duplicate uniform single-antibody Raw image is taken.
- **Homogeneity:** one instrument, unit, lattice, geometry and export. Channel density overlaps with the within-channel variation across FOVs. The accepted tCyCIF recipe likewise keeps 6 antibody markers in one series.
- **Open points (not blocking):**
  - p53 contributes only 4 images, which is the full p53 population in the deposit.
  - The production gap of -1.88% sits close to the -2% parity edge.
  - `novelty.py --url` needs a fix for malformed corpus URLs.
