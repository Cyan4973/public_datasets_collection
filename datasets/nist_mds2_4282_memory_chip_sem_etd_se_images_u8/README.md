# NIST mds2-4282 memory-chip SEM images: ETD secondary-electron grey levels, uint8

Source: NIST Public Data Repository record
[mds2-4282](https://data.nist.gov/od/id/mds2-4282) v1.0.0,
"Multi-Resolution Spatially Sparse Image Collection of Memory Chip"
(Lau, Bajcsy, Kheyrkhah, Simon, Katz; NIST CHIPS Metrology Program;
DOI 10.18434/mds2-4282).

## Material

Four fragments of a wafer of non-volatile memory devices were imaged on
2023-06-20 with **one FEI Quanta 200 FEG environmental SEM** (System Type
`Quanta FEG`, chamber `XL30SB`, xT 4.1.15) operated in **high vacuum**, using
the **Everhart-Thornley detector** (ETD, Custom mode, Mix 100, grid +250 V:
secondary-electron collection). It is a single-beam SEM, not a dual-beam
FIB-SEM. The release README says: "All images were acquired with an FEI
Quanta 200 environmental scanning electron microscope, using an
Everhart-Thornley secondary electron detector."

Each fragment ("sample N" folder) was imaged as a **zoom series** for
multi-resolution registration: overview frames at about 3.4 um per pixel
(whole fragment), then successively finer frames down to **0.565 nm per
pixel** (sample 2/018). There are 62 frames in total: 19 + 17 + 13 + 13.
Folder sample 2 has no 008.

The per-file FEI INI and the NexusLIMS JSON give these acquisition parameters
for all 62 frames (probed on every JSON during authoring):

| parameter | value |
|---|---|
| HV / spot / dwell | 30 kV / 3 / 10 us, single frame (Integrate 1, Average 0) |
| detector | ETD, contrast 65.8973, brightness 43.0319 (the same on every frame) |
| digital processing | DigitalContrast 1, DigitalBrightness 0, DigitalGamma 1, PostProcessing None |
| image | ResolutionX/Y 2048/1768, DatabarHeight 119 |
| varies | pixel size (0.565 nm to 3.418 um), stage X/Y, working distance 9.87-10.11 mm, scan rotation (270, 306.5, 256.5, 284.2 deg) |

The screener expected brightness, contrast and dwell time to vary per frame.
They do not; only magnification and position change. So this is one detector
grey scale observed across a 6,000x zoom range. No frame is dropped or split.
Frames that share a pixel size have distinct stage positions; 3/006 and 3/007
share a position but differ in scan rotation (270 vs 306.5 deg). Build and
verify reject byte-identical payloads.

The content is SE topographic contrast of a patterned IC surface: cell arrays,
interconnect lines, pads, die edges and debris, with edge brightening. On
low-magnification frames the structure compresses well. On the highest zooms
(nm pixels) shot noise dominates: on probed rows 800..1099 of 1/009, 2/018 and
4/006, H0 is about 6.1-6.4 bits, xz about 1.4x and zlib about 1.25x.

## Sample

One sample per TIFF, i.e. one complete SEM image frame:

- The TIFF is 2048 x 1887 RGB, uncompressed, one row per strip. Rows
  0..1767 (INI `ResolutionY=1768`) are the scanned image. Rows 1768..1886 are
  the 119-row FEI databar (`[PrivateFei] DatabarHeight=119`: HV, mag, HFW,
  detector, WD, spot and micron bar drawn as white text on black), which is
  not emitted.
- The grey detector signal is replicated in R, G and B. Coloured overlay
  pixels break the replication. Only **R** is emitted, unaltered, including at
  overlay pixels. G and B are redundant and not emitted. The per-frame R==G==B
  fraction is recorded in the index (`rgb_equal_fraction`), and build and
  verify fail if it drops below 0.95.
- Overlay pixels burned in by xT, from a full scan of all 62 built frames:
  - **54 frames:** a 1-pixel pure-green (0,255,0) rectangle runs along the
    image border (rows 0 and 1767, columns 0 and 2047; 7,628 pixels). A
    black (0,0,0) line lies just inside it at row 1. In R, rows 0, 1 and 1767
    and columns 0 and 2047 therefore read 0. R==G==B holds for 0.997893 of
    pixels.
  - **2 frames (1/011, 1/012):** the same rectangle, shifted vertically by
    one or two rows. On these frames rows 1765-1766 or rows 1-2 are the
    constant 0 rows.
  - **5 frames (1/018, 2/001, 2/003, 4/001, 4/007):** no rectangle, only a
    16-pixel yellow (255,255,0) marker at the left image edge (row 260,
    columns 0..15 on 4/001). R==G==B holds for 0.999996 of pixels.
  - **1 frame (2/010):** no rectangle, only a 16-pixel pure-green
    (0,255,0) marker.

  These overlays are part of the stored image. They are kept as stored, not
  masked or cropped. In R they show up as a frame of zeros (about 0.3% of
  values). A previous version of this README called row 1767 a "scan-end
  line"; it is actually the outline overlay.
- Output: `samples/<id>/etd_se_grey_r_u8/sample<N>_<NNN>.u8`, raw uint8
  row-major [1768][2048], 3,620,864 values. In total, 62 samples and
  224,493,568 bytes.

Index rows also carry the INI acquisition parameters (pixel width/height,
HFW, dwell, ETD contrast/brightness, spot, WD, scan rotation, timestamp),
statistics, the sample sha256 and the source sha256.

## Scripts

- `download.sh`: fetches the README (sha256 pinned; license and instrument
  text asserted), then for each of the 62 images the `.tif.sha256` companion
  (must equal the RMM-pinned hash), the `.tif.json` metadata (size and sha256
  pinned), and the TIFF itself (`curl -C -` into `.part`). The TIFF is checked
  by `scripts/check_tiff.py`: pinned size, sha256, TIFF layout and INI
  assertions. ETD only: any other detector is fatal. Total about 720.3 MB.
- `build.sh`: runs `scripts/selftest.py` (a synthetic FEI TIFF with the exact
  layout, including reject cases), then `scripts/build.py`, which walks the
  strips one by one.
- `verify.sh`: `scripts/verify.py` uses its own IFD read, requires contiguous
  strips, slices the R plane of the pixel block in one step and compares it
  with each sample. It cross-checks the JSON metadata (ETD, `(2048, 1768)`,
  DatabarHeight 119, 30 kV, high vacuum, pixel width, ETD settings),
  recomputes statistics and the grey fraction, checks the degenerate-content
  policy, duplicates, floors, the 1 GB cap and the manifest scope.

## License

The RMM record carries `license = https://www.nist.gov/open/license`
(17 U.S.C. §105, US Government work by NIST staff). The release README
says: "This data is publicly available according to the NIST statements of
copyright, fair use and licensing". Cite DOI 10.18434/mds2-4282.

## Novelty

`novelty.py --terms mds2-4282 'memory chip' 'secondary electron' Quanta`
finds no match in recipes, the registry or downstream. The only term hits are
unrelated: "quanta" in 3DBAG and in EMPIAR-10994, and MESSENGER FIPS
"secondary electron". Existing SEM families are backscattered-electron
block-face or FIB-SEM imaging of resin-embedded biological tissue
(empiar_13192 u8, empiar_10994 u16, openorganelle u16). Secondary-electron
topographic imaging of a patterned semiconductor device is not in the corpus.
Whether the bytes are distinct enough is for the Strict v2 gate to decide.

Strict v2 (`zlsim.py gate`, build phase) gives verdict **OK**: no redundant
series and no sibling clones. Own best ratio 1.528 (top op
`zl.range_pack`). The nearest neighbour is `empiar_13192_sbfsem_vessel_slices_u8`
(SBF-SEM BSE tissue): fdist 0.143, but its best ratio is 1.227 (d_bf 0.22),
so the two compress differently. Next come THEMIS IR mosaic u8 (fdist 0.153,
d_bf 0.007) and MXene micro-CT u8 (fdist 0.154).
