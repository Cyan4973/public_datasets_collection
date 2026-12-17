# MOSAiC Riegl VZ-1000 TLS echo reflectance int16 development

## Outcome

Accepted `arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16`. It holds the native int16 RIEGL extra-bytes Reflectance field (calibrated echo reflectance, 0.01 dB) from 46 terrestrial single scans of drifting MOSAiC sea ice.

This is the corpus's first terrestrial-scanner, calibrated, log-scale (dB) laser reflectance. The existing Riegl families are airborne: Potomac VQ-880-G linear intensity u16, Cameron Peak VQ-1560 II scan angle i16, North Fork Payette return number u8 and Dublin LMS-Q680i waveform u8. Laser return-strength attributes already exist at other widths (Livox reflectivity u8, Aeva reflectivity f32, several intensity u16 families), so the novelty is labelled `new_content_same_modality`. Strict v2 measures OK.

## Source and rights

- Source: NSF Arctic Data Center, *High-Resolution Repeat Topography of Drifting Ice Floes in the Arctic Ocean from Terrestrial Laser Scanning Collected on the MOSAiC Expedition* (Clemens-Sewall, Polashenski et al., 2022), doi:10.18739/A20863712. The files are under `https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive/{Snow1,ROV,RS,met}/<project>.RiSCAN/lasfiles/`.
- License: CC0 1.0. The EML `intellectualRights` (packageId `urn:uuid:830b7655-5ade-45cf-8816-a00798802802`) reads: "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication."
- The EML abstract points to the same data directory, and the EML defines the `ScanPosXXX - SINGLESCANS - XXXXXX_XXXXXX.las` entity, so the dedication covers the exact objects.
- `download.sh` re-fetches the EML and refuses to proceed if the dedication text disappears.
- Access is anonymous HTTPS with byte ranges. Every 206 response is checked against the pinned ETag and total size.

## Shape and conversion

- The archive holds 48 RiSCAN projects with 306 single-scan LAS 1.4 files of 262-794 MB each (181 GB in total).
- One scan per project is kept: the lowest ScanPos, which is ScanPos001 in 42 projects and ScanPos006/008/007/007 in 4. The byte-identical ROV copies of `mosaic_01_060220` and `mosaic_01b_061219` are dropped. This leaves 46 scans with distinct timestamps.
- Each local file is the 1,060-byte header and VLRs plus the first 1,500,000 34-byte records (51,001,060 bytes), fetched with one HTTP range request. Every scan has 13.4-23.2 M points.
- Records are 28 bytes of PDRF-1 core plus three int16 RIEGL extra bytes: Amplitude, Reflectance, Deviation.
- Bytes 30-31 (Reflectance) of every record are copied unchanged as little-endian int16, in delivered order. Nothing is filtered, clipped or reordered.
- Delivered order is the RiSCAN/RDB spatial-index order: a few coarse overview nodes, then fine spatial blocks. It is not acquisition or azimuth order.
- The prefix is a rule-7 bounded subset of each natural record (one single scan). It is not tiling.
- Amplitude, Intensity, Deviation, coordinates and GPS time are not emitted.
- Missing-value policy: the declared no_data value −32768 is counted and kept verbatim, and a sample fails if it exceeds 5%. Zero occurrences were realized.

## Accepted output

- Primary series: `mosaic_tls_reflectance_i16` (int16, little-endian)
- Samples: 46 (20 Snow1, 22 ROV, 3 RS, 1 met)
- Values per sample: 1,500,000
- Primary values: 69,000,000
- Primary bytes: 138,000,000
- Pinned download bytes: 2,346,048,760
- Value range: −2025..4331. Per-sample means −859..−1581. 1,295-2,914 distinct values per sample. The most common value fills ≤1% of a sample.
- Aggregate decoded SHA-256 (samples concatenated in index order): `0bed79e6fca556319414e6e41e867f00d5279dc2675294dfaf636fdeb747023b`
- Strict v2: OK. best_bf 2.018 (top op `zl.range_pack`), gap −2.59%. Nearest family `tr_ood:voltage_clamp_im_i16`: fdist 0.293, d_bf 0.075, c_top3 0.075.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** ran `verify.sh` myself; it passed (`verify=ok samples=46 values=69000000 bytes=138000000 range=-2025..4331`).
  - The verifier is independent: its own header/VLR parser and `struct.iter_unpack` over the full record.
  - `build.sh` reads only local prefixes.
  - All 46 prefix sha256 values are pinned and enforced.
- **Field identity:** in raw records, Amplitude − Reflectance falls smoothly with range (2607 at 56 m to 906 at 400 m), i.e. Reflectance is range-corrected amplitude. So offset 30 is the claimed field.
- **Distribution:** stdlib `struct` checks on all 46 samples.
  - The −2000 floor is a sparse tail, not clipping.
  - There is no fill and no no-data.
  - No pair of scans is a near-duplicate (closest per-sample histogram L1 is 0.12).
- **Lattice:** the export's quantization comb is identical in every sample. One code is missing and one doubled every 6.25 codes (1/16 dB); the doubled-residue fraction is 0.320 throughout, and gaps appear only on positive values. So there is one tick lattice and one generation process.
- **Record order:** confirmed as spatial-index order. Chunk 0 spans 77-201 m, later 1,000-record chunks are 1-8 m blocks, and GPS time is non-monotonic across chunks. The README states this correctly.
- **Rights:** read the EML myself. It carries the CC0 text, points to the data directory, and defines the LAS entity. There are no credential patterns in the scripts.
- **Alternative source:** probed the archive's `npyfiles_archive/.../Reflectance.npy`. It is `<f8` (a widened, pydarmosaic-processed copy), so the LAS int16 is the right native-width source and also the smaller total download.
- **Novelty:** `novelty.py` (run through a crash-safe wrapper) matches DOI A20863712 only for this recipe, and no family shares the instrument line or archive key.
  - Tooling note: `novelty.py --url` currently crashes with "Invalid IPv6 URL" on some other recipe's bracketed URL. Bare-host queries silently skip URL matching.
