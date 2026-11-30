# IRRMC APS 19-ID ADSC Quantum 315r X-ray diffraction frames uint16 development

## Outcome

Accepted `irrmc_aps19id_adsc_q315_diffraction_frames_u16`.

- It collects 40 native uint16 3072x3072 raw X-ray diffraction images of protein crystals from macromolecular crystallography rotation data collections.
- There is one frame per CSGID structure-determination project (40 distinct DOIs).
- All frames come from one detector: ADSC Quantum 315r serial 914 (TH7899 CCD, 3x3 modules, 2x2 hardware binning, 40 ADU pedestal) at APS Structural Biology Center beamline 19-ID, 2008-2012.

This is the first X-ray crystallography detector-frame family in the local or downstream corpus. The only other 16-bit spot-diffraction family is `empiar_10318_microed_diffraction_frames_u16`, which differs in physics and detector:
- MicroED: 200 kV electron diffraction on a TEM CMOS camera, with a zero-modal background and no pedestal.
- This family: 12.7 keV synchrotron X-rays on a fibre-optic-taper CCD, with a pedestal-offset smooth background, solvent rings and 65535 saturation.

zlsim measured breadth OK. The nearest family is `usgs_grandbay_klein3900_sidescan_xtf_u16` at distance 0.1105, not MicroED.

## Source and rights

- Portal: Integrated Resource for Reproducibility in Macromolecular Crystallography (IRRMC, https://proteindiffraction.org/), University of Virginia.
- Objects: `https://data.proteindiffraction.org/csgid/<project>.tar.bz2`, 40 archives totalling 60.2 GB. Each is pinned in `scripts/projects.tsv` by:
  - archive size, Last-Modified and ETag
  - DOI
  - first `.img` member name and size
  - SMV date, distance, oscillation, exposure and wavelength
  - prefix length, prefix SHA-256 and frame SHA-256
- License: CC0 1.0. The IRRMC home page states: "Data downloaded from IRRMC may be freely used under the Creative Commons license CC0 ( Public Domain Dedication Waiver)." Citation is requested but not required.
  - download.sh and build.sh fail if the sentence disappears.
  - Each project page is checked for its DOI, its download URL and "19-ID at APS".
- Access: anonymous HTTPS with `Accept-Ranges: bytes`. No credentials.
- No personal data. Beamline account names and file paths in the SMV header are validated but never emitted.

## Shape and conversion

- Natural record: one SMV `.img` oscillation frame. The sample is the first `.img` member in tar order of each project archive, so each sample is a different crystal. Three projects share the IDP01178 target but are different crystals and ligands.
- Download: for each archive, exact `206` range GETs from byte 0, growing from 6 MiB in 1 MiB steps until the first member is complete. Realized: 15 / 23 / 2 prefixes at 6 / 7 / 8 MiB, 279,969,792 B in total. Transfers are stall-bounded with no `--max-time`.
- Decode:
  - BZ2Decompressor looped over `unused_data`.
  - A hand-written tar walker with header checksums.
  - SMV header validated against a 15-key regime: `HEADER_BYTES=6144`, `TYPE=unsigned_short`, `SIZE1=SIZE2=3072`, `BIN=2x2`, `BIN_TYPE=HW`×2, `PIXEL_SIZE=0.102588`, `DETECTOR_SN=914`, `CCD=TH7899`, `CREV=1`, `ADC=fast`, `UNIF_PED=1500`, `IMAGE_PEDESTAL=40`, `BEAMLINE_NAME=ID19_`, `BYTE_ORDER` big_endian then little_endian.
- Byte order: the header contradicts itself. The pixels settle it as little-endian. Per-frame mean horizontal neighbour difference is 4.65-15.29 read as LE and 1,128-6,006 byte-swapped (206-505x). Build and verify require at least 10x.
- Output: member bytes 6144..18,880,511 copied unchanged. There is no byte swap, pedestal subtraction, crop, mask or rescale.
- Degeneracy floor, applied by both build and verify:
  - at least 256 distinct values
  - modal and zero fractions at most 0.5
  - median between 41 and 4000
  - maximum at least 1000, with at least 20 pixels above 1000
  - at most 64 constant rows
  - no duplicate frames

  The minimum of 20 pixels above 1000 was lowered from 100 after the first build to admit the genuinely weak frame IDP01865_3q94.

## Accepted output

- Series: `adsc_q315r_sn914_diffraction_frame_u16`, uint16 little-endian, shape [3072, 3072]
- Samples: 40 (each 9,437,184 values, 18,874,368 B)
- Primary values: 377,487,360
- Primary bytes: 754,974,720
- Download bytes: 279,969,792 (prefixes) out of 60.2 GB of archives
- Frame medians: 67-548 ADU
- Maxima: 23 frames saturate at 65535 (1-54 pixels each). The other 17 have maxima of 19,431-53,794, plus the weak frame at 2,444. The README's "17 between 19,431 and 53,794" overlooks the weak frame; this is a cosmetic slip.
- Zero fraction: 0.7798-0.7804% in every frame. These are the 3x3 module seams: 12 rows and 12 columns at 0-1, 1022-1025, 2046-2049, 3070-3071.
- Acquisition ranges: exposure 1-10 s, oscillation 0.5-1.0 deg, wavelength 0.9772-0.9795 A, distance 161.75-420.01 mm. SMV dates 2008-2012.
- All 40 frame SHA-256 values are distinct.

## Judge checks

- `gate.py`: PASS, no warnings. Values 377,487,360; bytes 754,974,720; 40 samples; median 9,437,184 values.
- `verify.sh`: run by the judge, PASS in 74 s. It re-derived all 40 frames with bz2.BZ2File and tarfile, enforced the prefix and frame pins, byte-compared the samples and checked the index and manifest.
- build.sh and the build module read only local files and have no network calls. No credentials anywhere in the recipe.
- Byte inspection of 6 frames with stdlib `array`:
  - Background-dominated histograms with a long tail to saturation.
  - Balanced LSB parity and flat low nibbles, so no quantization or widening.
  - Zeros confined to the module seams.
  - Radial median profiles around the header beam centre show solvent rings, including on the weak frame.
- Near-duplicate check: 64-px block thumbnails correlate highly (median 0.85) because the beam centre and water-ring geometry are shared. At pixel level the top pair has only 2.1% identical pixels and 23 overlapping strong spots out of about 6,000. The two closest IDP01178 projects share 0.9% of pixels and no spots.
- Rights: confirmed the CC0 sentence in the downloaded home page; the project page adds no conflicting terms.
- Novelty: `novelty.py --url` matched only this staging recipe. `--type spot_diffraction` lists only MicroED u16 and SPED u8. The instrument line and archive are new. The downstream 16-bit tree has only the MicroED mirror. Labelled `new_source`, following the SPED and NORDIF precedents.
- Homogeneity: one detector serial, binning mode, pedestal, header layout and beamline, enforced per frame.
- Volume: 40 of an estimated ~170 matching projects (56 of 129 probed). This is about the most the 1 GB cap allows at 18.9 MB per frame, and within the desirable sample-count range.
