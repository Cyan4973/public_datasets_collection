# CombPlex MIBI-TOF Raw Single-Antibody Ion-Count Images (S-BIAD873) UInt8

This recipe collects 322 raw multiplexed ion beam imaging (MIBI-TOF) images
from the CombPlex MIBI compression experiment (Ben-Uri, Ben Shabat, ..., Keren,
Weizmann Institute; bioRxiv 2023, doi:10.1101/2023.09.09.556962). They are
deposited in the EMBL-EBI BioImage Archive as study S-BIAD873.

Each sample is one 1024x1024 field of view (FOV) in one single-antibody mass
channel. Each pixel holds the number of secondary ions, at the mass of one
lanthanide-tagged antibody, that the Ionpath MIBIscope (O2+ primary ion beam,
time-of-flight SIMS) detected from one pixel of a stained human cancer tissue
section.

## Licence

The BioStudies study record
(<https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD873>) carries the
attribute `License = "CC BY 4.0"`, qualified by the URL
<https://creativecommons.org/licenses/by/4.0/legalcode>. `download.sh` fetches
the record and fails unless both are present. Attribution: cite the paper and
the S-BIAD873 accession.

## What is collected

- **Source tree.** `CombPlex_data/MIBI_compression_experiment/Raw/<FOV>/<channel>.tiff`.
  The ReadMe of the deposit says Raw holds the raw data and Clean holds images
  produced by the CombPlex cleaning scripts. Clean is a different generation
  process and is not used.
- **Channels.** The single-antibody channels CD45, CD8, HLA-DR, Ki67,
  Pan-Keratin, SMA (46 FOVs each), dsDNA (42 FOVs) and p53 (4 FOVs), 322 images
  in total. Every non-duplicate uniform single-antibody Raw image is taken.
- **Excluded from Raw.**
  - The 57 combinatorial channels (`144_HLA_Keratin_Ki67_SMA`,
    `147_CD8_HLA_SMA`, `153_SMA_Keratin_CD45`, 19 FOVs). Several antibodies
    share one metal tag there, so each pixel counts the union of 2-4 stains. A
    Strict v2 probe on 6 of them against 13 single-antibody images gave
    distinct compression behaviour (best depth-3 ratio 4.24 vs 6.06; not
    sibling clones). Following the screener, they are left out rather than
    mixed into the single-antibody series.
  - The 4 small dsDNA `.tif` files (129-205 KB) of the Slide_196 FOVs. They
    are compressed and use another layout.
  - The 7 single-antibody images of `Slide_238_440-2`. They are byte-identical
    copies of those of `Slide_238_250-2`. Full-file SHA-256 matched for dsDNA
    and Ki67, and the SHA-256 of a 64 KiB mid-image range matched for all 7.
    The combinatorial channels of the two FOVs differ, so this looks like a
    copy error in the deposit. The 250-2 copies are kept. A 64 KiB mid-image
    range survey of all 386 uniform Raw files found no other duplicates, and
    build/verify treat any duplicate pixel payload as fatal.
- **Sample layout.** One sample per TIFF: 1024 rows x 1024 columns of uint8,
  row-major as stored, named `<FOV>__<channel>.u8`. 1,048,576 values per
  sample, 337,641,472 bytes in total.
- **Download.** 322 x 2,097,422 = 675,369,884 bytes, plus the study JSON and
  File List.json (about 5.9 MB).

## Decode and width

Every Raw TIFF was written by `tifffile.py` in 2022 and has the same structure:

- the `II*` little-endian header;
- one IFD at offset 8 with exactly 14 tags;
- 1024x1024, BitsPerSample 16, SampleFormat 1 (unsigned), Compression 1,
  Photometric 1, SamplesPerPixel 1;
- one strip at offset 270 of 2,097,152 bytes;
- ImageDescription `{"shape": [1024, 1024]}`, Software `tifffile.py`, a
  DateTime tag, and no second IFD.

`scripts/combplex_mibi.py` checks every one of these fields. It then reads the
strip as `<H`, asserts that every value is at most 255, and writes the values
as bytes. Build and verify **fail rather than clip** if any value exceeds 255;
in that case the family belongs at 16 bits. `download.sh` only warns on such a
value, so that a valid transfer is kept for diagnosis.

Evidence that 8 bits holds the data:

- the realized build (all 322 files, every pixel) has a global maximum of
  143 and per-file maxima of 9-143; build and verify both enforce <= 255;
- 13 single-antibody files fetched in full during the author phase had maxima 17-125;
- a 64 KiB mid-image range (rows 512-543) of every one of the 386 uniform Raw
  files had maxima of at most 130 (per channel: dsDNA 15-125, SMA 7-130,
  Pan-Keratin 2-94, HLA-DR 6-92, CD45 8-58, Ki67 3-45, CD8 2-41, p53 4-9).

The uint16 container is an export choice. The counts are small integers, and
uint8 is the narrowest standard width that holds them exactly. No scaling,
offset, background removal or denoising is applied.

## Why this material

MIBI-TOF images are sparse ion-count rasters that carry tissue morphology:
nuclei in dsDNA, epithelium in Pan-Keratin, stroma in SMA and scattered immune
cells in CD45, CD8 and HLA-DR. On the author-phase probes:

- zeros make up 50-95 % of pixels;
- means are 0.06-6.5 counts/pixel;
- order-0 entropy is 0.3-3.1 bits;
- zlib-9 ratios on uint8 are 2.9x-17x.

Over the full realized build (322 images): zero fraction 0.245-0.982, means
0.020-10.7 counts/pixel, order-0 entropy 0.14-4.39 bits, maxima 9-143.

Novelty (`tools/autocollect/novelty.py --terms`):

- No MIBI imaging family exists locally, in the ledger or downstream. The
  only "mibi" hits are the 99mTc-MIBI SPECT recipe and its downstream mirror.
- The closest modality is `idc_htan_wustl_imc_marker_ion_counts_u16`
  (laser-ablation imaging mass cytometry, 16-bit, Histone H3). That is a
  different instrument line and width.

Strict v2 probe (author phase, `zlsim.py gate` on the 13 probe single-antibody
images converted to uint8):

- verdict OK, not redundant;
- nearest family `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8` at fdist
  0.287 (not a clone), then the POES MEPED count codes at fdist 0.30;
- the screener-listed families `dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8`
  and `empiar_10511_k2_counting_movie_frames_u8` were not among the 10 nearest;
- production gap -0.1 %;
- the probe reported a fill warning (mode share 0.94). The zero-dominated
  sparsity is native to ion counting at these doses.

Strict v2 build-phase gate (`strict_v2.py gate` on the full 322-sample output):

- verdict OK, not redundant, no sibling clones (single series);
- best depth-3 ratio 8.50 (top op `zl.sparse_num`), production geomean 8.23,
  gap -1.88 %;
- nearest: `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8` fdist 0.228,
  `usgs_bbs_fifty_stop_bird_counts_u8` fdist 0.255 (d_bf 0.26), TR OOD
  `bbs_stop_count_u8` 0.284, TR OOD `chemin_eda_coka_photon_count_map_u8` 0.314
  (d_bf 0.57), TR OOD `meped_tel0_p3_codes_u8` 0.323 (d_bf 0.087); none is a clone;
- fill warning, mode share 0.91 (native zero-count sparsity).

## Pins and validation

- `discover.sh` (metadata only) regenerates `scripts/raw_tiffs.tsv` from
  File List.json with `combplex_mibi.py make-pins`.
- `download.sh` does the following:
  - fetches the study record and File List.json, retrying until they are
    non-empty and valid. The first File List fetch has been seen to return
    0 bytes.
  - checks the licence attribute, the Raw/ counts (390 entries, 386 uniform,
    4 odd dsDNA.tif, 329 single-antibody of which 7 are the duplicate FOV) and
    that the selection equals the pin table.
  - fetches the 322 TIFFs in batches of 20 through one curl invocation each.
    The EBI proxy refuses about half of new CONNECTs with 503 or curl exit 56,
    and connection reuse avoids most of those refusals.
  - uses `--retry 10 --retry-all-errors`, `--speed-limit 1024 --speed-time 120`
    (stall-bounded, no `--max-time`), `-C -` resume and up to 12 passes.
  - validates every file (size, IFD, SHA-256 pin when present, degeneracy)
    before moving it into place, and writes `source_inventory.json`.
- **SHA-256 pins.** All 322 are pinned in `scripts/raw_tiffs.tsv`. 13 were
  recorded from author-phase probe downloads (and matched); the other 309 were
  recorded from the first verified autocollect download (2026-12-23) with
  `python3 scripts/combplex_mibi.py pin-sha --download-dir .data/downloads/<id>`.
  Download, build and verify enforce them, and build refuses unpinned files.
- `verify.sh` does the following:
  - re-unpacks every strip with `struct` (`<1048576H`) and byte-compares each
    sample;
  - recomputes per-sample statistics, the index and `ingest_stats.json`;
  - rejects degenerate or duplicate samples and any value over 255;
  - checks that the sample directory matches the index and that the manifest
    `sample_count` and `total_size_bytes` hold.

## Caveats

- **Raw, uncleaned counts.** The Raw images carry instrument noise and
  background that the CombPlex Clean step removes. That is the intended
  material.
- **Channel mix.** All samples are one measurement (per-pixel ion counts of
  one antibody mass channel, same instrument, same FOV geometry and export).
  Density differs by marker: dsDNA is densest and Ki67 and p53 are sparsest.
  Like stains in a fluorescence family, this is natural variation within one
  regime. p53 has only 4 images.
- **Same tissue imaged repeatedly.** FOV names show repeated imaging of the
  same tissue cores across slides (for example `Slide_174_B427_N`,
  `Slide_175_B427_N` and `Slide_196_B427_top`). They are distinct
  acquisitions with distinct payloads, not duplicates.
- **Domain.** The material is spatial proteomics of tissue. The specimens are
  de-identified human cancer tissue, and the samples contain counts only.
