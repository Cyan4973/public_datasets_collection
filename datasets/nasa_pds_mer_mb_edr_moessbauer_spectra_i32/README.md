# MER MIMOS II Moessbauer EDR spectra (int32, native 24-bit)

Raw 57Fe Moessbauer count spectra from the MIMOS II spectrometers on the Mars
Exploration Rovers Opportunity (MER-1/MER-B) and Spirit (MER-2/MER-A). The
source is the PDS3 EDR archive at the PDS Geosciences Node
(`mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx`, `mer2-m-mb-2-edr-ops-v1/mer2mb_0xxx`).

## Source and selection

- `index/index.tab` of both volumes lists 2,011 products: 1,079 for MER-1 and 932 for MER-2.
  - The PRODUCT_ID type code `EDR` (1,023 rows: 547 + 476) marks the full
    5-block product: 163,840 bytes, a copy of the instrument memory.
  - `ED5` (988 rows) marks a block-5-only 32 KB product. Per the EDR SIS
    (`document/mb_edr_sis.htm`, sec. 3.2), its single Moessbauer window "is
    for backup (a copy of data from one of main temperature windows) and
    contains no new data". ED5 products are excluded.
- `discover.sh` (metadata only) joins the index rows with the volume MD5
  manifests (`<volume>_260807.md5`) into `sources.tsv`. Each row holds the .dat
  and .lbl URLs and their MD5s.
- `download.sh`:
  - re-derives `sources.tsv` byte-for-byte from the four pinned metadata files
  - fetches all 1,023 `.dat` (167,608,320 bytes) and `.lbl` (~22 MB) files,
    resumably, 4 in parallel
  - checks every MD5
  - parses every label (`scripts/mb.py check`)
- Expected download: about 191 MB, metadata included.

## Layout and decoding

The products are read the way each label describes them; no offsets are
hardcoded:

- `MOESSBAUER_SPECTRA_1`: `AXIS_ITEMS (6,5,512)`, temperature windows 8-13, `START_BYTE 11777`
- `MOESSBAUER_SPECTRA_2`: `AXIS_ITEMS (7,5,512)`, windows 1-7, `START_BYTE 69633`
- element `COUNTS`: `LSB_INTEGER`, 3 bytes; channel 0 of every spectrum is the
  lifetime (drive cycles)

The build reads these values from each label, decodes the 3-byte little-endian
two's-complement integers, and sign-extends them to int32.

| series | role | content |
|---|---|---|
| `mb_backscatter_counts_i32` | primary | per readout, all retained (window, counter 1-4) spectra, channels 1-511, `[n, 511]` |
| `mb_reference_counts_i32` | primary | per readout, all retained (window, counter 5) spectra, channels 1-511, `[n, 511]` |
| `mb_spectrum_lifetime_i32` | auxiliary | channel 0 of each emitted spectrum (backscatter rows, then reference rows) |

Spectra keep the label/file order: SPECTRA_1 first, then SPECTRA_2;
window-major, counter-minor.

### Why two primary series

The four backscatter counters hold the four Si-PIN detectors' 6.4 keV and
14.4 keV backscatter measurements, summed in pairs (SIS sec. 3.2). On Spirit
from sol 461, all counters accumulate 14.4 keV (errata.txt). All four are the
same kind of measurement: backscatter emission spectra with features of a few
percent on a Poisson baseline.

Counter 5 is the reference channel, a transmission spectrum through the
internal reference absorber. On 20 probe products, the median relative line
depth (1 - min/median, spectra with median >= 100) is:

- 0.077 for counters 1-4
- 0.386 for counter 5

That is a different regime, so it is a separate series. The backscatter
counters are not split further (6.4 vs 14.4 keV): they share unit, generation
process and scale range, and splitting them would create sibling clones.

## Retention policy (build and verify)

- Empty spectra (lifetime 0 and all counts 0) are unused windows. They are skipped.
- These spectra are dropped and logged in `filtered/.../build_summary.json`:
  - lifetime <= 0 with non-zero counts (corrupted memory; e.g. window 11 /
    counter 3 of `2B140400585EDR6800N1939N0M1` holds ±8e6 noise with lifetime 0)
  - any negative count
  - positive lifetime with all-zero counts
  - a count spike: max count > 8 × median + 64. These are high-byte memory
    bit-flips, e.g. 0x560000 on a ~100-count baseline in `1B336227743`. Over
    the whole archive, clean spectra reach at most 0.32 of this bound.
- A readout is dropped whole when its invalid spectra are at least as many as
  its valid ones (corrupted memory). Realized only for `2B133516948`: 59
  invalid spectra, and its 6 remaining spectra carry values up to 4.4e6.
- Nothing is patched or clipped.
- Byte-identical readouts would be dropped as duplicates.

## Readouts and near-duplicates

Long integrations span several sols, with one EDR readout per downlink (e.g.
Opportunity sequence `B1AX`, sols 2487-2511). The probes show that channel-0
lifetimes reset between consecutive readouts: window 10 goes 404,898 →
381,966 → 341,871 cycles over three consecutive readouts on sols 2510-2511.
Readouts are therefore separate accumulations, not cumulative snapshots.
Every readout is kept as its own natural product, and no final-readout dedupe
is applied.

Readouts of the same target still have similar spectral shapes, a property of
the material.

## Width honesty

The native storage is 24-bit, and no 24-bit width exists. On the probes:

- Early-mission spectra exceed 65,535 counts per channel (maximum 193,733); about 3% of probe values are above 65,535.
- Late-mission counts are much lower because the 57Co source decayed (half-life 272 d).

So most values fit 17 bits or fewer. The int32 container is the only lossless
standard width for this source; the build summary records the realized
fraction above 65,535.

## Known caveats

- Late-mission Opportunity reference spectra (sols ~2000-2890, 57Co nearly
  decayed) are low-count Poisson data: 16 reference samples have 15 or fewer
  distinct values, and the lowest have counts of 0-4. They are kept as genuine
  measurements; verify only rejects constant spectra or samples with fewer
  than 3 distinct values.

- No velocity calibration and no folding: raw channel order, as stored.
- Not every readout fills every window, so sample sizes vary: backscatter
  4 × 511 to 52 × 511 values, reference 511 to 13 × 511.
- The label errata (FILE_RECORDS=1 in some ED5 labels) only affect ED5
  products, which are not used.

## Scripts

- `discover.sh`: metadata only; regenerates `sources.tsv`
- `download.sh`: pinned, resumable, MD5- and label-validated
- `build.sh` → `scripts/mb.py build`
- `verify.sh` → `scripts/verify_mb.py`, an independent regex label reader and pad-to-int32 decoder that byte-compares every sample and checks the index, the manifest totals, the retention policy and the floors
