# STEM-Bank-26 high-loss EELS spectrum images — float32

Electron energy-loss spectroscopy (EELS) spectrum images from the
STEM-Bank-26 archive (Hollyer, Stach et al., arXiv:2610.36086, 2026). The
archive holds 2019–2024 analytical STEM sessions; all 70 selected cubes were
recorded at 200 kV on a JEOL NEOARM (69 tagged `NEOARM_HR`, one untagged),
mostly battery electrolytes, SEI, catalysts and oxides. In an EELS spectrum
image the probe rasters a Y × X grid. At each position a Gatan GIF Quantum
spectrometer with an UltraScan 1000 (US1000FTXP) CCD records a spectrum of
energy lost by the transmitted electrons. In dual-EELS mode the same
acquisition yields a low-loss cube and a high-loss cube. This recipe takes
only the **high-loss** cube: 2048 channels at 0.25 eV/channel, a 512 eV
window placed by the operator over core-loss ionization edges (Li K, C K,
O K, F K, transition-metal L, and others) on a power-law background.

Each sample is one complete spectrum image. It is the DigitalMicrograph
float32 `Data` array of one DM4 file, copied unchanged, in native DM order:
scan X varies fastest, then scan Y, then energy (C-order shape
`[2048, Y, X]`).

## Licence

The bucket has no README or LICENSE at its root. The dataset paper,
arXiv:2610.36086v1, section 5 "Availability", says: "The full dataset and
codebase is available at https://huggingface.co/buckets/ghollyer/STEM-Bank-26
and at the Materials Data Facility (https://www.materialsdatafacility.org/)
under a CC BY 4.0 license." The arXiv page for the paper itself is also
marked CC BY 4.0. `download.sh` re-fetches the arXiv HTML and fails if that
sentence is missing. Attribution: cite arXiv:2610.36086 and the bucket.

## Scope and selection

The authors' inventory
`_archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv` lists
7,698 EELS spectrum images. 2,492 are titled
`EELS Spectrum Image (high-loss)`. 1,086 of those are at 0.25 eV/channel,
and 989 of the 1,086 are 3-D `2048xYxX` float32 cubes. (The card's two
figures, 989 and 1,086, are both correct but count different things.) Rule,
in `scripts/stembank.py`:

1. title `EELS Spectrum Image (high-loss)`, dispersion `0.25`, float32,
   shape `2048xYxX` (excludes low-loss partners, single-range
   `EELS Spectrum Image`, `(aligned)` and binned derivatives, and other
   dispersions);
2. 400 ≤ X·Y ≤ 2000 scan positions. The floor (the area of a 20 × 20 map) is
   on the scan-position count, not on each side: it drops line scans and tiny
   maps, but 9 selected cubes have a short side of 13-19 (e.g. 2048×13×36,
   2048×19×22). The ceiling bounds the total near 0.6 GB.
3. drop paths or session keys containing personal-name tokens (first names
   or surnames used as folder names). This removed 84 of the 989 cubes,
   leaving no names in pins, index or samples.
4. require HQ dark correction applied. The inventory does not record this,
   so `discover.sh` range-GETs the last 64 KB of each of the 235 candidates.
   The cube's ImageTags follow its Data, so the flag is in that tail.
   223 candidates have it, 12 do not. The 12 were acquired without the HQ
   dark reference, so their values are plain integer counts: a different bit
   regime. One example, at 2000 eV loss, has only 597 distinct values. The
   result is `scripts/tail_probe.tsv`. `build.sh` re-checks the flag with a
   full DM4 parse.
5. one cube per acquisition session (`session_key`): the smallest qualifying
   one, ties broken by path.

Result: **70 samples from 70 sessions**, acquired 2019-08 to 2024-03
(1 / 9 / 24 / 32 / 4 per year for 2019 / 2021 / 2022 / 2023 / 2024). Scan
grids hold 400 to 2,000 positions (shapes from 13 × 36 to 72 × 24). The
recipe emits 154,480,640 values, 617,922,560 bytes (median 2,127,872 values
per sample) from 649,924,939 downloaded DM4 bytes. Spectrometer energy-loss
offsets in the selection range from 53 eV to 1839 eV (median 284 eV, the C K
edge). The calibrated first channel sits about 50 eV below the offset, so the
windows start between 3 eV and 1789 eV. Thirteen of the 70 windows start
below 50 eV and therefore cover the plasmon region rather than only core-loss
edges; they are still the high-loss half of the dual-EELS pair.

All 235 probed candidates share one detector (US1000FTXP) and one
spectrometer (GIF Quantum Summit), with `Processing = Gain Normalized`.
Within the selection, three things still vary: the energy window (which
edges, and therefore how steep the background is), exposure time, and count
level. Typical maxima run from hundreds to tens of thousands of counts.

## Values

The stored values are gain-normalized CCD counts minus an averaged float
dark reference, one per channel. Within one energy plane every pixel
therefore shares the same fractional part (for example x.3738 for every
pixel of channel 1000). The integer parts carry the counts. Negative values
are legitimate dark-subtracted noise. The recipe keeps the values exactly as
stored: no de-offsetting, rounding or rescaling. The mantissa is therefore
semi-quantized. This structure is real, and a compressor can exploit it.

## Decoding

DM4 is a tag tree. Structure fields are big-endian, with u64 tag lengths;
values are little-endian (header flag 1, which is required).
`scripts/dm4.py` is the pure-stdlib walker from the accepted
`empiar_10994_sbfsem_bsed_slices_u16` recipe, extended to N-D `ImageData`
and to tag names containing `/`. Each file has two ImageList entries: an
RGBA 2-D thumbnail (DataType 23) and the cube (`Dimensions [X, Y, 2048]`,
DataType 2, array `[20, 6 (float32), X·Y·2048]`). The validator requires all
of the following:

- exactly one 3-D image, with `Dimensions [X, Y, 2048]` matching the
  inventory shape;
- image Name `EELS Spectrum Image (high-loss)`;
- energy calibration 0.25 eV/channel in `eV`, and
  `EELS Spectrometer/Dispersion (eV/ch) = 0.25` when that tag is present;
- `HQ Dark Correction/Applied = true`;
- `Is dual acquire low-loss` false when present, and `Meta Data/Signal = EELS`;
- all values finite, at least 1,000 distinct values, and modal fraction at
  most 0.5.

The decoder was checked on three real files: 2048×8×6, 2048×20×20, and a
2048×23×23 non-HQ cube that the rule now excludes. Energy is the slowest
axis: the mean |Δ| between neighbouring energy channels is about
half that between neighbouring pixels. `selftest` writes synthetic DM4 files
(thumbnail plus cube, energy-major layout) and checks byte-exact extraction,
the element ordering, and rejection of each of these: low-loss flag, missing
or unapplied HQ dark correction, wrong dispersion or axis scale, wrong
title, NaN, constant data, wrong shape, and truncation. It also exercises
the selection rule and the tail heuristic.

## Access

The bucket API is public and anonymous. `discover.sh` regenerates the pins.
It fetches the inventory, probes the candidate tails, lists each selected
file's folder with the tree API (cursor `Link` pagination), and writes
`scripts/pins.tsv` with bucket path, size and `xetHash`. The bucket exposes
no whole-file SHA-256, only Xet Merkle hashes.

`download.sh` does the following:

- checks the sha256 of the pinned inventory CSV, and checks that the
  selection rule plus `tail_probe.tsv` reproduces `pins.tsv` exactly;
- sends a HEAD to each file's `/resolve/` URL and requires a 302 with
  `x-xet-hash` and `x-linked-size` equal to the pins;
- downloads through the same `/resolve/` URL with `curl -L -C -`, so the
  signed CDN URL is re-resolved on every attempt and never pinned;
- validates each DM4 fully before moving it into place;
- records whole-file and payload SHA-256 in `source_inventory.json`.

## Files

- `discover.sh`: metadata-only regeneration of `scripts/tail_probe.tsv` and
  `scripts/pins.tsv`
- `download.sh`, `build.sh`, `verify.sh`: the standard contract, with logs
  under `.data/logs/<id>/`
- `scripts/stembank.py`: selection, validation, build and verify
- `scripts/dm4.py`: the DM4 reader

Output: `.data/samples/<id>/eels_highloss_si_f32/sfidNNNNNN.f32` (named by
the inventory `source_file_id`), and `.data/index/<id>/samples.jsonl` with
the shape, energy start, spectrometer offset, detector, statistics,
SHA-256 and source pin for each sample.

## Caveats

- The licence grant is in the paper, not in a file inside the bucket.
- The energy window differs between samples. The material (one detector,
  one dispersion, the same processing) is homogeneous, but the spectral
  shape is not.
- Spectrum-image order is DM-native, energy-plane-major. A spectrum-major
  transpose would be a local re-layout and was deliberately not applied.
