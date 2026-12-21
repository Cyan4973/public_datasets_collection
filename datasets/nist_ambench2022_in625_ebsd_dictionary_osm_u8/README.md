# AM Bench 2022 IN625 serial-sectioning EBSD: EMsoft orientation similarity map (uint8)

One 750 x 750 uint8 raster per serial section. Each pixel holds the
**orientation similarity map (OSM)** that EMsoft 5.0 computes during
dictionary indexing and writes into the BC column of its CHANNEL5 `.ctf`
export. The source is the AM Bench 2022 laser-powder-bed-fusion **IN625**
serial-sectioning stack `LEROY_0113` (NIST record
[mds2-2765](https://doi.org/10.18434/mds2-2765)). The recipe takes every 10th
section, N = 96, 106, ..., 596: 51 sections, 28,687,500 values, 28.7 MB.

## Source

- RMM record `ark:/88434/mds2-2765`, version 1.1.1, DOI 10.18434/mds2-2765.
  License `https://www.nist.gov/open/license`, accessLevel `public`.
  `download.sh` re-checks both on every run.
- Files: `Serial Sectioning/Section Data/EBSD_Indexed Sections/LEROY_0113_EBSD_1_Section_<N>_DI_REFINED_masked.ctf`,
  31.8 MB of text each. `sections.tsv` pins each file's size and sha256,
  copied from the record's `components[].checksum`. The download URL is the
  record's own `downloadURL`, with the path separators percent-encoded. It
  302-redirects to `nist-oar-cache.s3.amazonaws.com`.
- Header: the banner is `EMsoft v. 5_0_20220217_; BANDS=pattern index, MAD=CI, BC=OSM, BS=IQ`.
  The author is Edwin Schwalbach, `JobMode Grid`, `XCells=YCells=750`,
  `XStep=YStep=1.0000`, and there is one phase, Ni in space group 225.
- Section spacing: README_2765.txt gives a mean section thickness of 1.8 um,
  so the sampled sections are about 18 um apart. They span about 900 um of
  depth, and the region of interest extends from a 2.5 mm leg into the build
  plate.
- Not used: the `Section Data - Warped and Registered` copies (re-gridded
  after warping and registration), the raw Kikuchi HDF5 patterns, the
  BSE/optical images and the DREAM.3D reconstructions.

## What OSM is

During dictionary indexing, EMsoft keeps the top-k best-matching simulated
patterns for each pixel. OSM is the average number of those top-k entries
that also appear in the top-k lists of the neighbouring pixels (Marquardt et
al., 2017). The `.ctf` export stores it as an integer from 0 to 255. Grain
interiors form high plateaus (about 200-250). Grain boundaries and badly
indexed regions are low (0-40). The values fall on a sparse quantized
lattice: 0, 3, 6, 10, 13, 16, ..., with about 110-125 distinct codes per
section. This is a dictionary-indexing reliability field, not Oxford Hough
band contrast, even though the CHANNEL5 column is named BC.

## Conversion

`scripts/build_osm.py` streams each file and skips the header through the
column line `Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS`. It then
requires exactly 562,500 rows of 11 tab fields in row-major order. EMsoft's
X/Y labels are off by one: row 0 is labelled (0, 0), and row k >= 1 is
labelled ((k-1) mod 750 + 1, (k-1) div 750). The script requires exactly that
sequence, as the IN718 sibling recipe does. BC must be a canonical decimal
integer from 0 to 255, and is written unchanged as one byte per pixel in file
row order: `samples/<id>/ebsd_osm_u8/section_<NNN>.bin`.

Missing values: none. Pixels with `Error = -3` sit outside EMsoft's quality
mask. They keep their published OSM value, which is usually low. Each
section's masked share is recorded in the index. Realized at build:
- Sections 96-266: 0.02-0.04% masked.
- From section 276 the share climbs (2.7% at 276, 8.1% at 286, 19.1% at
  296) to 24-28.5% for sections 306-596. The mean over the 51 sections is
  16.3%.
- In the late sections the masked pixels form a nearly fully masked band
  along the top edge (first ~75-100 rows) and the left edge (first
  ~75-110 columns). About 10-15% of interior pixels are also masked, in
  scattered spots. This fits the specimen edge or a poor-pattern edge
  region entering the field of view.
- Masked pixels average OSM ~19-21 in those sections, against ~180 for
  unmasked pixels. They stay in the rasters as the published values, so
  late sections have a large low-OSM region. No single value dominates any
  section: the top value is code 236 at up to 8.2% in early
  sections, and code 13-19 at 3.2-4.0% in late ones.

## Checks

- `download.sh` re-checks the record (id, DOI, title, license, access, and
  each pinned file's size, sha256 and downloadURL). Each file must then match
  its size and sha256 and pass `scripts/check_ctf_header.py`: banner,
  header, column line, and the (0,0) and (749,749) corner rows.
- `verify.sh` (`scripts/verify_osm.py`) re-hashes the sources and re-parses
  each one with an independent whole-file parser. It byte-compares every
  pixel and checks the index fields. It rejects a sample with fewer than 16
  distinct values, a sample where one value fills 80% or more of the pixels,
  and byte-identical sections. It also checks the manifest totals.

## Scope and size

- Download: 51 files, 1,622,585,112 bytes, plus about 3.8 MB of RMM JSON.
  The `.ctf` files stay under `downloads/` because build and verify re-derive
  from them.
- Output: 51 samples x 562,500 B = 28,687,500 B.

## Novelty and gate notes

- No recipe, registry entry or ledger row uses mds2-2765.
  `novelty.py --terms` finds only unrelated IN625 recipes: thermography u16,
  a meltpool camera u8, and a BJP surface-height f32.
- The nearest EBSD recipe is `nist_ambench2022_in718_ebsd_euler_angles_f32`.
  It uses a different record (mds2-2767, IN718 stack LEROY_0118) and emits
  only the float Euler angles and the dot product, at 32 bits.
  `zenodo_nakhlite_ebsd_band_contrast_slope_u8` is Oxford Hough band contrast
  and band slope from a different instrument and algorithm.
- Early Strict v2 probe (author phase): partial rasters from 8 MB range reads
  of sections 96, 346 and 596 (140,250 px each).
  - OSM: verdict STRONG. The nearest family was
    `statlog_landsat_satellite_u8` at fdist 0.66, and SBF-SEM BSE was at
    0.71. No EBSD family, nakhlite BC/BS or nordif Kikuchi patterns, was
    among the 10 nearest.
  - BS/IQ: not a clone either (nearest Voyager raw DN at fdist 0.28). It is
    still left out: it is narrow (as few as 15 distinct values in early
    sections) and adds little next to OSM.
- Strict v2 on the full built output (51 sections): verdict STRONG, not
  redundant, no sibling clones, no fill or interleave warnings. Best ratio
  1.46 (top op `zl.sparse_num`), mode share 0.079. Nearest families:
  `statlog_landsat_satellite_u8` red band at fdist 0.65, digisonde AU930
  amplitude u8 at 0.67, Boreas sweep intensity u8 at 0.68, ASCAD traces at
  0.70 and SBF-SEM BSE u8 at 0.70. No EBSD family is among the nearest.
- `gate.py`: PASS, no warnings.
