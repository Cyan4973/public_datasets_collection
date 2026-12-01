# PV cell near-IR electroluminescence uint8 development

## Outcome

Accepted `mendeley_pv_cell_damage_electroluminescence_nir_u8` from Mendeley Data
`pxyzzkbs4b` version 1 (PV_EL_HDR_BW_Test_DB).

This is the first photovoltaic electroluminescence (EL) family in the corpus. EL
imaging drives a crystalline-silicon cell in forward bias and photographs its
band-to-band recombination glow through an ~800 nm band-pass filter. Each pixel
reflects the local carrier lifetime and electrical connectivity: cracks, inactive
regions, busbar/finger shadows and soiling show up dark. 8-bit monochrome
scientific camera rasters already exist in the corpus, but this measured quantity
does not. Measured breadth: OK, with the nearest family
`fairmast_rba_photron_fast_camera_u8` at 0.0587.

## Source and rights

- Source: Mendeley Data `pxyzzkbs4b` v1, folder `images/EL`
  (folder_id `0e5a3547-e5fd-47ba-85f7-397b5880ee7d`), published 2026-02-09,
  DOI 10.17632/pxyzzkbs4b.1
- Authors: Polenghi, Sala, Ogliari, Caldelli, Loconsole, Valente, Vandone
- Files: 84 EL PNGs, 204,456,870 bytes. Each is pinned by file id, size, sha256,
  IHDR width/height and colour type in `scripts/el_pins.tsv`. `download.sh`
  fails if the API listing differs in any way.
- License: CC BY 4.0. The API dataset record (`data_licence`) states it and
  `download.sh` re-checks it on every run. The deposit's sha256-pinned
  `LICENSE.txt` and `README.txt` also state it and allow commercial use with
  attribution.

## Shape and conversion

- **Natural record:** one EL image per damage or soiling state of cell 0.1 or
  0.2. These are two DAUERHAFT AP130X150MM 4.5 Wp polycrystalline panels.
- **Acquisition:** fixed per `EXPERIMENTAL PARAMETERS.txt`. IDS u3-36p0xcp
  camera, 2x2 binning, 1 s exposure, analog gain 5, MidOpt BP800 filter,
  41.5 cm working distance, bias 6.8 V at 0.7-0.9 A. The authors rectified and
  cropped every frame with HALCON.
- **Decoding:** a strict pure-stdlib PNG decoder.
  - It checks every chunk CRC, requires bit depth 8, colour type 0 or 6 and no
    interlace, then inflates the image data and undoes filter types 0-4.
  - Each image is emitted row-major at its native size (2943-2997 x 2542-2594),
    with no rescaling, cropping or padding.
- **RGBA files:** 10 PNGs were re-saved as RGBA by a Windows imaging component.
  Their XMP holds only `tiff:Orientation=1`. Build and verify prove R=G=B and
  A=255 on every pixel before keeping one channel.
- **Exclusions:**
  - `0.2_D28` decodes pixel-identical to `0.2_D27`; the files differ only in
    the PNG `tIME` chunk.
  - `0.1_D33`, `0.1_D34`, `0.1_D35` and `0.2_D42` are no-EL dark frames:
    fewer than 1% of pixels above 10 DN (measured 0.005-0.011%), mean below
    1 DN. Every kept frame has at least 38% of pixels above 10 DN.
  - Build and verify both re-prove both exclusions on every run.
- **Not emitted:** BW (NIR reflectance) and HDR (visible) images, and the CSV
  measurements.

## Accepted output

- Source EL images validated: 84
- Excluded: 1 pixel-identical duplicate and 4 no-EL dark frames
- Primary samples: 79 (cell 0.1: 35; cell 0.2: 44; 73 damage and 6 soiling
  states)
- Source colour types emitted: 73 grayscale and 6 RGBA-gray
- Primary values and bytes: 599,551,141
- Minimum sample: 7,506,526 values
- Median sample: 7,572,480 values
- Maximum sample: 7,747,245 values
- Per-frame mean: 12.2-75.4 DN
- Minimum distinct values per frame: 94
- Maximum modal fraction: 0.195
- 0.2_D35-D41 clip at 255 on 0.2-14.4% of pixels, as published
- Aggregate decoded SHA-256:
  `b0e05e43542bccccb3321e0fca5e61a5f404c4287fe32918441ffaebb0f3419b`

Scope caveat: only two physical cells are imaged across cumulative damage
steps, so consecutive frames are correlated. They are not copies: neighbouring
same-size frames differ on 78-88% of pixels, with a mean absolute difference of
2.5-4.0 DN.

## Judge checks

- **gate.py:** PASS with no warnings (79 samples, median 7,572,480 values,
  width 8).
- **verify.sh:** run by the judge from `/tmp/autocollect/<id>/`, exit 0.
  - The selftest passed.
  - Decoder B byte-compared all 79 samples.
  - Both exclusion classes were re-proved.
  - The aggregate sha256 matched.
- **build.sh:** uses only local downloads.
- **Third decoder:** written by the judge.
  - It matched the stored samples byte for byte on decoded prefixes of
    `0.2_D00` (gray, 1,300 rows) and `0.1_D06` (RGBA, 600 rows).
  - It fully decoded dark frames `0.1_D33` (mean 0.78) and `0.2_D42`
    (mean 0.54, 54% zeros), confirming they hold sensor noise only.
- **Histograms:** checked on 9 frames. They are smooth across the dense range
  with no comb pattern, so there is no levels or gamma remap. Gaps appear only
  in the sparse bright tail.
- **Dark floor:** the RGBA frames sit about 4 DN higher than their gray
  neighbours, but gray-native `0.2_D39` shows the same shift and the RGBA dark
  frames sit at 0-3. The shift comes from acquisition, not from the re-save.
- **Image content:** ASCII thumbnails show the cell grid and busbars. Late 0.2
  damage frames show the surviving active regions glowing brighter.
- **Orientation:** row-major confirmed by lag analysis.
- **Rights:** CC BY 4.0, read in `dataset_v1.json` and in the deposit's
  `LICENSE.txt`. No credentials in any script; `__pycache__` is gitignored.
- **Novelty:**
  - `novelty.py --url/--terms` (electroluminescence, photovoltaic, solar cell,
    elpv, photoluminescence) found no local, registry or downstream match.
  - `--type`, `--instrument` and `--vocabulary` show no EL/PL imaging type.
  - Labelled `new_quantity` rather than the scout's `new_modality`, because
    8-bit monochrome camera rasters already exist.
