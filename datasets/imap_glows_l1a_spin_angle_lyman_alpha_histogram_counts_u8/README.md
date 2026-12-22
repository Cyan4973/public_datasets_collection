# IMAP GLOWS L1A histograms: per-spin-angle Lyman-alpha photon counts (uint8)

Onboard-accumulated Lyman-alpha (121.6 nm) photon counts from GLOWS (GLObal
solar Wind Structure), the spinning (4 rpm), non-imaging, single-pixel
helioglow photometer on NASA's IMAP (Sun-Earth L1, launched 2025-09-24).
GLOWS's line of sight sweeps a 75-degree-radius circle on the sky every spin.
Onboard, the channeltron counts go into 3600 spin-angle bins of 0.1 degree,
summed over a block of 8 spins (about 2 minutes), in 8-bit bin counters. The
values come from the Level-1A histogram product `imap_glows_l1a_hist` of the
IMAP Science Data Center (SDC). Each sample holds every kept histogram block of
one spacecraft pointing (one "repointing" file, about one day, about 720
blocks).

| | |
|---|---|
| Series | `lyman_alpha_spin_angle_histogram_counts_u8` (primary, `native_numeric`, uint8, values 0..255) |
| Natural record | one L1A hist CDF per pointing |
| Sample layout | kept blocks in stored order × 3600 bins in stored order (block-major) |
| Pinned pointings | 66 (every 3rd of the 198 released science-HV pointings 128..326, 2026-01-17..2026-07-30) |
| Download | 174,247,854 bytes (66 files, 1.41-2.80 MB) plus the query listing and two license pages (174,643,714 bytes on disk) |
| Realized primary output | 64 samples, 45,239 blocks, 162,860,400 uint8 values = bytes (median 2,595,600 per sample, range 253..726 blocks); pointings 138 and 174 yield no sample (every block is_overexposed) |

## Source and access

- Query: `https://api.imap-mission.com/query?instrument=glows&data_level=l1a&descriptor=hist`.
  On 2026-12-22 it listed 619 released files, all major version 1 (minor
  versions `v001.0002`..`v001.0010`), for 255 pointings: repointing 47..326,
  with 100..123 and 210 absent. Start dates run 2025-11-13..2026-07-31.
- Download: `https://api.imap-mission.com/download/<file_path>` answers with a
  302 to a presigned public S3 URL that expires after 24 h. `download.sh`
  always requests the API path with `curl -L`, so resumed runs get a fresh URL.
  The target refuses HEAD, so the liveness check is a one-byte range GET. The
  S3 ETag is the single-part MD5; this was checked against `md5sum` on 13
  probe files. `sources.tsv` pins it together with the size.
- `discover.sh` + `scripts/discover.py` regenerate `sources.tsv`:
  - keep released `.cdf` files of major version 1;
  - take the highest minor version per repointing (no pointing mixes versions);
  - keep repointing ≥ 128, the science-HV era (see below);
  - sort by repointing and keep every 3rd, starting at index 1 (content-blind);
  - capture sizes and ETags with paced one-byte range GETs.

  `download.sh` does not run discovery. It checks the SHA-256 of `sources.tsv`
  (`1fa7cd78...`). It re-fetches the query listing (paced retries, valid JSON
  required) and requires every pinned file to still be listed with
  `released: true` and the pinned version. Newer minor versions are reported
  but not used. Each file must match its size and MD5 and pass the structural
  CDF check before the `.part` file is renamed.

The pinned files carry minor versions v001.0003..v001.0010. These are
different SDC reprocessing runs of the same L0 packets. L1A histograms are the
raw onboard counts, so the version does not change the counts.

## License

CC0-1.0, under the NASA Science Data license
(<https://science.data.nasa.gov/about/license>): "Unless the data file is
marked with a restrictive notice or license, data that is provided from a
NASA-led mission including observations, engineering, calibration, and
auxiliary data are licensed as Creative Commons Zero. There are no
restrictions on the usage of these data."

- IMAP is a NASA Solar Terrestrial Probes mission (in-file
  `Project = STP>Solar Terrestrial Probes`).
- The SPASE record of an IMAP MAG product lists `CC0-1.0`. This is supporting
  evidence only: there is no SPASE record for GLOWS.
- The in-file `Rules_of_use` ("All IMAP data products are publicly released and
  citable for use in publications...") is not a restrictive notice.
- `Acknowledgement` asks for a DOI-based citation and credit to the IMAP PI
  (D. J. McComas, Princeton, contract 80GSFC19C0027). This is an attribution
  courtesy, recorded in the manifest citation. `glows_hist.py` pins both texts
  exactly, so a changed notice fails validation.
- The basis is the same as for the accepted IMAP recipes
  (`imap_glows_l1a_de_photon_subsecond_ticks_u32`,
  `imap_codice_hi_direct_event_ssd_energy_u16`,
  `imap_idex_l1a_tof_high_waveform_u16`).

## Decode

The files are CDF v3 with the little-endian IBMPC encoding, row-major, and
per-variable GZIP compression (CPR type 5, ~10 records per CVVR, ~72 CVVRs per
file). `scripts/cdf3.py` is the accepted CDF reader of the GLOWS DE recipe;
only its docstring changed.

| variable | CDF type / dims | role |
|---|---|---|
| `histogram` | CDF_UINT2 [3600], FILLVAL 65535, VALIDMIN 0, VALIDMAX 255 | emitted (as uint8) |
| `is_generated_on_ground` | UINT1 | block policy |
| `number_of_bins_per_histogram` | UINT2 | block policy (3600 in all probed science blocks) |
| `number_of_spins_per_block` | UINT1 | block policy (8; 1 during the monthly HV test) |
| `flags_set_onboard` | UINT2 | block policy (10 onboard flag bits) |
| `number_of_events` | UINT4 | block policy (must equal the bin sum; held in every probed block) |
| `hv_voltage_average` | UINT4 (encoded) | block and pointing policy |
| `epoch` | TT2000 | index only |

### Why uint8 is the native width

- The SDC declares `VALIDMAX = 255` for `histogram`. The CDF_UINT2 container
  exists only to hold FILLVAL 65535 for unused bins, which appear in blocks
  with fewer than 3600 bins.
- Onboard flag bit 4 is `is_overexposed`: "at least one bin overexposed"
  (imap_processing `BAD_TIME_FLAG_NAMES`, L1B algorithm documentation).
- The counters wrap modulo 256 when overexposed. In the first build, every
  block of pointings 138 and 174 carried flag 16 or 80, as did 470 of the 723
  blocks of pointing 141 and 5 blocks of 295. In those blocks the bright-source
  bins (e.g. bins 2789-2800 in 138, 2470-2482 in 174) read like
  `253 240 21 0 31 241 251 245`: counts above 255 that wrapped, with 0s and 255s
  mixed into a bright run. These are the only zeros at science HV.
- Unflagged blocks reach exactly 255 without wrapping. In the kept blocks of
  141 and 295, the bright regions peak at 255 and never fall below 153. So 255
  is a legitimate count, and >255 is what the flag marks.
- A kept value above 255 fails the build.

### Onboard flag bits (imap_processing L1B documentation)

| bit | name | policy |
|---|---|---|
| 0-3 | PPS / time status / spin phase / spin period missing | drop block |
| 4 | is_overexposed (a bin exceeded 255 and its 8-bit counter wrapped) | drop block |
| 5 | is_direct_event_non_monotonic (a direct-event flag) | keep |
| 6 | is_night (~40-50 blocks at the start of every pointing) | keep |
| 7 | is_hv_test_in_progress (monthly gain test) | drop block |
| 8 | is_test_pulse_in_progress | drop block |
| 9 | is_memory_error_detected | drop block |
| 10-15 | undefined | drop block |

`is_night` blocks have count levels similar to unflagged blocks (night vs
unflagged mean counts per bin in the probes: 76.1 vs 83.7, 78.2 vs 81.6, 81.9 vs 81.7, 80.9 vs 80.6), so they are
kept consistently rather than cut by a flag that only marks the first ~45
blocks after each repointing.

### Block policy (identical in build and verify, in this order)

1. `generated_on_ground`: is_generated_on_ground ≠ 0.
2. `bins_not_3600`: number_of_bins_per_histogram ≠ 3600.
3. `spins_not_8`: number_of_spins_per_block ≠ 8.
4. `onboard_flag`: any flag bit other than 5, 6 (bit 4, overexposed, drops the
   block: its bright bins hold counts modulo 256, not counts).
5. `event_sum_mismatch`: the sum of the 3600 bins ≠ number_of_events.
6. `hv_off_mode`: hv_voltage_average more than 8 encoded units from the
   modal value M of the blocks passing 1-5 (ties → smallest). In probe
   pointing 181 (2026-03-10) this removes 6 HV ramp blocks around the monthly
   gain test. They have encoded HV 565 / 633 / 1474 and are partly all-zero,
   and the onboard flags do not mark them.

Fatal: a kept bin above 255.

### Pointing policy

A pointing yields no sample unless all of these hold:

- at least one block passes the block policy (`too_few_blocks`; pointings 138
  and 174, where every block is overexposed);
- M ≥ 1600 (`commissioning_hv`);
- at least 200 blocks are kept (`too_few_blocks`);
- at most 0.1% of the kept bins are 0 (`zero_fraction`).

Dropped pointings are recorded in `filtered/<id>/ingest_stats.json`.

Realized drops over the 66 pinned pointings: 2 pointings (138, 174,
`too_few_blocks`). In the 64 kept pointings: 480 `onboard_flag` blocks (470 in
pointing 141, which keeps 253 blocks; 5 in 295; 5 in 301) and 129 `hv_off_mode`
blocks. Of those, 125 are in pointing 301 (2026-07-06), where the HV was
raised from 1617 to 1694 mid-pointing: its 592 kept blocks are at the mode,
1694, and the 125 earlier blocks at 1617 are dropped. No block was dropped for
ground generation, bin count, spin count or event sum. The output contains no
zeros and 46 bins at 255 (42 in 141, 4 in 295).

### Why the commissioning period is excluded

The channeltron high voltage settings, by pointing:

| pointings | dates | encoded HV | mean counts per bin |
|---|---|---|---|
| 47..66 (probed 60, 66) | 2025-11-13..2025-12-02 | 1349 | ~25-35 |
| 67..79 | 2025-12-03..2025-12-15 | switch from 1349 to 1426 (not probed) | – |
| 80..126 (probed 80, 90, 95, 99, 124, 126) | 2025-12-16..2026-01-14 | 1426 | ~25-40 |
| 127 | 2026-01-15 | HV test (DE recipe) | – |
| 128 onward | 2026-01-16 onward | 1617-1618 | ~80 |
| 326 | 2026-07-31 | 1693-1694 | ~80 |

The low-HV pointings are a different gain and scale regime. The screener also
saw pointing 47 (2025-11-13) as 24% zeros. Selection therefore starts at
pointing 128, and the `commissioning_hv` rule guards the boundary.

## Probe results (13 downloaded files, outside the pinned set)

| pointing | date | HV | blocks kept | min / max | zeros | decision |
|---|---|---|---|---|---|---|
| 60, 66 | 2025-11-26, 12-02 | 1349 | – | 8/74, 5/56 | 0 | commissioning_hv |
| 80, 90, 95, 99, 124, 126 | 2025-12-16..2026-01-14 | 1426 | – | – | – | commissioning_hv |
| 128 | 2026-01-16 | 1617 | 719/719 | 27/196 | 0 | sample |
| 131 | 2026-01-19 | 1617 | 720/720 under the author-phase policy | 0/255 | 1 | sample (its 3 flag-16 blocks, the source of the 0, are now dropped) |
| 181 | 2026-03-10 | 1617 | 680/943 | 12/199 | 0 | sample (254 1-spin + 3 HV-test-flagged + 6 HV-ramp blocks dropped) |
| 252 | 2026-05-18 | 1617 | 721/721 | 37/145 | 0 | sample |
| 326 | 2026-07-31 | 1694 | 721/721 | 18/168 | 0 | sample |

Byte statistics of the 252 sample:

- order-0 entropy 5.62 bits;
- zlib-9 ratio 1.41, xz ratio 1.49.

## Verification

`verify.sh` runs `scripts/verify_samples.py`. That script has its own CDF
walker, uses the `gzip` module and `struct.iter_unpack`, and shares no code
with the build. It:

- re-derives every pointing and checks it byte for byte against the sample;
- checks that its pointing-drop reasons match the build's;
- checks every index field, with min/max/zero/distinct/255 counts taken from
  the stored uint8;
- rejects degenerate samples: fewer than 30 distinct values, one value above
  10%, max below 50, mean below 10, a partial block, or one value filling at
  least 80% of the series;
- checks the floors, the 1 GB cap and the manifest totals.

`scripts/selftest.py` runs first in all three scripts. It builds synthetic
GLOWS-hist-shaped CDFs (240 blocks of 3600 UINT2 bins over 4 GZIP CVVRs under
a nested VXR and a VXRnext chain) and checks:

- byte-exact output on both paths;
- all 6 block-drop reasons, including a 225-bin block with FILLVAL in the
  unused bins;
- that allowed flags (32/64), a 255 bin in an unflagged block and an HV
  exactly 8 units off the mode are kept, and that overexposed blocks (16/80)
  are dropped;
- 3 pointing drops;
- 10 rejection cases: a kept 256, a kept 65535, whole-file compression,
  truncation, and changed version / Rules_of_use / Acknowledgement / VALIDMAX.

## Novelty and nearest families

- There is no GLOWS histogram recipe, registry row or ledger entry. The only
  GLOWS recipe is `imap_glows_l1a_de_photon_subsecond_ticks_u32`. It uses a
  different SDC product (`de`): per-photon 2 MHz sub-second clock ticks, a
  timing quantity, at 32 bits. The same photons are seen, but the histogram
  binning is done onboard, and the hist files are a separate product, not the
  DE files re-sliced.
- No 8-bit IMAP recipe exists. The other IMAP recipes are CoDICE-Hi SSD
  energies and IDEX TOF waveforms (both 16-bit).
- Strict v2 (`zlsim.py gate` on the realized build): verdict OK, no redundant
  series, no sibling clones. Best ratio 1.391 (`zl.range_pack`). The nearest
  family is `tr_ood:mxene_aerogel_microct_slice_u8` (fdist 0.174, d_bf 0.103),
  then `ncei_digisonde_au930_16c_channel_amplitude_u8` (0.204) and
  `nasa_pds_magellan_fmidr_sar_u8` (0.207, d_bf 0.032). The margin over the 0.15
  fdist threshold is moderate (the screener probe gave 0.166).

## Caveats

- The stream is Poisson scatter (mean ~80) around a smooth per-bin profile
  that repeats every 3600 values. Generic u8 codecs see it as noisy
  mid-entropy bytes (H0 ≈ 5.6 bits). Its distinctive structure is the
  3600-periodic profile.
- Per-pointing scale varies with sky geometry: the mean is ~80 counts, but the
  maximum ranges from 139 to 255 across the samples. This is the same unit, gain
  regime and generation process.
- `hv_off_mode` and `event_sum_mismatch` are the recipe's own consistency
  rules. The SDC does not flag those blocks.
- The data are young (ground software 1.0.38.post7). Newer minor versions may
  appear; the recipe pins the versions listed on 2026-12-22.
