# WASS Black Sea stereo wave rig — raw left-camera frames (uint8)

Raw 8-bit grayscale frames from the left camera of the WASS (Waves Acquisition
Stereo System) stereo rig on the Marine Hydrophysical Institute research
platform off Katsiveli, Black Sea (44.39°N, 33.98°E). The rig uses two
synchronized BM-500GE JAI 5 Mpx cameras, 11 m above the sea, looking obliquely
down at the wind-wave surface. These are the input images of the WASS 3-D
wave-field reconstruction, published as the Ifremer Sextant data set *A Data
Set of Sea Surface Stereo Images to Resolve Space-Time Wave Fields*
(doi:10.12770/af599f42-2770-4d6d-8209-13f40e2c292f) and described in
Guimarães et al. 2020, *Scientific Data* 7:145 (doi:10.1038/s41597-020-0492-9).

License: CC BY 4.0 (Sextant ISO record `resourceConstraints`, re-checked by
`download.sh` on every run). Cite the data paper and the Sextant DOI.

## Scope

| campaign | record | left frames N | step floor(N/16) | lens |
|---|---|---|---|---|
| BS_2011 | 2011-10-01_16-18-00_15Hz | 10,829 | 676 | 5 mm |
| BS_2011 | 2011-10-04_11-38-00_12Hz | 14,376 | 898 | 5 mm |
| BS_2011 | 2011-10-04_13-07-00_12Hz | 21,575 | 1,348 | 5 mm |
| BS_2011 | 2011-10-04_15-30-00_12Hz | 21,576 | 1,348 | 5 mm |
| BS_2013 | 2013-09-22_13-00-01_10Hz | 17,981 | 1,123 | wide-angle |
| BS_2013 | 2013-09-25_12-15-01_12Hz | 21,578 | 1,348 | wide-angle |
| BS_2013 | 2013-09-30_10-20-01_12Hz | 21,578 | 1,348 | wide-angle |

The recipe takes 16 frames per record, at positions `k*floor(N/16)` (k = 0..15)
in the sorted list of `NNNNNN_01.tif` names, so consecutive picks are about
45-112 s apart. That gives 112 samples, each a complete `[2058, 2456]` uint8
frame of 5,054,448 bytes, for 566,098,176 bytes in total. The selection is
content-blind and pinned in `frames.tsv` (URL, size, Apache ETag, Last-Modified);
the SHA-256 of every source TIFF is pinned in `sha256.tsv` and checked in
download, build and verify.
`discover.sh` documents how `frames.tsv` was resolved from the 4-9 MB
directory listings. `download.sh` never re-lists the directories.

Excluded:
- the right camera (`_02`), which is a symmetric sibling of the left one;
- the Acqua Alta (AA), Yellow Sea (YS) and La Jolla (LJ) records, which use
  other rigs, resolutions or file layouts;
- the `config/` calibration files and the `nc/` reconstructions.

## Decode

Each frame is a classic little-endian baseline TIFF. The IFD sits at offset
5,054,456, at the file tail, and the file is uncompressed 8-bit MinIsBlack
with one sample per pixel. The two campaigns differ only in their container
details. Both are pinned and re-checked for every frame:

- BS_2011: written by "JAI Vision Library", RowsPerStrip 13 (159 strips),
  file size 5,055,949 bytes;
- BS_2013: written by "diacam-server", RowsPerStrip 20 (103 strips),
  file size 5,055,496 bytes.

(The candidate card listed 5,055,496 bytes for both campaigns. The BS_2011
files are 453 bytes longer because of their longer strip tables.)

`scripts/wass_tiff.py` concatenates the strips listed in
StripOffsets/StripByteCounts. It does not assume the data is contiguous from
offset 8, even though it is in these files. `scripts/verify_frames.py`
rebuilds every frame independently, row by row (row r lives in strip
r // RowsPerStrip), and byte-compares the result with the samples.
`scripts/selftest.py` checks both decoders on synthetic TIFFs: shuffled
non-contiguous strips, byte-exact replicas of both campaign layouts, and
negative cases.

Saturated sky, horizon and glint pixels (255) are native and kept in place.
In the probes 2.5-7.3% of pixels were 255, with 234-237 distinct values per
frame. Degenerate frames are fatal: fewer than 32 distinct values, one value
covering more than 80% of the pixels, or a range under 32. Duplicate payloads
are also fatal.

## Run

```bash
bash staging/ifremer_wass_black_sea_stereo_wave_frames_u8/download.sh   # ~566 MB
bash staging/ifremer_wass_black_sea_stereo_wave_frames_u8/build.sh
bash staging/ifremer_wass_black_sea_stereo_wave_frames_u8/verify.sh
```

Logs: `.data/logs/ifremer_wass_black_sea_stereo_wave_frames_u8/`.

## Breadth

An early Strict v2 gate on 3 author-time probe frames (two BS_2011, one
BS_2013) returned `OK`: no clones. The nearest family was
`nihcc_chestxray14_frontal_radiograph_png_u8` (fdist 0.154, d_bf 0.22, c_top3
0.22), followed by Met paintings (fdist 0.160). The best depth-3 ratio was
about 2.06, with `zl.delta_int` as the top operation.

Strict v2 on the realized 112-frame build (2026-12-23) also returned `OK`:
best depth-3 ratio 2.02 (`zl.delta_int`), production gap -0.09%, mode share
0.17. The nearest families were the chest X-ray PNGs (fdist 0.155, d_bf 0.24,
c_top3 0.23) and the Met paintings (fdist 0.174, d_bf 0.16). The closest
compression behaviour came from the Remoscope brightfield frames (d_bf 0.02,
c_top3 0.02), but their features are far (fdist 0.30). No family meets all
four clone conditions.
