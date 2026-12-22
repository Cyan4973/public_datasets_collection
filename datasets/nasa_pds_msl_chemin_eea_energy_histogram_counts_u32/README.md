# MSL Curiosity CheMin EEA all-event X-ray energy histograms, native uint32

These are raw X-ray energy spectra measured on Mars by CheMin (Chemistry and
Mineralogy) on the Curiosity rover. They come from the NASA PDS Geosciences
Node data set `MSL-M-CHEMIN-2-EDR-V1.0` (volume `mslcmn_0xxx`).

CheMin shines a collimated Co-anode X-ray beam through a vibrating powder cell
onto an e2v CCD-224 operated in single-photon-counting mode. For every minor
frame (~30 min, ~180 CCD exposures) the instrument FPGA histograms every
detected event against its measured energy. The SIS describes this as "a
histogram is made of all of the photons detected vs. energy, which amounts to
an X-ray energy-dispersive spectrum of the sample material". The EEA product
type (APID 153 `ChmnEnergyAll`) holds that histogram: 4,096 channels of
big-endian uint32 counts after a 300-byte housekeeping row.

Each sample is the complete `HISTOGRAM` object of one EEA product: 4,096
uint32 values, little-endian, copied unchanged. The unit is counts per energy
channel per minor frame.

## Spectrum shape (probe of 76 kept products, 44 sols)

- channels 0-127: a low-energy pedestal holding 96-99% of the ~30 million
  counts, with per-channel maxima of 0.9-2.3 million (argmax at channel 0-4).
- channels ~128-3,300: the sample XRF lines and the scattered Co K-alpha/K-beta
  tube lines on a decaying continuum, from thousands down to a few counts per
  channel.
- the top ~600-800 channels (roughly channel 3,560 up): exact zeros, above
  the upper energy cut. These are genuine empty channels.
- 467-939 distinct values per histogram. 32-80 channels per histogram exceed
  65,535, so the upper bytes are really used. (Full build: 215-973 distinct
  values, median 830; 0-86 channels above 65,535, and only 1 of the 3,297 kept
  samples stays below 65,536 throughout.)

The scout card said the zeros sit "below threshold". In fact they are at the
top of the energy axis, and the lowest channels carry the largest counts.

## Selection (whole population)

- candidates: every `index/index.tab` row with `PRODUCT_TYPE == CHEMIN_EEA`
  (3,405 rows, 329 sols, sol 27-4926, releases 0001-0043, all APID 153, all
  SCLKs unique). The strict file-name pattern `cm[ab]_<9>eea<11>ch<5>m<1>.dat`
  matches exactly 3,405 `.dat` entries in the volume MD5 manifest. A loose
  `*eea*.dat` grep finds 3,484, but it also hits other product names. EE1
  (`ChmnEnergySingle`, APID 154), EES, the EDA/ED1/EDS diffraction images
  (EDA is the accepted 8-bit `nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8`),
  EFM, ETR, EHK and ECC products are never used.
- exact sizes come from the 329 sol directory listings. One product is
  truncated in the archive: sol 278 `CMB_422137428EEA02780060082CH12331M1`
  is 10,216 bytes, and its volume MD5 matches the short file. It is excluded
  and recorded in `excluded.tsv`.
- result: 3,404 products pinned in `sources.tsv`, 56,792,336 bytes of `.dat`
  plus 25,433,185 bytes of `.lbl` (82,225,521 bytes in total). Unlike the EDA
  recipe there is no per-sol subsetting: the whole population is ~56 MB.

`discover.sh` documents the metadata-only resolution (index, MD5 manifest,
listings). `download.sh` only fetches what `sources.tsv` pins.

## Label quirk

Most EEA labels read `^HISTOGRAM = ("<file>.DAT",16384<BYTES>)`. That is the
histogram size, not its 1-based start byte. Some labels carry the correct
`301<BYTES>`. Both forms are accepted. The offset is taken from the layout:
`RECORD_BYTES` 16,684 = housekeeping `ROW_BYTES` 300 + `HISTOGRAM BYTES`
16,384, with the housekeeping table at record 1. The probe confirms it: read
from byte 300, the histogram has the pedestal at channel 0 and zeros at the
top channels.

## Quality, regime and duplicate policy

Products are dropped and logged in `filtered/<id>/build_summary.json`, never
patched. A product is dropped when:

1. near-empty: total counts < 1,000,000 (tube off or empty readout; the
   sol-84 probe has 166,784 counts). In the full census the 6 dropped
   products have 166,784-873,110 counts and the lowest kept products have
   1,305,648 and 1,805,203, so the cut falls in a gap but not a wide one.
   The dropped near-empty frames still have a standard shape (pedestal share
   0.97-0.99, last non-zero channel 3,204-3,491). They are dropped as
   low-signal readouts, not as a different regime: a judgment call;
2. it has fewer than 3 distinct channel values;
3. non-standard processing mode: channels 0-127 hold < 0.5 of all counts.
   The sol-27 checkout frames have no pedestal (channel 0 = 1), a peak near
   channel 480 and 62M counts, which is a different onboard configuration.
   Standard frames have 0.96-0.99;
4. truncated energy axis: the highest non-zero channel is < 2048. The sol-278
   `CH12331` products re-process sol-273 frames with a ~1,250-channel axis.
   Standard frames end at channel ~3,560-3,660;
5. its histogram is byte-identical to an earlier kept product (re-downlink:
   for example, all sol-3122 `CH00113` products repeat sol 3113);
6. its housekeeping acquisition key matches an earlier kept product
   (re-processed copy: for example, sol 591 repeats sol 587 with different
   counts). The key is `TIME` (BE uint32 at housekeeping bytes 192:196) plus
   `RAW_FRAME_NUMBER` (BE uint16 at 218:220), per `CHMN_EDR_HOUSEKEEPING.FMT`.

The rules apply in that order, in `sources.tsv` order (sol, SCLK). The first
kept occurrence wins. `verify.sh` reimplements every rule independently and
requires the same drop set.

The thresholds of rules 1, 3 and 4 were set from a probe of 107 products
over 50 sols. The standard-mode values are far from them (pedestal share
>= 0.96, last non-zero channel >= 3,566, total >= 14.5M for the shorter last
minor frame of a sequence). The full census in `build_summary.json` (quantiles
plus per-product records) is the check that no standard frame sits near a
threshold.

Consecutive minor frames of one analysis night are spectra of the same cell
with independent counting noise, and the last minor frame of a sequence is
often shorter (about half the counts). Both are natural records and are kept.

## Calibration vs sample cells

Calibration-standard analyses and sample analyses carry the same quantity on
the same detector and processing, and both are kept. The index does not flag
the cell type. `build_summary.json` records, per product, the sequence id,
sol, SCLK, start time, housekeeping `RAW_FRAME_NUMBER`, `SAMPLE_WHEEL_POSITION`,
configuration-bit parameters (P[1], P[24]) and CCD integration time as
auxiliary metadata. These are not emitted as series.

## Source and rights

- Data set: `MSL-M-CHEMIN-2-EDR-V1.0`, volume
  https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/
- Citation (catalog `chemin_edrds.cat`): Vaniman, D., Mars Science Laboratory
  Chemistry & Mineralogy EDR Data V1.0, MSL-M-CHEMIN-2-EDR-V1.0, NASA
  Planetary Data System, 2012.
- Rights: NASA PDS public archive under the NASA SMD scientific information
  policy (https://science.nasa.gov/researchers/science-data/science-information-policy/):
  "It is Science Mission Directorate (SMD) policy, consistent with NASA and
  Federal policies, that information produced from SMD-funded scientific
  research activities be made publicly available." This is the same basis as
  the accepted EDA recipe from the same volume. Access is anonymous HTTPS. The
  volume carries no explicit CC/PD text and no stated restriction.
- Pins: `index.tab` MD5 `d816fba2dd03a1bda0e483710b723cef` (2026-10-30). Volume
  MD5 manifest `mslcmn_0xxx_261207.md5` (sha256 `16a7b102...1f030af41a9a98`).
  `sources.tsv` sha256
  `4acc004853b84decfa7b252e21871c8699a43d0183f6c623c6dc3e2028d8699c`.

## Novelty

The nearest local family is the accepted 8-bit
`nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8`: same PDS volume and
instrument, but a different product file, APID and quantity (2-D
energy-filtered diffraction maps against 1-D all-event energy spectra). It is
also at a different width. The `xrf_spectrum` measurement type exists only at
16 bits (`nasa_pds_m2020_pixl_xrf_histograms_u16`). The nearest 32-bit count
spectra are `nasa_pds_mer_mb_edr_moessbauer_spectra_i32` (high-baseline
absorption dips) and the MAVEN NGIMS mass-scan counts. This recipe is a new
source, not a new modality.

## Scripts

- `download.sh`: resumable curl (`-C -`, `--retry 10`, stall-based speed limit,
  no `--max-time`), 6 in parallel. It checks size and MD5 per file, then runs
  `scripts/eea.py check` (label and layout) on every pair.
- `build.sh`: runs `scripts/eea.py build`. It decodes bytes 300-16,683 as
  4,096 BE uint32 and writes
  `samples/<id>/chemin_eea_all_event_energy_histogram_u32/NNNN_solSSSSS_<product>.u32`
  as LE uint32, plus `index/<id>/samples.jsonl` and
  `filtered/<id>/build_summary.json`.
- `verify.sh`: runs `scripts/verify_eea.py`, which does not import `eea.py`.
  It uses its own label scanner, derives the offset as RECORD_BYTES - BYTES
  (cross-checked with the housekeeping ROW_BYTES), decodes with `array` and a
  byteswap, and byte-compares every sample. It re-derives the duplicate keys
  and checks the index fields, the drop set, duplicate payloads and keys, and
  the manifest totals.

Author-phase breadth check: the recipe was built in scratch from the 107
probed products (76 kept, 44 sols). `tools/autocollect/zlsim.py gate`
(Strict v2) on that build gave the verdict STRONG. The nearest family is
`cftc_legacy_cot_futures_open_interest_u32` at fdist 0.906. There were no
redundant series and no sibling clones. The best depth-3 ratio was 4.77
(top op `zl.delta_int`), the production gap -0.34%, and the mode
(zero) share 0.196. The driver re-runs the gate on the full build.

## Realized scope

Full build of the 3,404 pinned products (2026-12-21):

- **emitted: 3,297 samples, 54,018,048 bytes** (3,297 x 16,384 B; 13,504,512
  uint32 values), across 318 sols, sol 32-4926. One series,
  `chemin_eea_all_event_energy_histogram_u32`.
- **dropped: 107**, listed with their reasons in `build_summary.json`:
  - 51 re-processed or re-downlinked minor frames, matched on the same
    housekeeping (TIME, RAW_FRAME_NUMBER). Sols 492/507 repeat sol 489,
    sols 527/529 repeat sol 509, sol 591 repeats sol 587, and sol 1236
    repeats sol 1229.
  - 30 byte-identical histogram payloads (re-downlinks). Sol 3122 repeats
    sol 3113 and sol 3844 repeats sol 3842.
  - 12 in a non-standard processing mode with no pedestal: 4 at sol 27 and
    8 at sol 301 (`CH12400`, pedestal share <= 0.0008).
  - 8 with a truncated energy axis: sol 278 `CH12331`, last non-zero channel
    1,237-1,257.
  - 6 near-empty: 166,784-873,110 counts, at sols 84, 149, 1513, 2621 (2)
    and 4339.
  - plus 1 product excluded before download because the archived file is
    truncated (`excluded.tsv`).
- **Census of the kept samples** (min / p5 / median / p95 / max):
  - total counts: 1.31M / 29.5M / 30.4M / 31.2M / 35.3M
  - pedestal share (channels 0-127): 0.960 / 0.970 / 0.975 / 0.988 / 0.993
  - last non-zero channel: 3,454 / 3,583 / 3,629 / 3,657 / 3,667
  - zero channels: 571 / 630 / 692 / 776 / 1,608
  - channel max: 63,564 / 1.08M / 1.33M / 1.97M / 2.41M
- **Margins:** the pedestal-share and axis-truncation thresholds sit far from
  every standard frame (0.5 vs 0.960; 2,048 vs 3,454). The 1M total-count cut
  is the only close one (see drop rule 1).
- `zlsim.py gate` (Strict v2) on the full build gives the verdict **STRONG**:
  - nearest family: `cftc_legacy_cot_futures_open_interest_u32` at fdist
    0.9085; next `tr_ood:metadata_count_u32` at 0.936
  - best ratio 4.78 (`zl.delta_int`), production gap +0.4%, mode share 0.184
  - no redundant series and no sibling clones
