# WASS Black Sea stereo wave rig left-camera frames uint8 development

## Outcome

Accepted `ifremer_wass_black_sea_stereo_wave_frames_u8`: raw 8-bit grayscale left-camera frames from the WASS (Waves Acquisition Stereo System) stereo rig. The rig sits on the Marine Hydrophysical Institute research platform off Katsiveli, Black Sea, 11 m above the sea, and looks obliquely down at the wind-wave surface.

This is new content in a modality the corpus already has (8-bit natural camera imagery: CIFAR-10, Met paintings, chest X-ray PNGs, meltpool and brightfield cameras). It is not a new modality. The source, Ifremer's data-dataref stereo archive, has not been used before. The scene content is oblique sea-surface radiance with horizon glare, sun glint and whitecaps. Strict v2 measured it as distinct from every wired family.

## Source and rights

- Catalogue: Ifremer Sextant record af599f42-2770-4d6d-8209-13f40e2c292f, *A Data Set of Sea Surface Stereo Images to Resolve Space-Time Wave Fields* (doi:10.12770/af599f42-2770-4d6d-8209-13f40e2c292f)
- Data paper: Guimarães et al. 2020, *Scientific Data* 7:145 (doi:10.1038/s41597-020-0492-9)
- Distribution: https://data-dataref.ifremer.fr/stereo/BS_2011/ and BS_2013/, anonymous HTTPS
- License: CC BY 4.0

The Sextant ISO 19115-3 record carries `useLimitation` with an anchor to https://creativecommons.org/licenses/by/4.0/ and the text "CC-BY (Creative Commons - Attribution)". It has the same `otherConstraints` and lists https://data-dataref.ifremer.fr/stereo/ as its download link. `download.sh` re-fetches the record and checks these strings on every run.

The data paper names this Sextant DOI as the archive and lists seven Black Sea records (BS 01-04 in 2011, BS 05-07 in 2013). It also states that `NNNNNN_01.tif` in each `input/` folder are the left-camera images.

## Shape and conversion

Each natural record is one left-camera frame `NNNNNN_01.tif`: a classic little-endian baseline TIFF, 2456x2058, BitsPerSample 8, uncompressed, MinIsBlack, with a single IFD at offset 5,054,456. The two campaigns differ only in the container:

- BS_2011: written by "JAI Vision Library", 159 strips of 13 rows, file size 5,055,949 bytes.
- BS_2013: written by "diacam-server", 103 strips of 20 rows, file size 5,055,496 bytes.

The strips are concatenated in StripOffsets order and written unchanged as row-major uint8 [2058, 2456]. There is no rescaling, cropping or distortion correction. Saturated 255 sky and glint pixels are native and kept in place.

Selection is content-blind. For each of the 7 BS records, the frames at positions `k*floor(N/16)`, k = 0..15, of the sorted left-frame list are pinned in `frames.tsv` (URL, size, ETag). `sha256.tsv` pins all 112 source SHA-256 values. Within a record, consecutive picks are about 45-112 s apart.

Not collected:
- the right camera (a symmetric sibling)
- the AA, YS and LJ rigs (other cameras or layouts)
- the config/ and nc/ products

## Accepted output

- Records: 7 (BS_2011 4, BS_2013 3), 16 frames each
- Primary samples: 112
- Primary values: 566,098,176 (uint8, 566,098,176 bytes)
- Sample size: 5,054,448 values each, shape [2058, 2456]
- Downloaded bytes: 566,244,544 (64 x 5,055,949 + 48 x 5,055,496)
- Per-frame statistics:
  - distinct values 219-239
  - minimum 17-37, maximum 255
  - mean 79.5-133.4, standard deviation 41.4-79.1
  - largest single-value share 0.1876 (value 255)
- Aggregate SHA-256 of the samples in index order: `71eadd04836c19c2619503b012f99ba2efc3bdab51681d5879cf5a863f96c57d`
- Strict v2: OK
  - best depth-3 ratio 2.02 (`zl.delta_int`), production gap -0.09%
  - nearest family `nihcc_chestxray14_frontal_radiograph_png_u8`: fdist 0.155, d_bf 0.24, c_top3 0.23
  - no redundant, sibling, fill or interleave flags

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`, re-run by the judge: passed (`verify ok samples=112 records=7 total_bytes=566098176`).
  - It rebuilds each frame with separate row-wise code and byte-compares every sample.
  - It also checks the SHA-256 pins, index fields, degeneracy rule, duplicates and manifest totals.
- Driver logs: the download log shows `license ok`, `frames present=112` and `inventory ok frames=112 pinned_sha256=112`. `build.sh` uses only local files.
- Selection: `frames.tsv` matches `k*floor(N/16)` exactly for all 7 records. All 112 URLs are `_01.tif` with the pinned per-campaign sizes.
- Conversion: the judge decoded BS_2011 009436 and BS_2013 014600 with their own struct code and got a byte-exact match.
  - Strips are contiguous from offset 8 to the IFD.
  - The bytes after the IFD are only the strip tables, resolution values and Software string.
- Bytes:
  - All 256 codes are in use, and odd values make up about 50% of pixels, so there is no widening.
  - There is no embedded metadata in the first pixels.
  - Row profiles go from bright horizon and sky at the top to darker sea at the bottom.
  - Between consecutive picks, the mean absolute difference is 9.2-26.7 DN and at most 19% of pixels are equal.
  - The only pixels static across all 16 frames of a record are saturated 255 sky (0.4-7.7%).
  - A downscaled thumbnail grid confirms oblique wind-sea scenes with whitecaps, a fixed wave pole in 2011, and vignetted housing corners. No people appear.
- Rights: the judge read the CC BY 4.0 constraint and the download link in the fetched Sextant XML, and checked the data paper (PMC7228941) for record membership and the left-camera naming.
- Novelty:
  - URL check: the host appears only in this staging recipe.
  - Distinctive terms: no other matches.
  - Breadth keys: 0/0/0.
  - `novelty.py --url` crashes on two malformed URLs already in the corpus (an exomol template string and a regex literal). The judge ran it through a /tmp wrapper; the tool itself needs a fix.
- Homogeneity: one camera, site, sensor lattice and DN quantity. The 2013 wide-angle lenses and different acquisition software change the field of view and strip layout only.
