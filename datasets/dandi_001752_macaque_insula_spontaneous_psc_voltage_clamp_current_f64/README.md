# DANDI:001752 macaque anterior insula PSC voltage-clamp membrane current (float64)

Whole-cell voltage-clamp membrane current (amperes) of spontaneous and
miniature postsynaptic-current recordings from von Economo and pyramidal
neurons in acute slices of macaque (*Macaca fascicularis*) anterior insular
cortex. Source: Jing, Junzhan and Liu, Rui-Feng (2026), DANDI:001752, published
version **0.260825.0222**, license **CC-BY-4.0**
(<https://dandiarchive.org/dandiset/001752/0.260825.0222>).

One sample = the whole stored `/acquisition/VoltageClampSeries/data` of one NWB
file (one cell recording, 95,893-480,000 values among kept files), copied byte for byte as
native little-endian IEEE float64.

## Source and selection

- Version metadata `api/dandisets/001752/versions/0.260825.0222/`:
  `license: ["spdx:CC-BY-4.0"]`, `access: dandi:OpenAccess`, 84 files, 5
  subjects, 181,662,688 bytes, `variableMeasured`: VoltageClampSeries,
  VoltageClampStimulusSeries.
- `assets.tsv` pins all 84 assets in path order (asset id, path, size,
  dandi-etag, sha2-256, download/S3 URLs, subject, session, recording type
  parsed from the per-asset Session description). It was produced by
  `scripts/psc.py discover` from the versioned listing
  (`assets/?metadata=true&order=path&page_size=1000`). `download.sh` and
  `build.sh` recompute the selection from the live or cached listing and require
  that it matches field for field.
- Subjects and recording types:

  | subject | files | recording (Session description) |
  |---|---|---|
  | Mfa201023 | 7 | spontaneous EPSC, holding at -70 mV |
  | Mfa201030 | 5 | 4 spontaneous IPSC at +20 mV, 1 spontaneous EPSC at -70 mV |
  | Mfa201126 | 21 | 10 spontaneous EPSC, 11 spontaneous IPSC |
  | Mfa210403 | 15 | miniature EPSC with TTX |
  | Mfa250904 | 36 | miniature IPSC with TTX (2025 sessions) |

- All 84 files are downloaded whole (181.7 MB) through
  `https://api.dandiarchive.org/api/assets/<asset_id>/download/`, with the
  public S3 blob URL as fallback. Each file must match its size and DANDI
  sha2-256. Fetching the 36 Mfa250904 files (74.7 MB) means the bytes decide
  their exclusion, not the subject prefix.

## Decode

The HDF5 reader is the accepted standard-library `nwb_hdf5.py`. It is imported
from `datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/`,
the same way `dandi_000217` does. `psc.read_layout` requires:

- `/acquisition` holds exactly one member, `VoltageClampSeries`
  (neurodata_type `VoltageClampSeries`, namespace `core`);
- `data` is 1-D, contiguous, unfiltered `H5T_IEEE_F64LE`, with unit `amperes`,
  conversion 1.0 and offset 0.0 (resolution reads 1000.0 and is recorded only);
- `starting_time` is a scalar f64 (rate attribute 1000.0, unit `second`);
- `gain` is a scalar f64 (1.0) and `electrode` is a soft link.

Any other layout is fatal. The data span starts at byte 156,568 in every probed
file. A self-test against the LINDI reference for asset `aa387566` gives offset
156,568, 960,000 bytes, 120,000 values. `/stimulus/presentation/VoltageClampStimulusSeries`
(the 3-value command waveform) is never read.

## Value policy (per recording, identical intent in build and verify)

A recording is excluded whole (never patched or trimmed) unless all of these
hold:

- N >= 60,000 and every value is finite;
- every value satisfies |v| < 1e-7 A;
- at least 256 distinct values, and the top value holds at most 50% of samples;
- **distinct values are at most 50% of N** (ADC levels repeat; unquantized
  floats are nearly all distinct);
- **ADC step**: the smallest gap between sorted distinct values that holds at
  least 1% of all gaps (gaps equal to 1e-6 relative). It is refined to
  `(max - min) / round((max - min) / gap)` and must lie within 1e-17..1e-12 A;
- **at least 99% of values** satisfy `|(v - min)/step - round(.)| < 1e-3`;
- at most 1% float32-exact values;
- the whole-array, first-10,000-value and last-10,000-value SHA-256 are all
  unseen among earlier kept recordings.

`verify_psc.py` re-derives the policy with separate code (`struct.iter_unpack`
and its own counting). It infers the step from the **smallest** gap rather than
the most frequent small gap, and that step must equal the build's step to 1e-6
relative. At least 40 recordings must survive.

### Expected scope (prefix probe, 2026-12-24)

A range probe read the first 8,000 values of every file's data span. All 48
files of subjects Mfa201023, Mfa201030, Mfa201126 and Mfa210403 were 100% on a
per-file lattice, with steps from 5.2e-16 to 3.3e-14 A and 0% float32-exact
values. All 36 Mfa250904 files were all-distinct with smallest gaps of about
1e-20 A, i.e. no lattice. One whole Mfa250904 file has 150,793 distinct values
out of 180,959, 16.7% float32-exact. It is a different processing regime and is
excluded by the distinct-share rule.

### Realized scope (full build, 2026-12-24)

The full build read all 84 files. All 48 lattice files are kept, each 100% on
its lattice, with steps from 5.23e-16 to 3.32e-14 A and 1,958-50,237 distinct
values per file. All 36 Mfa250904 files are excluded as "not an ADC lattice":
their distinct values are 83-100% of N. Realized output:
**48 samples, 12,193,679 values, 97,549,432 bytes**, with 95,893-480,000
values per sample. The minimum length was lowered from 100,000 to 60,000 after
the first build. That threshold had wrongly dropped one normal, fully on-lattice
sIPSC recording (Mfa201126_obj-1qoizw2, 95,893 values).

## What the lattice is (honest reading)

In the three whole lattice files probed, `(max - min) / step` is exactly
65,533 codes, and both extreme codes are single isolated samples. So the
per-file lattice looks like a 16-bit quantization **scaled to each trace's
range** (for example int16 storage at export), not a fixed amplifier gain. This
explains why the step varies 60-fold between files. Within a file the values
are exact affine images of 16-bit codes, with a non-dyadic step and offset.
None are float32-exact, so float32 would not be lossless, and re-encoding as
integer codes would be a local numericization. They are emitted as stored.
This is the same treatment as the accepted `dandi_000217` sniff voltage, whose
lattice is fixed across sessions. Here the step and offset change per file, so
the family is "16-bit-lattice float64 per recording" with a per-recording scale.

The holding current differs between recording types: inward (negative) at
-70 mV for EPSC and mEPSC, outward (positive, up to about 1.6e-9 A) at +20 mV
for IPSC. It is still one quantity (membrane current in A) from one rig and one
export chain, with PSC events riding on a baseline, and is not split.

## Novelty

`novelty.py --terms 001752 insular postsynaptic voltage_clamp` finds only
`dataverse_yiqibu_voltage_clamp_current_i16`, the accepted 16-bit raw ABF ADC
codes of mouse voltage-clamp current, and its downstream mirror
`voltage_clamp_im_i16`. There is no 64-bit voltage-clamp family. This recipe is
new content in a known modality (patch-clamp current) at a new width and
representation, from a different source, species and lab. The nearest 64-bit
lattice families are `dandi_000217` sniff voltage (one fixed lattice, about
7,800 codes) and the battery-voltage lattice families. Strict v2 (`tools/autocollect/strict_v2.py gate`, build phase, 2026-12-24)
returned verdict OK. The nearest neighbour is the NOAA OCS MBES sounding depth
(fdist 0.347, d_bf 0.42), followed by the Galileo omega-dot ephemeris
(fdist 0.457). Best depth-3 ratio is 5.69 (top op `tokenize_numeric_sorted`),
the production gap is +0.05%, and there are no fill or interleave warnings.
`dandi_000217` and the battery-voltage lattice families are not among the
ten nearest.

## Files

- `download.sh`: metadata and license checks, then 84 whole-file fetches
  (curl `-C -`, stall-bounded) with size and sha256 checks, then the inventory.
- `build.sh`: self-test, cached metadata check, decode, policy, then samples,
  `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh`: self-test, then the independent re-derivation, byte comparison,
  index fields and manifest counts.
- `scripts/psc.py`: selection, layout, policy and build.
  `scripts/verify_psc.py`: independent verifier. `scripts/psc_selftest.py`:
  synthetic NWB/HDF5 self-test, covering structural and value rejections and
  decoy stimulus series.
- `assets.tsv`: the pinned selection.
