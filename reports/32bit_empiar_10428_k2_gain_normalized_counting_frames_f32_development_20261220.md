# EMPIAR-10428 K2 gain-normalized counting frames float32 development

## Outcome

Accepted `empiar_10428_k2_gain_normalized_counting_frames_f32`: whole dose-fractionated cryo-EM movie frames from EMPIAR-10428 (GluD1 orphan delta receptor). They were recorded on a Gatan K2 Summit in counting mode, and Gatan DigitalMicrograph GMS 2.33 applied the gain reference on line.

The accepted `empiar_10511_k2_counting_movie_frames_u8` comes from the same detector type but a different deposition, and it stores raw integer counts. In this recipe each value is the integer electron count times a fixed per-pixel gain factor, stored natively as non-integer float32. The material is a sparse, quantized float field with about 50-57 % exact zeros. The other 32-bit EMPIAR families differ clearly. The Falcon II integrated micrograph (`empiar_10017_*`) is dense with no zero mass. The EMPAD diffraction data (`empiar_13137_*`) is continuous noise that includes negatives. The EER data (`empiar_13527_*`) holds event indices.

## Source and rights

- Source: EMPIAR-10428, released 2020-08-06, DOI 10.6019/EMPIAR-10428. One imageset: 3938 K2 counting-mode movies stated, 3119 FoilHole MRC movies present in `data/`.
- Access: anonymous HTTPS range requests to `ftp.ebi.ac.uk/empiar/world_availability/10428/data/`. Whole 2.28 GB movies are never fetched.
- License: CC0 1.0. The EMPIAR FAQ states "All data in EMPIAR is freely and publicly available to the global community under the CC0 license". This is archive-wide and the entry has no override. `download.sh` fails if the sentence disappears.
- Pins: per movie, the file size (2,278,237,824), the header SHA-256, the frame-prefix SHA-256 and the whole-frame SHA-256 (`scripts/k2_movies.tsv`), plus an output digest.

## Shape and conversion

- **Natural record.** One MRC section (z = 20, the 21st of 40, mid-exposure) of one movie: 3710 rows x 3838 columns of little-endian IEEE float32. That is 14,238,980 values and 56,955,920 bytes.
- **Conversion.** The bytes `1024 + 20*56,955,920` onward are copied verbatim, with no byte swap, crop, tile or remap.
- **Header validation.** NX/NY/NZ/MODE = 3838/3710/40/2, MAPC/R/S = 1/2/3, NSYMBT = 0, a single GMS 2.33 label, DMIN 0 and a non-integer DMAX.
- **Selection.** 17 bin centres over the 3119 name-sorted movies. A centre inside the 2018-11-15 02:01-08:48 dead-column window (342 movies whose columns 1023-1534 read out constant) is replaced by its nearest eligible neighbour in name order. Slots 12 and 13 moved this way, from listing index 2293 to 2154 and from 2476 to 2485.

## Accepted output

- Primary series: `k2_gain_normalized_counting_frame_f32` (float32, ieee754, little-endian).
- Samples: 17, all with unique payloads.
- Primary values: 242,062,660.
- Primary bytes: 968,250,640. Range download: 968,268,048 bytes.
- Per-sample values: 14,238,980 (minimum, median and maximum).
- Zero fraction: 0.5017-0.5709. 0.0 is the modal value in every frame.
- Nonzero values: 100 % non-integer, none negative.
- Distinct values per frame: 9,395-10,244.
- Frame mean: 0.565-0.694 (median 0.642). Global range: 0 to 35.744781.
- Median histogram entropy: 5.63 bits. zlib-1 ratio: 0.306-0.339.
- Acquisitions span 2018-11-12 20:35 to 2018-11-15 10:30 and cover three EPU templates.
- Output digest: `01869b5f284a42076cca1b79db401ee1206ff2311605f3dafd532474f1d5f041`.

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **verify.sh.** I re-ran it myself: exit 0. It re-derived every frame from the local ranges, byte-compared the samples, recomputed the statistics and index rows, and matched the pinned output digest.
- **Build locality.** `build.sh` and `verify.sh` use only local files.
- **Download-side checks.** `download.sh` predates the driver's download run. Running its offline `check-frame` path accepted 17/17 local frames against the new whole-frame pins.
- **Bytes: the count x gain model.**
  - Exponents are 0, 126, 127, 128 and 129, with full mantissas and no sign bits.
  - Pixel 1000 is `0x3f83c534` in frame 0 and `0x4003c534` (exactly 2x) in frame 12.
  - In a 400k-pixel window, 399,783 of 399,846 pixels with two or more nonzero hits are exact integer multiples of one per-pixel gain across all 17 frames. The 63 exceptions are a contiguous defect-corrected patch.
- **Bytes: no near-duplicates.** Frame pairs are equal at about 40 % of positions, mostly coincident zeros, as expected for independent Poisson exposures.
- **Interleave advisory (lag 5, ratio 0.398): false positive.**
  - In mid-frame windows, the median |d| at lags 1-10 is flat (0.984-0.985), and so are P00 and P11.
  - P11 equals the independence value, and vertical neighbours behave the same way.
  - The low ratio comes from the screen's median sitting on the knife-edge of a zero-inflated bimodal difference distribution.
  - The source is a single-channel MRC raster.
- **Fill.** No fill warning (mode share 0.56). The zeros are genuine zero-count pixels.
- **Rights.** I confirmed the CC0 sentence in the downloaded FAQ and found no entry-level licence field in the entry JSON. There are no credentials in any script and no personal data in the samples.
- **Novelty.**
  - By type, instrument and archive: the only same-type family is the 8-bit 10511 raw-count family.
  - No recipe, registry row or ledger row uses entry 10428 apart from this candidate.
  - Downstream 32-bit has no counting-mode frames.
  - `novelty.py --url` crashed on a malformed bracketed URL in some other recipe (tooling bug, unrelated to this candidate), so I ran the URL and term search by grep instead.
- **Breadth.** Strict v2 STRONG: nearest family nd:bike_windspeed at fdist 0.59, no clone.
- **Volume.** 17 samples is set by the 1 GB cap on 57 MB natural frames; cropping would be tiling. Download and kept bytes are about 1:1.
