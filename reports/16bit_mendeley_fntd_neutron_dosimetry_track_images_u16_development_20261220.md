# FNTD neutron-dosimetry confocal readout uint16 development

## Outcome

Accepted `mendeley_fntd_neutron_dosimetry_track_images_u16`: all 1,800 raw readout images in the imagesTr split of Mendeley Data pwh8tph424 version 3. The detectors are Al2O3:C,Mg fluorescent nuclear track detectors (FNTDs) behind a 1 mm polyethylene converter, irradiated in six mono-energetic neutron fields at PTB (1.2, 2.5, 5.0, 6.5, 14.8 and 19.0 MeV; 3 detectors × 100 fields per energy). They were read out with a Landauer FXR-700RG confocal FNTD reader.

This is the corpus's first radiation track-detector imagery. It falls within a modality the corpus already has at 16 bits (laser-scanning and widefield fluorescence images: bbbc021/bbbc039 microscopy, scanarray Cy3/Cy5), so it is labelled `new_source`, not `new_modality`.

## Source and rights

- Source: Mendeley Data pwh8tph424 v3, DOI 10.17632/pwh8tph424.3. Deposited by DKFZ / Heidelberg University Hospital; the data were first produced for Schmidt et al. 2025, *Med. Phys.* 52:e17799.
- Access: the anonymous public-api bulk zip endpoint redirects (302) to a presigned S3 object, `pwh8tph424-3.zip` (1,080,829,436 bytes, 7,800 deflate entries).
- Downloaded: the central directory plus EOCD (1,139,722 bytes, sha256 `e66a321f…d2d3ce`) and the contiguous imagesTr prefix (494,510,150 bytes, sha256 `0cd0b8baa69a3f7f33ed559428945b39f7c8bd288e1c330e2043dd7f5a5cce02`). The labels and the imagesTs split (585 MB) are never fetched.
- License: CC BY 4.0. The API record's `data_licence` field reads 'CC BY 4.0', http://creativecommons.org/licenses/by/4.0, and download.sh re-validates it on every run.

## Shape and conversion

Each natural record is one FNTD readout field: one 504×504 16-bit greyscale PNG, `PTB_all_energies_1mm_no_background_NNNN_0000.png`. Each zip member is inflated in memory and checked against the central directory (CRC32 and sizes). The PNG is then decoded strictly: chunk CRCs, IHDR 504×504 / bit depth 16 / colour type 0 / no interlace, and an exact zlib end. All five scanline filters are undone (realized rows: Up 904,141, Sub 1,800, Paeth 1,245, Average 14). Samples are swapped from big- to little-endian and written unchanged, with no rescale, shift or crop. There is no missing-value sentinel: the rare 0 and 65535 pixels are kept as stored. Label masks are annotations and the AmBe imagesTs campaign is a different spectrum, so both are excluded.

## Accepted output

- Primary samples: 1,800 (all of imagesTr)
- Values per sample: 254,016 (504 × 504)
- Primary values: 457,228,800
- Primary bytes: 914,457,600
- Global range: 0 to 65535. The bulk sits on an even-valued lattice around 800–3,300 (per-frame min median 786, max median 2302).
- Distinct values per frame: 299–10,383 (median 521). Modal share 0.34–1.02 %.
- Anomalies: 35 zero, 58 saturated (65535) and 35 other odd pixels, confined to localized saturated spots in frames 495, 847 and 1337.
- Strict v2: STRONG. Nearest fdist 0.439 (noaa_ndbc_adcp_current_speed_tenth_cms_u16), best_bf 2.163, top operation zl.delta_int, production gap −0.02 %.

## Judge checks

- `gate.py` PASS with no warnings.
- I ran `verify.sh` myself: exit 0 in 71 s. The self-test passed, and an independent zip walker and PNG decoder byte-compared all 1,800 samples and recomputed the index, the ingest stats and the manifest totals.
- build.sh reads only the local downloads (both sha256 pinned). There is no network code in the build or verify scripts.
- I inspected 10 samples spread over the six energy blocks with stdlib `array('H')`. Per frame: mean 1041–1756, sd 82–163, horizontal lag-1 difference sd 73–90 versus vertical 31–38, zero odd values. That is a row-anisotropic confocal background with sparse bright spots.
- All 1,800 frame hashes are unique. Adjacent-frame MAD of 60–77 shows independent noise, rising to 246–323 at detector boundaries, so there are no near-duplicates or overlapping tiles.
- The 0/65535/odd pixels in frames 495, 847 and 1337 are each one ~15-pixel saturated spot with ringing. That is source content and is retained.
- Licence: I confirmed CC BY 4.0 in the downloaded API record for v3. No credentials appear in any script, and there is no personal data.
- Novelty: `novelty.py --terms` matches nothing except this candidate. `--url` crashes ('Invalid IPv6 URL', a tool bug), so I grepped the source id by hand. `--type`/`--instrument` find 0 matches. The mendeley_data archive has no comparable family.
- Width: native 16-bit PNG storage with about 11 significant bits on an even lattice, comparable to accepted MSB-aligned camera families. This is not widening.
- Open caveats, documented in the README: the authors' exact 512→504 preparation is unstated, and the values are not radiometrically calibrated. Neither affects the native-artifact status.
