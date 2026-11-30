# contact.engineering BJP Inconel 625 Wyko OPD height float32 development

## Outcome

Accepted `contact_engineering_bjp_in625_wyko_opd_height_f32`. It holds the 72 original Bruker Contour GT-I vertical-scanning white-light interferometry (VSI) height maps of binder-jet-printed Inconel 625 published on contact.engineering (TopoBank). Each sample is the instrument's native float32 Wyko OPD `Raw` block, copied verbatim.

It is the first engineering-surface optical-profilometry family in the corpus. Height rasters exist locally only at planetary/terrain scale (MOLA, SRTM DEMs, int16) and as laser depth images. So it is a new source and instrument line for a known quantity class (`new_source`), not a new modality.

## Source and rights

- Source: contact.engineering publications 207-214, version 1 (published 2025-03-17), surfaces 3907-3914. Authors: Brown, Nescio, Chadha, Zheng, Abelev, Chmielus and Jacobs (University of Pittsburgh).
- DOIs: 10.57703/ce-zrz5d, ce-mt42a, ce-8utcq, ce-c8qsu, ce-wyzaj, ce-jn7yt, ce-y2cwn, ce-r7p33.
- Associated article: Brown et al., "The Difficulty of Measuring Surface Topography in Additive Manufacturing", ASME J. Tribology (2025).
- License: CC BY 4.0. Every publication record returns `"license":"ccby-4.0"`, and its DataCite `rightsList` gives `rightsIdentifier: CC-BY-4.0` (legalcode URI). `download.sh` re-checks all eight at run time.
- Access: anonymous public REST API. The datafile URLs are signed S3 links (`s3.bwsfs.uni-freiburg.de`) issued fresh on each call. The recipe therefore pins topography id, datafile id, filename, size and MD5 (S3 ETag) in `sources.tsv`, never the URL.
- Download: 72 `.OPD` files, 444,313,037 bytes, plus about 1 MB of JSON.

## Shape and conversion

- **Natural record:** one complete VSI measurement, i.e. one `.OPD` file.
- **OPD layout:** a 2-byte header, then a directory of 24-byte entries `<16s name, int16 type, int32 size, uint16 flags>`. Blocks tile the rest of the file in directory order.
- **Decoded field:** `Raw`, a type-3 array with header (1280, 960, 4), followed by 1,228,800 little-endian float32 values. It is stored x-major with y varying fastest.
  - The layout matches the SurfaceTopography `OPD.py` reader that contact.engineering uses: x index first, `<f4`, height scale = Wavelength/Mult × 1e-6 mm.
  - No file has a `Mult` block, so height in nm = Raw × Wavelength.
  - The only other array is an 8-bit `Image` intensity channel, which is not emitted.
- **No processing:** values are copied unchanged, with no scaling, detrending, filling or transposition. Wavelength, Magnification, Pixel_size, acquisition date/time and invalid counts are written to the index as metadata.
- **Missing values:** invalid pixels keep the native sentinel `0x7f000000`. Any other non-finite value or |v| ≥ 1e37 is fatal, as is any map over 50% invalid.
- **Series split by objective:**
  - The raw scale differs: Wavelength 72.1038, 73.7611 and 78.5926 nm per raw unit, with identical bits within each objective (enforced).
  - The pixel pitch differs 20x: 1.504 / 0.369 / 0.0745 µm.
- **Excluded:**
  - 52 `*datarestore*` files (one spelled `datarestoe`) and 3 `*tiltremoved*` files. They re-export the same acquisitions with interpolated fills or plane removal applied.
  - This includes a 3-map 20x set that exists only as datarestore.
  - Keyence `.zon` and AlfaStep `.xyz` files on the same surfaces.
  - Build and verify reject any duplicate acquisition TimeStamp.

## Accepted output

| series | objective | samples | values | bytes | Wavelength (nm/raw) | invalid pixels | valid range (raw) |
|---|---|---|---|---|---|---|---|
| `bjp_in625_vsi_2p5x_raw_height_f32` | 2.5x | 24 | 29,491,200 | 117,964,800 | 72.1038 | 318 (0.0011%) | -3713.0 .. -224.5 |
| `bjp_in625_vsi_10x_raw_height_f32` | 10x | 24 | 29,491,200 | 117,964,800 | 73.7611 | 6,704 (0.023%) | -2677.5 .. -197.2 |
| `bjp_in625_vsi_50x_raw_height_f32` | 50x | 24 | 29,491,200 | 117,964,800 | 78.5926 | 74,829 (0.25%) | -2352.4 .. -139.4 |

- Primary samples: 72, each 1,228,800 values (4,915,200 bytes). Median 1,228,800 values.
- Primary values: 88,473,600. Primary bytes: 353,894,400.
- Overall invalid fraction: 0.000925. Worst map: 50x topography 31005 at 2.46%.
- Distinct valid values per map: 884,891 to 1,160,028.
- zlsim (2026-11-30 07:14): verdict OK.

| series | own ratio | nearest family | distance | loss | redundant? |
|---|---|---|---|---|---|
| 2.5x | 1.4548 | `prob_gpt2_mlp` | 0.0283 | 0.0395 | no (loss above 3%) |
| 10x | 1.4045 | `prob_gpt2_softmax` | 0.0283 | -0.0083 | yes |
| 50x | 1.4162 | SPHEREx QR3 L2 image | 0.0636 | -0.0003 | no |

Partial redundancy is permitted by precedent (`fermi_lat_weekly_photon_events_f32` 4 of 5, `grail_lgrs_kbr1c_ka_band_ranging_f64` 1 of 3). It is recorded here so downstream selection can weigh the series.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/contact_engineering_bjp_in625_wyko_opd_height_f32` passed with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` myself and got `verify ok: 72 maps, 88473600 values, 353894400 bytes, invalid fraction 0.000925`.
- **Scripts:** I read all of them. `build.sh` uses only `sources.tsv` and local downloads. `verify_opd.py` shares no code with `opd.py`: it has its own directory walk and checks samples byte-equal to the source Raw blocks.
- **Bytes:** I inspected all 72 samples with stdlib `array`.
  - Exponents are 134-138 and the low-mantissa-byte entropy is 8.0 bits, so these are full-precision floats, not a widened code.
  - The sentinel is the only out-of-range pattern.
  - Correlation exists at stride 1 and at stride 960, which confirms the 1280×960 x-major layout.
- **Signal versus noise:**
  - 50x maps carry clear topography. The structure function rises from about 26 at lag 1 to about 328 at lag 256, and the block means show plateaus and pits.
  - 2.5x and 10x maps are speckle/noise-dominated. The median lag-1 over random-pair |d| ratio is 0.82 (2.5x) and 0.71 (10x), against 0.24 at 50x.
  - The OPD directory lists `Raw` as the PrimaryData2D, and the same decode yields structured 50x maps. So the noise is genuine low-magnification VSI output on rough as-sintered surfaces, which is the subject of the source article, not a decode error.
  - It explains the 10x redundancy against other high-entropy float families.
- **Duplicates and selection:**
  - Maximum pairwise exact-equal fraction over a strided 20k grid is 5e-5, so there are no near-duplicates.
  - From the API JSON: 127 OPD topographies = 72 pinned + 52 datarestore + 3 tiltremoved, so the selection takes the whole original population.
- **Scale semantics:** the SurfaceTopography reader hard-codes unit mm with height_scale = Wavelength × 1e-6. So the platform's 'µm' label on the 10x/50x sets is a user edit (its displayed heights for those sets would be 1000× off). The recipe does not use the API height_scale, and the README's "Raw × Wavelength = nm" is correct.
- **Rights:** I fetched publication 211 live and confirmed `ccby-4.0` and the DataCite CC-BY-4.0 rightsList; all 8 local copies agree. Scripts contain no credentials, and the data contains no personal data.
- **Novelty:**
  - `novelty.py --url` (contact.engineering, the S3 host, the publication URL): no matches outside this staging directory.
  - `--terms`: only DEMs, LOLA, PBR roughness and unrelated Bruker NMR/FTIR; plus a screened-out contact.engineering AFM f64 candidate.
  - `--type/--instrument/--archive`: 0 matches.
  - Labelled `new_source`: the card's `new_modality` overclaims, since height rasters exist at other scales.
- **Minor inaccuracy, not blocking:** the builder's summary gives the raw range as about -3,170 to -140. The realized minimum is -3713.0 (2.5x topography 30998). The README does not state a range.
