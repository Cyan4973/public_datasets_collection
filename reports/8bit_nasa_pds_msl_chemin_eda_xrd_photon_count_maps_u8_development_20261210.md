# MSL CheMin EDA Co-Kalpha photon-count diffraction maps uint8 development

## Outcome

Accepted `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8` after two repair cycles. The recipe takes energy-filtered 2-D transmission powder X-ray diffraction patterns measured on Mars by the CheMin instrument on the Curiosity rover. Each sample is one CheMin minor frame's onboard counting array of Co-Kalpha photons per CCD pixel, a native uint8 image.

No CheMin material exists locally or downstream at any width. The modality itself is already in the corpus: 8-bit diffraction detector frames (ASTAR SPED, NORDIF EBSD) and sparse 8-bit counting frames (EMPIAR K2). This recipe adds energy-discriminated X-ray powder Debye-Scherrer photon counts, so it is new content in a known modality, not a new modality.

## Source and rights

- Source: NASA PDS Geosciences Node, data set `MSL-M-CHEMIN-2-EDR-V1.0`, volume `mslcmn_0xxx`.
- Enumeration: `index/index.tab` of 2026-10-30 (17,937,660 bytes, MD5 `d816fba2dd03a1bda0e483710b723cef`, 26,535 rows, releases 0001-0043). Volume MD5 manifest `mslcmn_0xxx_261207.md5`.
- Candidates: the 3,309 `CHEMIN_EDA` rows over 319 sols. All 3,309 detached labels passed the strict layout check during discovery.
- Pinned selection: `sources.tsv`, sha256 `5e7f42ba85eb4f6407dbe4f349f6c1731f2b18613facd87bdacbc7d7d4205ae8`. It pins 1,262 products (`.img` + `.lbl`, 450,440,368 bytes), each with its URL, size and volume-manifest MD5.
- Rights: NASA Science Mission Directorate Science Information Policy, which requires that SMD-funded mission data be made publicly available. Access is anonymous HTTPS, and the volume carries no restriction text. CheMin is a NASA Ames/JPL instrument. This is the same `LicenseRef-NASA-PDS` basis as 15 accepted recipes, including `nasa_pds_msl_chemcam_libs_edr_spectra_u16` and `nasa_pds_msl_sam_tls_laser_scans_i16` from the same node and mission.

## Shape and conversion

Each natural record is one EDA product: a 349,500-byte record made of a 300-byte binary housekeeping table followed by the 582 x 600 `MSB_UNSIGNED_INTEGER` 8-bit IMAGE object. The sample is `raw[300:349500]`, copied unchanged and written row-major. Housekeeping fields (TIME, RAW_FRAME_NUMBER, wheel position, frames per major frame) are kept only as auxiliary metadata in `build_summary.json`.

The full population is 1.155 GB of images, above the 1 GB cap. Consecutive minor frames of one night repeat the same ring pattern with independent Poisson noise. The recipe therefore keeps, per sol, 4 products evenly spaced by SCLK, at positions floor((2j+1)n/8), or every product when a sol has 4 or fewer.

The quality and duplicate policy is applied in order, and verify re-derives it independently:

1. Drop a frame with fewer than 1,000 non-zero pixels or fewer than 3 distinct values.
2. Drop a frame whose IMAGE bytes are identical to an earlier kept frame.
3. Drop a frame with the same housekeeping (TIME, RAW_FRAME_NUMBER) acquisition key as an earlier kept frame. This catches re-processed or re-downlinked stored minor frames.
4. Drop a frame whose non-zero-pixel containment with an earlier kept frame is at least 0.6.

ED1, EDS, energy-histogram, film-mode and other product types are never used.

## Accepted output

- Pinned products: 1,262 (441,069,000 `.img` bytes + 9,371,368 `.lbl` bytes)
- Dropped: 26
  - 7 near-empty frames: sols 84, 149, 301 (three frames), 2622 and 4340
  - 1 byte-identical re-downlink (sol 278)
  - 17 acquisition-key duplicates: sol 73, plus every selected frame of sols 591, 1236, 3123 and 3845
  - 1 containment duplicate: sol 278, containment 0.995 with a kept sol-273 frame
- Primary samples: 1,236, one series `chemin_eda_coka_photon_count_map_u8`
- Primary values and bytes: 431,611,200 (349,200 per sample, uint8)
- Sols: 314 of 319, sols 32-4926 (2012-09-08 to 2026-06-15). 298 sols have 4 frames, 13 have 3, 2 have 2 and 1 has 1. The 5 sols without a kept frame are 84, 591, 1236, 3123 and 3845.
- Zero fraction: 0.822 / 0.869 / 0.996 (min / median / max), 0.839-0.950 at the 5th-95th percentile
- Frame maximum: 8 / 101 / 165 at the 5th / 50th / 95th percentile, 176 overall
- Distinct values per frame: 3-30
- Largest containment between any two emitted samples: 0.322, as computed by the builder's exhaustive all-pairs check (verify enforces < 0.6)
- zlsim breadth: OK. Nearest family is `downstream:cms__collection1._0.Electron_lostHits` at distance 0.0698.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings. Median 349,200 values per sample, width 8.
- I ran `bash staging/<id>/verify.sh` myself: `verify_ok samples=1236 dropped=26 bytes=431611200 sols=314 sol_range=32-4926 zero_fraction 0.822/0.869/0.996` (2 min 14 s). The verifier does not import the build module. `build.sh` reads only `sources.tsv` and `.data/downloads`, and no script contains credentials.
- Bytes: I read 8 samples spread from sol 32 to sol 4926.
  - Histograms fall off geometrically from 0, as photon counts should. Example: 294,847 / 47,205 / 5,784 / 925 / 204 pixels at values 0-4.
  - Intensity rises toward the beam side of the frame.
  - Radial profiles about a fitted centre near the right edge show sharp Debye-Scherrer ring peaks.
  - I re-read two raw products and their labels. Each sample equals `raw[300:]` exactly, the housekeeping table is absent, and the labels read 582x600, 8-bit, `ChmnDiffractionAll`, `COMPLETE_CHECKSUM_PASS`.
- Near-duplicates: I ran my own check with a different method from the recipe's, a 40,000-position non-zero sketch over all ~763k pairs. Maximum estimated containment is ~0.37, which is sampling noise on a sparse frame. Same-sol and cross-sol overlap are equal (median 0.194 vs 0.193), so the near-copy rule has a wide margin.
- Fill warning (mode_share 0.95): justified. Each zero is a measured count of no Co-Kalpha photon at that pixel during the minor frame. CheMin's single-photon energy discrimination keeps per-pixel occupancy low by design, and the signal sits in the ring pixels.
- Novelty: `novelty.py` with the source URL and CheMin/XRD terms, with `--vocabulary`, and with type/instrument/archive returned no CheMin or 2-D powder-XRD photon-count family locally, in the registry or downstream. I lowered the card's `new_modality` claim to `new_content_same_modality` because 8-bit diffraction and counting-detector frames already exist.
- Rights: I opened the SMD policy page and confirmed it matches the case law of the accepted NASA PDS recipes.
- Minor wording notes, which do not block acceptance:
  - The manifest name says "4 Minor Frames per Sol", but 16 sols have fewer. The description correctly says "up to 4".
  - The README's probe-era sentence that hot spots reach about 150 is superseded by the realized maximum of 176, which the README also states.
