# DANDI:000168 loose-seal cell-attached pipette voltage float64 development

## Outcome

Accepted `dandi_000168_gcamp8_loose_seal_cell_attached_voltage_f64` from the
DANDI:000168 draft (Rozsa, Liang, Zhang, Hasseman, Kolb, Looger, Svoboda; HHMI
Janelia GENIE). This is the ground-truth dataset for the jGCaMP8 calcium
indicators. While a two-photon microscope images one mouse V1 layer 2/3 neuron,
a glass pipette in loose-seal (cell-attached, extracellular) contact records its
spikes through a Multiclamp 700B in current-clamp mode.

This family is distinct from the accepted 64-bit DANDI electrophysiology
families:
- `dandi_001261` holds whole-cell intracellular membrane potential.
- `dandi_001752` holds voltage-clamp PSC current.
- `dandi_000217` holds sniff-thermistor voltage.

Locally, extracellular ephys exists only at 16 bits. This is the first
extracellular pipette-voltage family at 64 bits, labelled new content in a known
modality, not a new modality.

## Source and rights

- Source: DANDI:000168, draft version, status Valid, last modified
  2023-06-20T00:56:23Z, never published, embargo OPEN.
- Contents: 170 NWB assets (1,379,111,602,445 bytes) from 30 animals in 5 sensor
  groups.
- License: CC BY 4.0. The version metadata declares
  `"license": ["spdx:CC-BY-4.0"]` and `dandi:OpenAccess`; all 170 assets are
  OpenAccess.
- Pinning: every used asset is pinned in `recordings.tsv` by asset id, blob id,
  size, DANDI sha2-256 and etag. Every S3 byte range must return the exact
  Content-Range and the pinned ETag.

## Shape and conversion

- **Natural record.** One sample is the complete stored
  `/acquisition/loose seal recording for movie <M>/data` array of one
  CurrentClampSeries.
- **Layout.** Each array is a contiguous, unfiltered, 1-D H5T_IEEE_F64LE dataset
  holding 8.1–9.0 M values (about 160–180 s at 50 kHz).
- **Location and validation.** The accepted pure-stdlib HDF5 reader
  (`nwb_hdf5.py`) walks range-fetched 8 KiB metadata blocks to locate each
  array. It requires:
  - neurodata_type CurrentClampSeries;
  - unit volts and conversion 1.0;
  - gain 0.02 and rate 50 kHz;
  - the pinned length and address.
- **Fetch and output.** download.sh range-fetches exactly 8 × N bytes, and
  build.sh writes them unchanged.
- **Excluded:** VoltageClampSeries recordings, stimulus series and the movies.
- **Selection rule (deterministic, author-time).** Round-robin over the sensor
  groups. Within a group, animals are taken by ascending ANM number, and for
  each animal the first CurrentClampSeries is used.
- **Why 13 samples.** Whole recordings are about 67 MB and must not be tiled, so
  13 recordings is the cap-bound count under 1 GB.

## Accepted output

- Primary samples: 13 (13 distinct animals: jGCaMP8s 3, jGCaMP8m 3, jGCaMP8f 3,
  jGCaMP7f 2, XCaMPgf 2)
- Primary values: 109,722,111
- Primary bytes: 877,776,888
- Sample length: 8,093,781 to 9,007,360 values (median 8,356,224)
- Value range: −21.79 mV to +10.08 mV
- Distinct levels per recording: 54 to 686
- Maximum top-value share: 0.1738
- Float32-exact values: 0
- Lattice: v = (k + 0.4213) × 3.2889604e-5 V in all 13 recordings
- Strict v2: STRONG
  - depth-3 best ratio 25.37
  - production gap −1.5%
  - nearest family `noaa_coops_air_temperature` f64 at fdist 0.4713

## Judge checks

- **Gate.** `gate.py` returned PASS with no warnings.
- **verify.sh.** I ran `verify.sh` myself and it returned OK, including the
  independent HDF5 walk and the byte comparison with the source spans.
- **Shared code.** `nwb_hdf5.py` and `range_lib.sh` match the accepted copies
  except for docstrings and USER_AGENT (checked with diff).
- **Build path.** No network calls and no credentials (checked with grep).
- **Bytes (decoded all 13 samples with struct):**
  - one global affine lattice with a constant 0.4213-step offset, so one
    digitizer calibration;
  - an ADC noise floor of about 1 LSB;
  - no upsampling or hold artifacts;
  - real extracellular spikes;
  - no duplicates.
- **Rights.** I read the cached and the live DANDI version JSON: CC-BY-4.0 and
  OpenAccess.
- **Novelty.**
  - `novelty.py --terms` matched only this recipe.
  - `novelty.py --url` crashes on an existing recipe URL (a tool bug), so I
    grepped `datasets/`, `attempts/` and `reports/` by hand: no hits.
  - The vocabulary and the downstream 64-bit listing contain no extracellular
    voltage-trace family.
- **Sample count.** 13 is below the soft ~20 guidance. This is justified by the
  1 GB cap combined with the no-tiling rule.
