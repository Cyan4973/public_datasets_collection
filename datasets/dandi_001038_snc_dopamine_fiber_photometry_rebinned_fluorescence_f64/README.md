# DANDI:001038 SNc dopamine-subtype fiber photometry: raw 470 nm fluorescence re-binned to 100 Hz, float64

Each sample is the complete raw green-fluorescence trace of one optical fiber from one
head-fixed treadmill session. The values come from
`/acquisition/FiberPhotometryResponseSeries/data` (ndx-fiber-photometry) of one NWB file of
Azcorra et al. (Dombeck and Awatramani labs, Northwestern), "Unique functional responses
differentially map onto genetic subtypes of dopamine neurons". The publisher's description is
"Raw green fluorescence collected during 470 nm illumination re-binned to 100 Hz and acquired with
one or two optical fibers". The values are native little-endian float64, inflated from the
file's single deflate chunk, de-interleaved by fiber and written unchanged, NaN bins included.

- Source: DANDI Archive, dandiset 001038, published version 0.261209.0921 (immutable, DOI
  10.48324/dandi.001038/0.261209.0921). Paper: Nature Neuroscience 2023,
  doi:10.1038/s41593-023-01401-9.
- License: CC-BY-4.0. The version metadata states `"license": ["spdx:CC-BY-4.0"]` and access
  `dandi:OpenAccess`, and every selected asset reports `dandi:OpenAccess`. `download.sh`
  re-checks both on every run. The citation in `manifest.toml` is the version's `citation`
  field, verbatim.
- Realized output (build of 2026-12-25): 130 sessions from 102 subjects, giving 218 fiber traces
  (88 two-fiber sessions and 42 one-fiber sessions). That is 21,370,813 values = 170,966,504
  bytes, with 90,722 NaN bins (0.42%). The degenerate and duplicate rules dropped nothing.
  The aggregate SHA-256 over the samples in index order is pinned in `manifest.toml`.
- Download: about 72 MB, all as HTTP byte ranges of the S3 blobs: 130 single chunks (62,300,318
  bytes), 1,207 HDF5 metadata blocks of 4 KiB (about 4.9 MB), and the version metadata plus two
  listing pages (about 4.3 MB). The 130 files themselves total 2.50 GB and are never fetched
  whole.

## Signal

- Rig: head-fixed mice on a treadmill. 470 nm and 405 nm excitation alternate through one or two
  implanted fibers. A photodetector is digitized by a PicoScope at about 4 kHz; the file's 4 kHz
  f4 `Fluorescence` stream says "collected at 4000 Hz by Picoscope". The publisher re-binned the
  470 nm signal to 100 Hz (`starting_time` rate 100.0, first bin at 0.0 s in the probed files)
  and stored it as float64 with unit `n.a.`, conversion 1.0.
- Values: scope-level amplitudes of about 0.29-1.79 in the probed sessions. Within one fiber
  the range is narrow, e.g. 0.2858-0.3218 for fiber 0 of sub-Anxa-2558_ses-20221027-0002. They
  are not dF/F and not z-scored, and the slow bleaching drift is kept.
- Lattice structure, observed but not modelled by the recipe:
  - Each value is a bin average of a coarse scope lattice. The 4 kHz f4 stream has about 312
    distinct levels with a step of about 0.002594.
  - The 100 Hz doubles carry full 52-bit mantissas: 6-7% are float32-exact in every probed
    channel.
  - Distinct values per trace range from about 1,400 to 49,000 per 100k bins.
  - Gaps between neighbouring distinct values cluster at about 1.017e-5 (≈ 0.002594 / 255),
    with many much smaller gaps (about 1e-8).
  - The card's hypothesis of exact 40-sample means is not confirmed, so nothing in the recipe
    depends on it.
- Compressibility in the probe (12 sessions, per fiber column): zlib-6 2.4-4.0x, xz 3.5-6.5x.
  Generic noisy full-mantissa float64 gets about 1.2x.

## Selection

The published version has 1,238 NWB files from 102 subjects in 5 cohorts (Anxa 205, Calb 271,
Dat 208, Raldh 289, VGlut 265 files).

**Census.** On 2026-12-25 an HDF5 header census over 4 KiB byte ranges walked every file with the
recipe's own `fp.read_layout`. Its result is `series_census.tsv`: 1,190 files hold
`/acquisition/FiberPhotometryResponseSeries`, 885 with shape (N, 2) and 305 with shape (N,). The
48 files without the series contain only the 4 kHz f4 Fluorescence stream, DfOverF and
behaviour:
- all 46 sessions of Calb-1789..1792 dated 2021-04-06/08 (their 2021-04-09/12 sessions do have
  the series);
- 2 sessions of VGlut-A997.

All 1,190 eligible sessions together would hold 1.53 GB of float64, above the 1 GB cap and well
past what one family needs.

**Balanced subset.** The recipe takes 26 sessions per cohort, 130 in total, chosen as follows:
- subjects are sorted by id;
- the 26 slots are dealt round-robin over the cohort's subjects, one per subject per round,
  while the subject has eligible sessions left;
- a subject that gets q slots for its n eligible sessions (sorted by path) gets those at indices
  `floor((i + 0.5) * n / q)`, which spreads them over its recording days.

This covers every one of the 102 subjects:

| cohort | subjects | sessions | traces |
|---|---|---|---|
| Anxa | 14 | 26 (all two-fiber) | 52 |
| Calb | 25 | 26 (15 two-fiber, 11 one-fiber) | 41 |
| Dat | 18 | 26 (15 two-fiber, 11 one-fiber) | 41 |
| Raldh | 21 | 26 (13 two-fiber, 13 one-fiber) | 39 |
| VGlut | 24 | 26 (19 two-fiber, 7 one-fiber) | 45 |

`sessions.tsv` pins, per session:
- cohort, subject, asset id, path and session label;
- blob id, size, DANDI etag and sha2-256;
- the S3 contentUrl;
- rows N, fiber count, chunk address and chunk stored size;
- the list of 4 KiB metadata blocks the walk reads.

`fp.py check-metadata` recomputes the selection from the live listing plus `series_census.tsv`
and requires it to equal `sessions.tsv`, field by field. `fp.py pin` regenerates
`sessions.tsv` from a metadata cache.

Session lengths run from 27,004 to 210,041 bins (4.5-35 min), median 91,017.

## Sample unit and homogeneity

**One sample per fiber.** The two fibers of a session are separate photometry channels; the card
says they sit on SNc somata or striatal axons. Each fiber column is one sample of the single
series, and two-fiber sessions emit fiber 0 then fiber 1. There are no interleaved tuples and no
per-fiber sibling series. Fiber 0 and fiber 1 are the same quantity from the same pipeline; they
differ in level and noise (e.g. 1,428 vs 19,898 distinct values in sub-Anxa-2558_ses-20221027-0002), and that
is content, not a regime change.

**One regime.** The whole family shares:
- one lab pipeline and one rig type, with the same PicoScope acquisition;
- the same 100 Hz re-binning, unit, dtype, chunking and deflate level. This is checked on every
  file: all 98 subjects' first files in the probe had identical attributes, and the reader
  enforces them.

The recordings span 2020-01 to 2022-10. The 12 probed sessions from 2020, 2021 and 2022 show the
same value scale, float32-exact share and compressibility.

**Excluded on purpose:**
- `FiberPhotometryResponseSeriesIsosbestic` (405 nm control): a sibling regime;
- the 4 kHz f4 `Fluorescence` stream: a different width and rate;
- `processing/ophys` DfOverF: derived;
- behaviour and TTL tables.

## Decode

The parser is pure standard-library Python.
- `scripts/nwb_hdf5.py` is the accepted strict HDF5 subset reader. Its code is unchanged and only
  the docstring was edited. It was copied from
  `dandi_001211_mouse_body_accelerometer_voltage_lattice_f64`.
- `scripts/range_lib.sh` comes from the same recipe; only its user agent and header comment
  changed.
- `scripts/fp.py` walks `/ -> acquisition -> FiberPhotometryResponseSeries` over cached 4 KiB
  blocks, and requires:
  - neurodata_type FiberPhotometryResponseSeries, namespace ndx-fiber-photometry, the exact
    description, and exactly the members `data`, `fiber_photometry_table_region` and
    `starting_time`;
  - `data`: H5T_IEEE_F64LE, shape (N,) or (N, 2), unit `n.a.`, conversion 1.0, offset 0.0,
    resolution -1.0. It must be one chunk equal to the dataspace, with exactly one filter
    (deflate level 4), no shuffle, filter mask 0, and the chunk inside the file;
  - `starting_time`: a contiguous scalar float64 with rate 100.0 and unit `seconds`;
  - rows, fibers, chunk address and chunk size equal to the pins.

The chunk must inflate to exactly N × fibers × 8 bytes. Fiber k is the 8-byte words k,
k + fibers, ...; they are sliced as raw words, so no value is reinterpreted.

The 12 probed sessions all had a single chunk and deflate-4 only. A file with several chunks or
with shuffle would be fatal, not silently handled.

## Value policy

Nothing inside a trace is filled, dropped or trimmed.

**NaN bins.** The source marks bins without scope samples as quiet NaN `0xFFF8000000000000`.
These are usually a trailing run past the end of acquisition plus a few isolated 1-2-bin interior
runs (e.g. rows 1999, 4000, 7000). They cover 0-4.3% of bins in the probe, and both fibers of a
session have equal counts. They are kept in place, so every sample stays bin-aligned.
`nan_count`, `leading_nan_run`, `trailing_nan_run` and `interior_nan_count` are recorded per
sample.

**Fatal**, in inventory, build and verify alike:
- any other non-finite word (Inf, other NaN payloads);
- a finite |v| > 10;
- any structural deviation;
- an inflate length mismatch.

**Dropped and listed** in `ingest_stats.json`:
- a trace with fewer than 1,000 finite values;
- a NaN share above 0.25;
- fewer than 256 distinct finite values;
- a most-common finite value above 50%;
- bytes identical to an already kept trace, the first in order being kept.

**Index fields.** `min` and `max` are computed over the stored finite float64 values; JSON
round-trips Python floats exactly, and verify compares them for equality. The index also records
`distinct_finite_values`, `top_value_share` and `float32_exact_values`.

`verify_fp.py` applies the same rules with different code:
- its own group walk (only the low-level `nwb_hdf5` primitives are shared);
- `zlib.decompress` instead of `inflate_exact`;
- `struct.iter_unpack('<QQ')` for de-interleaving;
- bit tests via `struct`.

## Novelty

Measurement type `fiber_photometry_fluorescence`. `novelty.py --terms 001038 "fiber photometry"
photometry` finds:
- no local, registry, ledger or downstream recipe for DANDI:001038;
- only one fiber-photometry entry, `dandi_001767_striatal_fiber_photometry_raw_f64`. It was
  REJECTED as a Strict v2 clone of ClimSim state fields; that material was generic noisy
  full-mantissa photometry at about 1.2x.

This material is a re-binned average of a coarse lattice that compresses 2.4-4x with zlib. That
difference was measured on probe chunks, not with the gate. The Strict v2 gate on the built
output is the binding test, and the 001767 precedent is a real risk. Other DANDI 64-bit families
are single-sample ADC-lattice voltages (ephys, behaviour sensors), not lattice averages.

## Files

- `download.sh`, in order:
  1. the self-test;
  2. the license, listing, census and selection checks;
  3. the metadata rounds: the pinned blocks first, then any block the parser reports missing;
  4. the 130 chunk ranges, each 206 checked for Content-Range total and ETag;
  5. `inventory`, which inflates everything, applies all rules and writes `range_sha256.tsv`.
- `build.sh`: the self-test, `check-metadata` and `meta-plan` from the cache, then `build`. It
  writes the samples, `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`, including
  the aggregate SHA-256.
- `verify.sh`: the self-test, then `verify_fp.py`. That script re-walks every file, re-inflates
  and de-interleaves independently, re-applies every rule, byte-compares every sample, recomputes
  every index field, and checks the file set, the dropped list, the ingest stats and the manifest
  counts. It also checks the aggregate SHA-256 once that is pinned in the manifest.
- `scripts/selftest.py` builds synthetic DANDI:001038-like HDF5 files byte by byte:
  - (N,) and (N, 2) single-chunk deflate-4 data, with interior and trailing NaN bins;
  - a decoy isosbestic sibling.

  Both decode paths must reproduce every fiber exactly. 17 corrupted variants must be rejected by
  both. An end-to-end build+verify must agree on kept, duplicate, constant-fiber and NaN-heavy
  traces.
- `series_census.tsv` is the per-asset census and `sessions.tsv` holds the pins.

## Questionable points

- The 100 Hz values are a publisher re-binning of the 4 kHz scope stream. It is the publisher's
  primary "raw" 470 nm series, not a local derivation, but it is processed in that sense.
- The NWB unit is `n.a.`. The values are scope-level amplitudes, likely volts, but the files do
  not say so explicitly.
- Fiber location (soma vs axon) is not decoded from `fiber_photometry_table_region`; samples are
  identified only by session and fiber index.
