# EMPIAR-10972 cryo soft-X-ray tomogram sections (U2OS, Diamond B24), int8

Whole 946x946 XY sections of reconstructed cryo soft-X-ray tomograms (cryo-SXT,
full-field transmission X-ray microscope at Diamond Light Source beamline B24,
water window, about 500 eV, 10 nm voxels) of vitrified U2OS cells, from EMPIAR-10972
(Nahas, Connor, Scherer, Kaminski, Harkiolaki, Crump, Graham; CC0 per the
EMPIAR FAQ). The tomograms are IMOD MRC mode 0 files with imodFlags bit 0 set,
i.e. native signed 8-bit voxels. These are kept as `int8`.

- One series, `u2os_cryosxt_xy_slice_i8`: 120 samples of 894,916 int8 values
  (107,389,920 bytes), 30 sections from each of 4 tomograms.
- One sample is one complete XY section (y outer, x inner, as stored). A whole
  tomogram (338-544 MB) would be the natural record but is far too large, so
  sections are taken, as in `bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8`.
  Sections are never tiled or cropped.

## Which files qualify

The entry has 14 `.rec` volumes. The headers (1 KB range GETs, `discover.sh`)
show:

| Folder / file | Header | Used |
|---|---|---|
| early_stage_hsv_u2os / B1F.FOV3 | mode 0, 946x946x432, IMOD flags 9 | yes (`b1f`) |
| early_stage_hsv_u2os / D3A.FOV1 | mode 0, 946x946x500, flags 9 | yes (`d3a`) |
| uninfected_u2os / A4B.FOV5 | mode 0, 946x946x378, flags 9 | yes (`a4b`) |
| contour_supplementary_figure/U2OS / D5C.FOV1 | mode 0, 946x946x608, flags 9 | yes (`d5c`) |
| hsv_perinuclear (HFF-hTERT) / D3F | mode 0, 946x946x748 | no: near-flat |
| hsv_cell_surface (HFF-hTERT) / E3C | mode 0, 946x946x532 | no: near-flat |
| hsv_cytoplasmic (HFF-hTERT) / E4D | mode 0, 946x946x468 | no: near-flat |
| hsv_nuclear_capsids (HFF-hTERT) / D4F | mode 0, 946x946x456 | no: near-flat |
| late_stage_hsv_u2os / E5D, E2E | big-endian TIFF (`MM\0*`), not MRC | no |
| uninfected_u2os / F5A | mode 1 (int16) | no |
| contour HFF-hTERT E1C, Vero B3D | mode 1 (int16) | no |
| contour HaCaT E5A | mode 2 (float32), 2.5 GB | no |

The four HFF-hTERT mode-0 volumes were probed along z like the others. No probed
section reaches sd 4: the probe sd is 0.84-3.16, and the modal value covers 25-50%
of the probed voxels. Their 8-bit scaling squeezes the cell into a handful of values around the
ice mode, so they would contribute near-constant background, a different and
degenerate regime. They are excluded rather than padded in. The D3F profile was
only half-probed (31 of 62 sections) because of server errors. Its maximum sd
was 1.81.

## Section selection (cell window, not "central 50%")

The cell does not sit in the middle of z. `discover.sh` probes every 12th
section (z = 6, 18, ...) of each used tomogram with one multipart range request
for 32 strided rows (rows 15, 45, ..., 945), and records the signed mean, sd,
distinct count and modal fraction in `scripts/z_profiles.tsv`. The selection
rule (`cryosxt.py select`, re-run by build and verify against
`scripts/slices.tsv`) is:

- A probed section qualifies when its sd is at least
  `max(4, sd_min + (sd_max - sd_min) / 4)` of that tomogram's profile and its
  modal fraction is at most 0.12.
- The window is the contiguous run of qualifying sections around the
  highest-sd qualifying section.
- 30 sections are taken evenly across the window, endpoints included.

| Tomogram | Window z | Probe sd threshold | Spacing |
|---|---|---|---|
| b1f | 138..306 | 10.81 | ~5.8 sections |
| d3a | 150..426 | 10.11 | ~9.5 |
| a4b | 78..234 | 5.67 | ~5.4 |
| d5c | 126..438 | 4.00 | ~10.8 |

Every emitted full section must also pass the degeneracy rule in build and
verify:
- sd >= 4
- the modal value covers less than 15% of voxels
- at least 64 distinct values
- unique payload
- constant rows or columns only as leading or trailing border runs of at most
  48 lines per axis, and none in the interior

Five full edge or mid sections fetched while authoring had 2-11 constant
rows at the top or bottom y border, filled with the modal value. That is
probably the fill written by the IMOD alignment transform. These rows are kept.

## Integrity

- `scripts/tomograms.tsv` pins the path, total size, nz and header SHA-256 of
  each tomogram. `download.sh` re-checks the header fields: mode 0, IMOD stamp,
  signed flag, 946x946, nsymbt 0, dmin/dmax -128/127, and the TILT history label.
  It also checks that the Content-Range total equals the pinned size.
- Each section is one range GET. It must answer 206 with exactly 894,916 bytes.
  `--max-filesize` aborts a 200 whole-file answer.
- `ftp.ebi.ac.uk` produces bursts of 503 and 502 errors and truncated transfers.
  Every request uses curl retries plus an outer loop of up to 20 attempts with
  back-off. Requests are serial.
- `download.sh` writes the SHA-256 of every section to
  `downloads/<id>/slice_sha256.tsv`. The pins in `scripts/slices.tsv` (column
  `sha256`) are filled once from the first verified download with
  `python3 scripts/cryosxt.py record-sha $DATA_DIR/downloads/<id> > scripts/slices.tsv`.
  After that, download, build and verify enforce them. Build and verify refuse
  unpinned sections.

## Scripts

- `discover.sh`: metadata-only header listing and z-profile probes (about 1 MB
  per tomogram). This is how `tomograms.tsv` and `z_profiles.tsv` were made.
- `download.sh`: fetches the entry JSON, the FAQ (CC0 sentence check), the 4
  headers and the 120 sections (about 107.4 MB).
- `build.sh`: copies each section unmodified to
  `samples/<id>/u2os_cryosxt_xy_slice_i8/<key>_z<zzzz>_h946_w946_i8.bin` and
  writes `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh`: independent signed-array recomputation of all statistics,
  a byte comparison with the fetched sections, and checks of the index,
  directory, build stats and manifest totals.

## Caveats

- Only 4 independent tomograms qualify, all of the U2OS line. That is still
  more volumes than the single-volume XNH precedent.
- Sections within one tomogram are 54-108 nm apart. SXT axial resolution is
  coarser than that, so neighbouring sections are correlated but not identical.
- Each tomogram has its own 8-bit density scaling: modal value 30-77 across sections, sd 4.8-18.2 (D5C lowest at 4.8-8.5, D3A highest at 10.1-18.2).
  This is the same reconstruction chain and lattice with per-volume contrast,
  like per-image detector gain.
