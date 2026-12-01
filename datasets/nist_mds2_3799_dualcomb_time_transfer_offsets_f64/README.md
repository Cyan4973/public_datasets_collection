# NIST mds2-3799 dual-comb optical two-way time transfer: clock offsets (float64)

Source: NIST Public Data Repository record
[mds2-3799 v1.0.0](https://doi.org/10.18434/mds2-3799), *Data for manuscript
entitled "Compact dual comb time-transfer and ranging for future space-based
distributed sensing"* (Flood, Caldwell, Giorgetta, Swann, Deschenes, Newbury,
Coddington, Sinclair; Applied Optics). The data was recorded in September 2023
at NIST Boulder between two compact (14 L, 10 kg) frequency-comb time-transfer
and ranging nodes over a 4.4 km free-space testbed.

## What is collected

The release's two complete raw clock-offset records, in seconds. Each is a
MATLAB double column vector of 27,151,548 values, sampled about every 0.69 ms
over about 5.2 h. Both form one series, `dualcomb_ottt_clock_offset_f64`:

| sample | source variable | path |
|---|---|---|
| `clock_offset_1m_fiber_reference.f64` | `Fig5.mat:Clock_offset_1m` | 1 m fiber reference arm |
| `clock_offset_4p4km_free_space.f64` | `Fig5.mat:Clock_offset_4km` | 4.4 km open-air link |

Output: 2 samples of 217,212,384 bytes each, 434,424,768 bytes in total
(54,303,096 float64 values). Bytes are copied unchanged from the MAT file's
little-endian miDOUBLE payload.

**Quantization (full records).** Both clock-offset records sit on a shared
uniform value grid, and its step doubles as the elapsed sample index grows.
The first ~50k values are near-continuous, with steps of about 2e-22 to
4e-22 s. After that the step is:

| elapsed samples | grid step (s) |
|---|---|
| ~0.5M | 2.2e-19 |
| 1M | 4.4e-19 |
| 2M | 8.8e-19 |
| 7M | 3.5e-18 |
| 14M to 20M | 7.07e-18 |
| 27M | 1.41e-17 |

Within each 50k-value window, every finite value is an integer number of
steps from the window minimum, to within 1e-6 of a step. Distinct values per
50k window fall from about 49k at the start to about 1.5k (1 m path) and
3.5k (4.4 km path) at the end. This is consistent with float64 cancellation
against a growing accumulator (for example absolute time) in the MATLAB
processing chain. The quantization is native to the published values: the
bytes are copied unchanged.

**Excluded:**
- `Fig4b.mat:TOF_Difference`: it equals `Clock_offset_4km - Clock_offset_1m`
  minus a constant 3.642720e-16 s on every finite value (residual spread
  ~2e-22 s, rounding only). Its NaN set is exactly the union of the two
  clock-offset NaN sets, so it is a derived view and not an independent
  record.
- The `*_Elapsed_Time` axes: they would double the output. Their elements are
  only header-checked and skipped.
- `Fig4a.mat`: optical path length in clock cycles, a different unit, on a
  2^-16 lattice and f32-exact.
- `Fig6.mat` and `Fig7.mat`: PSD and TDEV curves derived from these series.

**Scope and novelty, stated honestly:** the release contains exactly two
independent raw clock-offset records, so this recipe has 2 natural records.
That is below the soft guidance of about 5 samples, but each record is a
complete 217 MB measurement. This is not a new modality. The nearest accepted
clock-offset family is `igs_final_satellite_clock_bias_f64` (GNSS satellite
clock biases, nanosecond level, 30 s cadence). These records differ in scale
(1e-15 to 1e-13 s) and cadence (~0.69 ms), and they carry the native growing
grid described above. No sibling NIST release with comparable raw comb
time-transfer series was found.

## Missing values

NaN marks epochs without a valid measurement, mostly free-space link fades.
NaNs are kept bit-exactly in place (MATLAB canonical `0xfff8000000000000`)
and counted per sample in `samples.jsonl`. In the full records:
- 4.4 km path: 1,627,918 NaN (6.00%), longest run 454 samples.
- 1 m fiber path: 45,914 NaN (0.17%), longest run 112.

Neither record has exact zeros. Build and verify both fail on any of:
- infinities
- NaN fraction above 0.5
- a constant finite range
- |value| >= 1e-10 s
- zeros or adjacent repeats above 5% of finite values
- fewer than 10,000 distinct values in the first 1M

The scout's "10.6% f32-exact" figure was the NaN fraction: the finite values
are essentially never f32-exact.

## Pipeline

- `download.sh`: checks the live PDR record (title, version 1.0.0, public
  access, license `https://www.nist.gov/open/license`, component sizes and
  SHA-256). It then fetches `README.txt` (6,993 B) and `Fig5.mat`
  (635,891,729 B) with resumable curl (`-C -`, stall detection,
  no `--max-time`), checks size and SHA-256, and validates the MAT element
  layout. Total download is 635,898,722 B (about 636 MB).
- `build.sh`: self-tests the reader, then stream-inflates each named variable
  with `scripts/matv5.py` (pure-stdlib MAT v5 reader: 128-byte header,
  miCOMPRESSED/miMATRIX, small-data-element tags, class double, miDOUBLE real
  part, exact element termination) and writes it unchanged. It also writes
  `samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-checks the source SHA-256 and layout, recomputes every
  index statistic from the sample files alone, byte-compares a fresh decode
  of the source (SHA-256), and checks the manifest totals. It requires exactly two index rows and
  exactly the two sample files.

The pinned element table (names, offsets, compressed lengths) was found with
HTTP range requests on the live files; `python3 scripts/matv5.py inspect
<file.mat>` reprints it from a local copy.

## License

NIST public data. The PDR record declares https://www.nist.gov/open/license
("Pursuant to title 17 United States Code Section 105, works of NIST
employees are not subject to copyright protection in the United States";
where NIST holds copyright abroad, it grants a royalty-free worldwide right to
publish, prepare derivative works and distribute). The README points to the
same NIST copyright, fair-use and licensing statements. Two co-authors are
non-NIST (University of Colorado, Octosig Consulting); NIST publishes and
licenses the record. Cite DOI 10.18434/mds2-3799.
