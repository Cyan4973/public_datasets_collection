# EMPIAR-10972 cryo soft-X-ray tomogram sections int8 development

## Outcome

Accepted `empiar_10972_b24_cryosxt_tomogram_slices_i8`. The recipe collects whole XY sections of reconstructed cryo soft-X-ray tomograms (cryo-SXT, full-field water-window transmission X-ray microscope at Diamond Light Source beamline B24, 10 nm voxels) of vitrified U2OS cells, from EMPIAR-10972 (Nahas et al.). They are stored as the native signed 8-bit voxels of IMOD MRC mode-0 files.

Novelty is labelled `new_source`. This is the first local recipe from cryo soft-X-ray absorption microscopy of whole cells. However, 8-bit reconstructed X-ray tomogram slices already exist (`bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8`, `zenodo_esrf_mxene_aerogel_microct_slices_u8`), so the card's `new_modality` label was too strong. Strict v2 verdict is OK: the nearest family is `tr_ood:alphaearth_embedding_axis_i8` at fdist 0.2216, d_bf 6.4%, c_top3 9.7%, with best_bf 3.41 and gap_pct -0.39%.

## Source and rights

- Source: EMPIAR-10972, released 2022-03-28. The imageset holds 14 reconstructed 946x946 volumes, 9.9 GB, served anonymously by `ftp.ebi.ac.uk` with HTTP byte ranges.
- Used tomograms are pinned in `scripts/tomograms.tsv` (path, size, nz, header SHA-256):
  - B1F.FOV3, nz 432
  - D3A.FOV1, nz 500
  - A4B.FOV5, nz 378
  - Contour supplementary D5C.FOV1, nz 608
- Licence: CC0 1.0. The EMPIAR FAQ says "All data in EMPIAR is freely and publicly available to the global community under the CC0 license", and the same FAQ says the archive accepts X-ray microscopy data. The entry JSON carries no overriding licence. `download.sh` fails if the FAQ sentence disappears.
- No personal data: the subjects are a cultured cell line. Header labels are validated but never emitted.

## Shape and conversion

A whole tomogram (338–544 MB) would be the natural record but is too large to collect, so one sample is one complete 946x946 XY section (y outer, x inner). Sections are never tiled or cropped.

For section z, `download.sh` range-fetches bytes 1024 + z·894,916 .. +894,915. It requires an HTTP 206 answer with the exact length and checks the SHA-256 pin. `build.sh` writes the bytes unchanged as int8.

Each header must have:
- mode 0, the IMOD stamp and imodFlags bit 0 (signed bytes)
- dimensions 946x946 and the pinned nz
- nsymbt 0 and dmin/dmax -128/127
- the TILT history label
- the pinned header SHA-256
- a Content-Range total equal to the pinned file size

Sections come from a per-tomogram cell window. Every 12th z was probed with 32 strided rows, and the window is the contiguous run around the peak where probe sd ≥ max(4, sd_min + ¼ of the sd range) and modal fraction ≤ 0.12. 30 sections are taken evenly across that window:

| Tomogram | Window z |
|---|---|
| B1F | 138..306 |
| D3A | 150..426 |
| A4B | 78..234 |
| D5C | 126..438 |

Spacing is 54–108 nm.

Every section must also pass a fatal degeneracy rule in both build and verify: sd ≥ 4, modal value < 15%, at least 64 distinct values, constant lines only at the borders, and a unique payload.

Excluded files:
- D3F, E3C, E4D, D4F (HFF-hTERT, mode 0): near-flat.
- E5D, E2E: big-endian TIFF, not MRC.
- F5A, E1C, B3D: mode 1 (int16).
- HaCaT E5A: mode 2 (float32).

## Accepted output

- Series: `u2os_cryosxt_xy_slice_i8`, int8, role primary
- Samples: 120 (30 per tomogram)
- Values per sample: 894,916 (946x946)
- Primary values and bytes: 107,389,920
- Download: about 107.4 MB of range-fetched sections plus 4 KB of headers. Whole volumes are never fetched.
- Global range: -127..127
- Section sd: 4.757–18.153
- Maximum modal fraction: 0.115
- zlib-6 ratio: 0.341–0.614

Per tomogram:

| Tomogram | sd | Modal value | Distinct values |
|---|---|---|---|
| B1F | 10.6–17.0 | 48–52 | 117–248 |
| D3A | 10.1–18.2 | 30–38 | 82–238 |
| A4B | 5.7–12.0 | 61–65 | 84–226 |
| D5C | 4.8–8.5 | 75–77 | 67–162 |

- Output digest: `710244fb67554c939d9322a7cf89d2157e15e0bc54df08c13ccfa42731796e91`

Known caveats:
- Only 4 independent volumes, all one cell line.
- Contrast scaling differs per volume.
- The README and manifest say 2–11 constant border rows; the realized range is 0–15 per section (at most 1.6% of rows, never interior). This is a minor documentation understatement.

## Judge checks

- `gate.py`: PASS, no warnings. `verify.sh`, run by me: success, same digest as the builder.
- Headers: parsed the 4 pinned headers with `struct`. Mode, flags 9, dmin/dmax and the TILT → NEWSTACK densities-scaled → clip flipyz history are all as claimed.
- Signedness: on 18 samples across all four tomograms, the histograms are continuous through 0 while the ±128 extremes are nearly empty, so int8 is the correct reading.
- Near-duplicates: adjacent sections have Pearson correlation 0.79–0.95, 6–15% identical voxels and mean absolute difference 2.2–6.3. All 120 payloads are unique.
- Selection is measured: recomputed the strided-row probe statistics from the downloaded full sections at the 16 selected z on the profile grid; all match `z_profiles.tsv` exactly.
- Exclusions: probed the excluded HFF-hTERT D4F volume myself (rows at z = 150/228/300 have sd 1.3–1.7 and 10–13 distinct values, so near-flat), and E5D begins `MM\0*` (big-endian TIFF). Both confirm the builder's exclusions.
- Rights: confirmed the CC0 sentence in the locally fetched FAQ and the absence of an entry-level licence. No credentials in the scripts, and build and verify make no network calls.
- Novelty: `novelty.py --url` crashes with "Invalid IPv6 URL" for any URL (a tool bug), so I grepped the manifests and registry for EMPIAR-10972 and the world_availability/10972 path instead: no other recipe. `--type`/`--instrument` show 0 matches; `--archive empiar` shows only electron-detector families. Downstream has no 8-bit tomography.
