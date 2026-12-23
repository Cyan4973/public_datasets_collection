# S-BIAD1085 Becker & Hickl TCSPC FLIM decay-histogram counts uint8 development

## Outcome

Accepted `bia_sbiad1085_bh_spc_flim_decay_histogram_counts_u8`. Each sample is one complete raw TCSPC FLIM photon-count cube: 512 × 512 pixels × 256 micro-time bins. The cubes are two-photon NAD(P)H autofluorescence of *Drosophila melanogaster* sperm in vivo, inside intact male seminal vesicles and female seminal receptacles. They were acquired with Becker & Hickl SPC-160 modules and deposited as BioImage Archive S-BIAD1085.

This family is distinct from the accepted FLIM/TCSPC recipes:
- `bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16` holds per-photon arrival times (a list of microtimes).
- `bia_sbiad2418_falcon_flim_lifetime_u16` and the downstream `falcon_flim_fast_lifetime_u16` hold fitted lifetime planes.

This recipe holds the binned per-pixel decay histograms themselves, a quantity absent at every width locally and downstream. Novelty kind: `new_quantity`, within the known FLIM modality.

## Source and rights

- Source: EMBL-EBI BioImage Archive S-BIAD1085, DOI 10.6019/S-BIAD1085, released 2024-06-25. Authors: Wetzker, Froschauer, Massino, Reinhardt (TU Dresden); upload supported by NFDI4BIOIMAGE.
- License: CC BY 4.0. The study section attribute `License = CC BY 4.0` links https://creativecommons.org/licenses/by/4.0/legalcode. `download.sh` re-validates accession, DOI and license on every run.
- File list: `Files/submission-file.json`, 1,049 entries, SHA-256 `86653e2c796b22388c78c237303f3dcd4dbe75bdb836a3ef0ec21eb4a2baf5a9`. It must list 311 in-vivo NADH raw `.sdt` files, plus every selected file with its pinned size and attributes.
- Payload download: for each of the 14 selected files, only the byte prefix `[0, block0_end)`. That covers the header, info, setup, measurement descriptions and the data block 0 PKZIP member, 275,589,687 bytes in total (276,398,419 including metadata). The whole files total 449,699,427 bytes.
- Transfer checks: chunks are fetched with HTTP 206, an exact Content-Range and a check against zero-filled bodies.
- Prefix pins: per-file `block0_end`, PK payload offset, compressed size, CRC32 and the prefix SHA-256 are pinned in `scripts/selection.tsv`.

## Shape and conversion

Population and selection:
- Population: low-magnification in-vivo NADH raw `.sdt` files, 166 of 311.
- `discover.sh` probed a 64 KiB header from each and kept the 154 that share every `#SP` setup key: SP_MODE 13, ADC 256, 512×512, TAC range 5.0033574e-08 s, TAC gain 4, SP_COL_T 2, 2 data blocks of 134,217,728 bytes, block type 0x1069 (zipped), and module 0 = SPC-160 in mode 13.
- Rejected: `nadh_sdt_a101` (the upstream file starts with zeros), 3 files with 4 blocks, and 8 files with SP_COL_T 15.
- 14 files are taken evenly spaced over the 154 at index `(2i+1)*154//28`.

Per file, the conversion is:
1. Parse the `.sdt` header and the block-0 header.
2. Raw-inflate the PK member `data_block` to exactly 134,217,728 bytes and check its CRC32.
3. Read 67,108,864 little-endian uint16 counts in stored order (pixel-major, micro-time bin fastest).
4. Assert that every high byte is zero, then write the low bytes.

A file with any count above 255 would be dropped whole, never clipped. A constant cube, or one with zero share above 0.995, would also be dropped. None were.

Data block 1 comes from the second SPC-160 module, a sibling detector channel whose counts reach 569. It is excluded and never fetched.

## Accepted output

- Series: `spc160_nadh_decay_histogram_counts_u8` (uint8, little-endian, primary, native_numeric)
- Samples: 14 (12 male seminal vesicles, 2 female seminal receptacles; 14 distinct flies; acquired 2018-05-15 to 2018-06-14)
- Values per sample: 67,108,864 (shape 512 × 512 × 256)
- Primary values and bytes: 939,524,096
- Per-cube maximum: 62-226
- Per-cube zero share: 0.451-0.912 (median about 0.62)
- Photons per cube: 9.0 M-128.6 M
- Decay peak: bin 29 or 30 in every cube
- Strict v2: OK, top op `zl.sparse_num`, best_bf 4.43, gap_pct 3.43, nearest `tr_train:power_laundry` (fdist 0.231, d_bf 1.10); no redundant series, no sibling clones, no interleave warnings.

**Fill warning (zero mode share 0.92).** It is justified from the source:
- 22 of the 256 bins (0-11 and 246-255) lie outside the SPC TAC window (`SP_TAC_LL` 3.92%, `SP_TAC_LH` 95.29%, identical in all files) and are zero in every pixel.
- The remaining zeros are photon-starved tail bins and dark background pixels. This is the native sparsity of per-pixel TCSPC histograms.

## Judge checks

- `gate.py`: PASS, no warnings (14 samples, 939,524,096 bytes, median 67,108,864 values).
- `verify.sh`: run by the judge, exit 0 in 27 s (14 emitted, 0 dropped). It uses an independent parser, a streamed inflate with CRC32, a byte-compare, the drop policy and a decay-shape check.
- Download currency: the download code (`download.sh`, `fetch_helpers.py`, `sdt_layout.py`) is older than the driver download run. Only `selection.tsv` changed afterwards, to pin `range_sha256`. The judge re-ran `fetch_helpers.py sdt` offline on all 14 cached prefixes against the current selection; all pass, and `filelist` passes on the pinned file list.
- Selection reproduced: `discover.py select` on the builder's 166 header probes reproduces `selection.tsv` columns 1-12 exactly (154 conforming, 12 rejected as documented).
- Setup homogeneity: all 97 `#SP` keys are identical across the 154 conforming headers, and across the 14 downloaded prefixes.
- Bytes, layout:
  - Neighbour pixel-total correlations are 0.98-0.996 horizontally and vertically, against -0.59 to 0.01 at x+256, which confirms the pixel-major [y][x][bin] layout.
  - Every cube has its decay rising at bin 26, peaking at bin 29-30 and tailing to bin 245.
  - The brightest pixels show genuine histograms.
- Bytes, no duplication: no duplicated pixels or rows (0-11 identical neighbour histograms out of about 130k pairs; 0 of 511 identical rows). The 512² grid is not a 256² upsample.
- Bytes, README figures: the README per-file max, zero share and photon figures were recomputed and match.
- Rights: the study JSON's `License = CC BY 4.0` attribute and legalcode URL were read directly. No credentials in any script; insect specimens only.
- Novelty: `novelty.py` (URL, terms, type, instrument, archive) finds no S-BIAD1085 recipe and no TCSPC decay-histogram family at any width. It had to be run through a /tmp wrapper, because an unrelated recipe's malformed URL crashes `normalize_url` (a tooling bug to fix separately).
- Volume: 14 is the largest number of 67 MB natural records that fits under the 1 GB cap, and tiling is out of scope. This follows the lossless u16→u8 narrowing precedent of `bia_sbiad873_combplex_mibitof_raw_ion_counts_u8`.

Minor notes, not blocking:
- One deposited `anonym_fly_id` carries a trailing space (`"a17 "`), copied verbatim.
- Re-running `discover.sh` would rewrite `selection.tsv` with unpinned hashes. This is documented in the README.
