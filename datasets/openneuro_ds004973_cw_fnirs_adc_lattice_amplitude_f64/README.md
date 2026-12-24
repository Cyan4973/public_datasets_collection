# OpenNeuro ds004973: raw 16-channel CW-fNIRS detector amplitude (float64)

Raw continuous-wave fNIRS detector amplitudes in volts from OpenNeuro
**ds004973 1.0.1**, "An fNIRS dataset for driving risk cognition of passengers
in highly automated driving scenarios" (Zhang et al., CC0). Twenty passengers
watched 12 driving-scenario tasks in a simulator while an 8-source / 2-detector
prefrontal CW-fNIRS probe recorded at 50 Hz and two wavelengths (757 / 844 nm).
Each sample is one complete task recording: the stored SNIRF
`/nirs/data1/dataTimeSeries` matrix (T x 16 float64, BIDS `NIRSCWAMPLITUDE`,
unit V), with every 64-bit pattern unchanged and de-interleaved to
channel-major order.

## Source and license

- Bucket: `https://s3.amazonaws.com/openneuro.org/ds004973/` (anonymous HTTPS).
- License: `dataset_description.json` declares `"License": "CC0"` and
  `"DatasetDOI": "doi:10.18112/openneuro.ds004973.v1.0.1"`; `download.sh`
  re-checks both, plus the dataset name and `CHANGES` (`1.0.1 2024-02-17`).
- Snapshot: 1.0.1, the only change from 1.0.0 being a citation; all objects
  were last modified on 2024-02-17.

## Scope

- **Tasks 1-4, every complete run: 62 SNIRF files from 20 subjects**, pinned
  by key, size and S3 single-part MD5 ETag in `runs.tsv` (732,349,028 bytes
  downloaded). Tasks 1-4 are a whole-task subset: they give about 322 MB of
  primary output, and all 197 complete runs of the 12 tasks would give about
  1.0 GB, at the 1 GB cap. The tasks are 12 scenario variants of the same
  protocol on the same device. The cut is by task number, not by any
  data-quality criterion.
- **Truncation rule.** 25 of the 222 SNIRF objects in the bucket are truncated
  uploads: their HDF5 superblock end-of-file address is larger than the S3
  object size. Examples are sub-7 task-10 (1.03 MB of 11.5 MB) and sub-19
  task-2 (1.57 MB of 11.2 MB). The 14 such objects in tasks 1-4 are listed in
  `excluded_truncated.tsv` with their EOF address and are never downloaded.
  `download.sh` rejects any fetched file whose EOF address differs from its
  size.
- **Drop rule** (`build` and `verify` apply it independently). A run is dropped
  whole if any value is NaN or ±Inf, if T < 3000, or if any channel has fewer
  than 20 distinct values or one value covering more than 50% of its samples
  (constant or railed). Realized: **1 drop**, sub-16 task-3. Its channel 10
  (measurementList10, S2-D1 844 nm) has only 11 distinct values and one value
  covers 62.8% of the frames. The drop is also recorded in
  `filtered/<id>/ingest_stats.json`. The kept runs still contain brief
  excursions to the lattice floor (2^-16 V) or to about 0.95 V (near
  full-scale) on a few channels: sub-9 task-1, sub-15 tasks 1 and 3, sub-20
  task-1 and sub-13 task-3. Any single value covers at most 2.3% of a
  channel's frames (sub-20 task-1, 844 nm S5-D2, at the floor). These are real
  recorded values and are kept unchanged.
- Run lengths are T = 37,133-58,989 frames (12.4-19.7 min). The SNIRF layout
  gives T = (file size − 456,234) / 280 exactly for every pinned file, so the
  expected output is 62 samples, 40,232,144 values and 321,857,152 bytes
  before any rule-based drop. **Realized output: 61 samples, 39,605,552
  values, 316,844,416 bytes.**

## Conversion

1. `download.sh` fetches the license and snapshot metadata and the paginated
   S3 listing. The set of task 1-4 SNIRF keys must equal `runs.tsv` plus
   `excluded_truncated.tsv`, with matching sizes and ETags. It then fetches the
   two BIDS sidecars of each run and the SNIRF files, whole and resumable
   (`curl -C -`, stall-bounded). Each file is checked for size, MD5 = ETag,
   HDF5 signature and EOF address. `check-sidecars` requires 16 channels in
   the pinned order (S1..S8, D1 for S1-4 and D2 for S5-8, at 757 then 844
   nm), type `NIRSCWAMPLITUDE`, units `V`, 50 Hz, 8 sources and 2 detectors.
2. `build.sh` reads each local file with the pure-stdlib HDF5 reader
   `scripts/nwb_hdf5.py`. The reader is copied from the accepted ds007738
   recipe and uses superblock v0, v1 object headers, symbol-table groups and
   v1 raw-data chunk B-trees. The SNIRF structure is validated strictly:
   - root links are `{formatVersion, nirs}`, and `formatVersion` is stored by
     this writer as the double 1.0;
   - there is exactly one `/nirs/data1`, holding `dataTimeSeries`, `time` and
     `measurementList1..16`;
   - `dataTimeSeries` is an unfiltered `H5T_IEEE_F64LE` (T, 16) dataset. Every
     probed file stores it as one chunk equal to the dataset, starting at byte
     33,980, which is 4-byte but not 8-byte aligned; the reader takes the
     chunk address from the B-tree;
   - the `time` vector is a uniform 0.02 s grid starting at 0;
   - wavelengths are (757, 844);
   - the channel table (source, detector, wavelengthIndex, dataType = 1,
     dataTypeIndex = 0) matches the pinned table.

   The (time, channel) matrix is then de-interleaved on raw 64-bit patterns to
   **channel-major** order: all T values of measurementList1, then
   measurementList2, up to measurementList16. The result is written to
   `samples/<id>/cw_fnirs_detector_amplitude_v_f64/<sub>_task-<T>_dataTimeSeries_chmajor.bin`,
   and the index records `sample_shape` [16, T].
3. `verify.sh` re-checks every local file, re-resolves the dataset and
   re-derives each sample with a different transposition (row-wise instead of
   strided). It byte-compares the result, re-applies the drop rule with its
   own code, recomputes every index statistic, rejects constant samples, and
   checks the manifest `sample_count` and `total_size_bytes`.

Both scripts first run `scripts/selftest.py`. It writes synthetic SNIRF files
byte by byte in the upstream layout, including a multi-chunk grid with partial
edge chunks, 4-byte-aligned chunks and a contiguous variant. It checks that the
matrix is recovered bit for bit and that 13 corrupted variants are rejected.
It also exercises the drop rule (NaN, Inf, constant, railed and low-distinct
channels) and the file check (size, MD5, truncated EOF).

## Homogeneity

The family has one study, one device and one montage. All 16 channels carry
the same quantity (CW detector amplitude) in the same unit (V), on the same
~1.52e-5 V lattice and at the same 50 Hz rate. The two wavelengths share the
lattice and scale, so they form one regime and are stored as one series
rather than two sibling-clone series. No other OpenNeuro fNIRS dataset is
mixed in.

## Data character (authoring probes)

Probed run: sub-1 task-1, read through 1 MiB ranges with the recipe's own
reader.

- T = 39,347 frames and 629,552 values.
- 2,900 distinct doubles, a distinct fraction of 0.46%. Per channel there are
  258-1,083 distinct values, and the largest modal fraction is 3.4%.
- 0 values are float32-exact, 0 are NaN and 0 are negative.
- The range is 0.0048-0.0564 V.
- Adjacent levels differ by 1.5237e-5 to 1.5256e-5 V. Expressed in units of
  2^-16 V, the levels are not integers (for example 424.9997, 989.9997 or
  1816.9986), so the lattice is non-dyadic and slightly value-dependent. It
  may come from a calibrated 16-bit ADC; the device is undocumented, and
  `nirs.json` gives Manufacturer as "SNIRF".
- Compression of the channel-major sample: zlib -9 gives 7.1x and xz -6 gives
  13.2x.

## Novelty and nearest neighbours

The only local fNIRS family is
`openneuro_ds007738_wholehead_cw_fnirs_intensity_f64`. It comes from a
different device (a 1134-channel whole-head array at ~9 Hz, in arbitrary
units). Its values are integer-like mantissas times per-channel scales, with
30-70% distinct values per run, and that recipe keeps time-major order. This
recipe is new content in the same modality. Its regime is measurably
different: about 0.5% distinct values, a ~2^-16 V lattice at 50 Hz, and
channel-major traces. Strict v2 must still confirm the separation from
ds007738 and from the 64-bit lattice families (KAIST 1/40960 Pa, IBL wheel,
HamSCI grape).

## Files

- `runs.tsv`: the 62 collected runs (subject, task, key, size, MD5 ETag).
- `excluded_truncated.tsv`: the 14 truncated task 1-4 objects, with their
  HDF5 EOF address.
- `scripts/ds004973_fnirs.py`: listing, metadata and file checks, the SNIRF
  layout reader, channel-major de-interleave, statistics, drop rule and build.
- `scripts/verify_fnirs.py`: the independent verifier.
- `scripts/selftest.py`: the synthetic SNIRF self-test.
- `scripts/nwb_hdf5.py`: the strict stdlib HDF5 reader.
