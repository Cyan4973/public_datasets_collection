# STEM-Bank-26 high-loss EELS spectrum images, float32: development report

## Outcome

Accepted `stembank26_eels_highloss_spectrum_images_f32`: 70 complete STEM electron energy-loss (EELS) spectrum images, one per acquisition session, from the STEM-Bank-26 archive.

Each sample is the native float32 DigitalMicrograph `ImageData/Data` array of one `EELS Spectrum Image (high-loss).dm4`, copied byte-for-byte. It is a 2048-channel energy axis at 0.25 eV/channel × scan Y × scan X.

This is the corpus's first electron energy-loss material and its first float32 spectrum × scan cube. Spectral cubes already exist at 16-bit (`nasa_pds_cassini_vims_qube_i16`, `zenodo_venere_nir_hsi_u16`), so the novelty is a new quantity rather than a new modality. zlsim verdict OK: the nearest family is `downstream:geo_point_coordinates_f32` at distance 0.1033.

## Source and rights

- **Source:** public anonymous Hugging Face storage bucket `ghollyer/STEM-Bank-26` (93,536 files, 904 GB). Files are served through `/resolve/` with a 302 redirect to the Xet CDN.
- **Selection inventory:** the authors' `_archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv`.
  - 2,128,971 bytes
  - SHA-256 `7d200892209e23a0879c45f9c963715e8297566f73da33beb78cfba90f34a3fe`
- **Payload pins:** the 70 DM4 objects are pinned by bucket path, size and xetHash. Every `/resolve/` HEAD must return 302 with a matching `x-xet-hash` and `x-linked-size`.
- **Licence:** CC BY 4.0.
  - Section 5 "Availability" of the dataset paper arXiv:2610.36086v1 (Hollyer, Stach et al.) reads: "The full dataset and codebase is available at https://huggingface.co/buckets/ghollyer/STEM-Bank-26 and at the Materials Data Facility … under a CC BY 4.0 license."
  - The arXiv page itself is marked CC BY 4.0.
  - The bucket and the GitHub code repository have no LICENSE file, so the grant rests on the authors' explicit statement naming the exact bucket. `download.sh` re-fetches the HTML and requires the sentence.
- **Safety:** the specimens are materials (battery electrolytes, SEI, catalysts, oxides). Folder paths with personal-name tokens are excluded (84 cubes), and no DM4 tags are emitted.

## Shape and conversion

- **Natural record:** one dual-EELS spectrum-image acquisition, i.e. the high-loss cube.
- **Decoder:** a pure-stdlib DM4 tag-tree reader, adapted from the accepted `empiar_10994_sbfsem_bsed_slices_u16`. It finds exactly one 3-D image (`Dimensions [X, Y, 2048]`, DataType 2, a `[20, 6, N]` float32 array) and skips the RGBA thumbnail.
- **Copy:** the Data bytes are copied unchanged in native DM order, scan X fastest and energy slowest (C-order `[2048, Y, X]`). There is no de-offsetting, rounding or transposition.
- **Values:** gain-normalized CCD counts (vertical binning 130) minus a per-channel float HQ dark reference. Every energy plane therefore shares one fractional part.
- **Selection rule** (`scripts/stembank.py`):
  - title `EELS Spectrum Image (high-loss)`, 0.25 eV/channel, float32, shape `2048xYxX`, giving 989 cubes;
  - 400 ≤ X·Y ≤ 2000 scan positions;
  - no personal-name tokens in paths;
  - HQ dark correction applied: 223 of the 235 tail-probed candidates. The 12 integer-only cubes are a different bit regime and are excluded;
  - the smallest qualifying cube per session.
- **Excluded:** low-loss partners, single-range SIs, aligned or binned derivatives and other dispersions.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 70 (70 sessions; 1/9/24/32/4 for 2019/2021/2022/2023/2024) |
| Primary values | 154,480,640 |
| Primary bytes | 617,922,560 |
| Median sample | 2,127,872 values (8.5 MB) |
| Scan grids | 400–2,000 positions (13×36 to 72×24) |
| Energy window starts | 3–1789 eV (13 below 50 eV, in the plasmon region) |
| Value range | about −350 to 953,358 counts |
| Distinct values per sample | 80,716–2,704,074 |
| Largest modal fraction | 0.000119 |
| Downloaded DM4 bytes | 649,924,939 |

## Judge checks

- **gate.py:** PASS, no warnings.
- **verify.sh:** I re-ran it myself and it passed in 46 s. It re-applies the selection to the pinned inventory, re-locates every Data array in the source DM4s, and compares bytes, SHA-256, stats and manifest totals.
- **build.sh:** reads only local CSV and DM4 files plus the committed pins and tail probe. No network calls.
- **Bytes** (stdlib `array`; six samples in depth, all 70 in a scan):
  - The per-plane shared fractional part held in 10/10 tested planes in every sample. This confirms the energy-slowest axis order and one dark-subtracted integer-count regime.
  - Mean spectra decay as a power law, with an O K edge visible in sfid000743.
  - Maxima are isolated spikes with no saturation plateau.
  - No NaN/Inf, no zero fill, no duplicate first-planes, and no repeated dark-fraction signatures.
  - sfid044253 (window from 1789 eV) is noise-dominated (mean 0.68). It is still a real acquisition.
- **Instrument tags** confirmed in real DM4s: GIF Quantum Summit, US1000FTXP, Spectroscopy mode, Gain Normalized, 200 kV, STEM, JEOL.
- **Rights:** I read the Availability sentence and the page licence in the downloaded HTML myself. The GitHub repo has no LICENSE file (404). No credentials in any script. I reviewed the 70 emitted paths by eye and found no personal names.
- **Novelty:**
  - `novelty.py --url/--terms`: no EELS anywhere, locally or downstream.
  - `--type/--instrument/--archive`: all 0.
  - Spectral-cube terms find 16-bit VIMS and NIR HSI cubes, hence `new_quantity`.
- **Minor note:** the HEAD files in gitignored `.data/downloads/.../heads/` keep the expiring signed Location URL. The recipe's claim "never pinned" is accurate; "never stored" is not. This is not a defect.
