# MSL ChemCam LIBS cl5 EDR raw spectra uint16 development

## Outcome

Accepted `nasa_pds_msl_chemcam_libs_edr_spectra_u16`. It holds raw per-shot spectra from the laser-induced breakdown spectroscopy (LIBS) instrument ChemCam on the Curiosity rover, as the instrument recorded them on Mars. The values are native 14-bit CCD digital numbers stored in uint16.

The corpus had no LIBS emission spectra at any width before this recipe. The only related family, `nasa_pds_m2020_supercam_libs_mic_audio_i16`, records the microphone acoustic signal of SuperCam LIBS bursts, which is a different instrument and quantity. Novelty is labelled `new_source`, not `new_modality`, because 1-D spectra already exist: `spectrum_1d` at 32/64 bits, and OOI AC-S spectrometer counts at 16 bits.

## Source and rights

- Source: NASA PDS Geosciences Node, data set `MSL-M-CHEMCAM-LIBS-2-EDR-V1.0`, volume `mslccm_0xxx`.
- Enumeration: volume MD5 manifest `mslccm_0xxx_260730.md5` (47,061,775 bytes, sha256 `32c69516…5c74d`), listing 35,367 cl5 `.dat` products.
- Pinned selection: `sources.tsv`, sha256 `80bf51014144d2f7feb34f4af066819833ec05ea953dd451e6fb2f9c5942c9c2`. It pins 500 products totalling 208,336,536 bytes, with each product's URL, size, MD5, shot count, data offset and label sha256.
- Rights: NASA SMD Science Information Policy, which says SMD-funded information is to be made publicly available. Access is anonymous. The volume `readme.txt`, `aareadme.txt`, `voldesc.cat` and `errata.txt` carry no licence or restriction text. This is the same basis as the accepted NASA PDS recipes, notably `nasa_pds_m2020_supercam_libs_mic_audio_i16`, which also comes from a LANL/CNES instrument on the same node.

## Shape and conversion

Each natural record is one cl5 product, covering one raster point on a target. A sample is the complete `CCAM_LIBS_DATA_CONTAINER` of that product. It holds `REPETITIONS = N_SHOTS` spectra of 6444 `MSB_UNSIGNED_INTEGER` 2-byte items each, stored as a row-major `[shot, 6444]` matrix. Pixels 0-2147, 2148-4295 and 4296-6443 belong to the UV, VIO and VNIR spectrometers.

- The data starts at byte `(^CCAM_LIBS_TABLE − 1) × 2056 + START_BYTE − 1`.
- Values are byteswapped to little-endian. Nothing is clipped, averaged or calibrated.
- Label, SOH, ancillary and checksum fields are read for validation only.
- One acquisition configuration is enforced per label: laser on, dark mode NONE, no onboard averaging or ignored shots, gain 0, image type 4.
- Drop rule (applied the same way in build and verify): a product is dropped if max − mode < 500 DN, if it has fewer than 64 distinct values, or if any value exceeds 16383. It dropped 2 products in which no plasma formed (sol 322: 497 DN; sol 973: 493 DN).

## Accepted output

- Products pinned: 500. Samples emitted: 498.
- Primary values: 96,337,800. Primary bytes: 192,675,600.
- Sample sizes: minimum 64,440 values, median 193,320, maximum 966,600.
- Shots per product: 30 (469), 15 (14), 10 (7), 50 (6), 150 (2).
- Coverage: sols 13-4817, 497 distinct sols, 2012-08-19 to 2026-02-23.
- Values range from 320 to 16383. 2,190 values are saturated at 16383 (fraction 2.3e-5).
- Median per-product max − mode: 9,305 DN.
- Aggregate SHA-256 of the sample bytes, concatenated in index order: `b9024c3cdd8752ea4851b92d8ec0e058ca766f3f65ac61f08aa17f5b1773a5d0`.
- Measured breadth: OK. The nearest family is the local `sentinel1_grd_hh_dn_u16`, at feature distance 0.0853 with compression loss 0.0169.
- README nit: its breadth paragraph names BBBC039 as the closest family. The driver's measurement is the authoritative one; the verdict is the same either way.

## Judge checks

- Mechanics: `gate.py` gave PASS with no warnings.
- Reproducibility: I ran `verify.sh` myself, and it passed: 498 samples byte-compared, 2 drops, index fields and manifest totals checked. Its verifier is independent of `ccam.py`: it parses the ODL tree itself and decodes with array+byteswap. `build.sh` and `verify.sh` make no network calls.
- Bytes, read with struct:
  - Dark edge pixels sit at about 333-354 DN, and emission lines reach 16k.
  - A 13-32 DN pedestal step falls exactly at pixel 2148 (UV→VIO) in all 498 samples. That includes the 15 from sols below 180, which the errata flags for a pad-byte problem that was later revised, so no product is misaligned.
  - In the raw `.dat` files, the non-spectral LIBS header sits before the data, and the MD5 checksum plus 0x2020 padding sits after it, so the container boundaries are correct.
  - No value sets the top two bits.
  - Maximum mode fraction is 3.5%; all 498 hashes are unique; consecutive shots differ by 8-190 DN on average.
- Homogeneity: I tabulated the label keywords over all 500 products. ADC conversion (5/5/5), vertical clock (2), time between shots (244), gain, image type, offset mode and product version are identical across all of them. Only the flight software build, focus mode and distance, and shot count vary.
- Rights: I opened the NASA SMD policy page and fetched the volume readme, aareadme, voldesc and errata; none contains restriction text. The scripts contain no credentials.
- Novelty: `novelty.py --url/--terms`, `--type/--instrument/--archive` (0/0/0 matches) and `--vocabulary` found no LIBS or ChemCam spectra in the local, staging, registry, ledger or downstream layers.
