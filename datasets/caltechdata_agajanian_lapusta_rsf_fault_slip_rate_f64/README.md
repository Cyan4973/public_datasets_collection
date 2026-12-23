# Agajanian & Lapusta 2025: rate-and-state fault slip rate along station lines (float64)

This recipe collects the fault **slip-rate field** from Agajanian & Lapusta,
*Supershear transition in long-term simulations of slip on 2D rate-and-state
faults: favorable heterogeneity, dynamical effects, and spatial resolution*
(JGR: Solid Earth, 2025). The data are CaltechDATA record
[0dxnv-ax608](https://data.caltech.edu/records/0dxnv-ax608),
DOI [10.22002/0dxnv-ax608](https://doi.org/10.22002/0dxnv-ax608), published
2025-11-25, released under **CC0 1.0**. The record API
(`https://data.caltech.edu/api/records/0dxnv-ax608`) lists `metadata.rights`
as `cc0-1.0`, "Creative Commons Zero v1.0 Universal". The record has one
file, `supershear_transition.zip` (9,600,978,323 bytes,
md5 `ae8cf84ba8a0ca392f18206a9ba67312`).

## Material

The simulations model a planar 2D (X, Z) fault with laboratory
rate-and-state friction over many earthquake cycles. They use the Lapusta
group's boundary-integral earthquake-sequence code. The cycles include
interseismic locking and creep, nucleation, and dynamic rupture, some of it
with supershear transitions. The archive `readme` says `stn_data` holds
"the slip, slip_rate, and stress data along the horizontal lines at
station 1 (z/h*_II = 0), station 2 (z/h*_II = -1.125), and station 3
(z/h*_II = 1.125)".

Each `stn_data/sliprate_data_stn_<k>.mat` file holds:

- `t`: 1 x N, the output times in seconds.
- `ndt`: 1 x N, step indices, stored as int32.
- `vdat`: rows x N double, the slip rate in m/s at every along-line grid
  point and every adaptive output snapshot.

The resolution/50 file also holds `x`, the positions. This recipe emits
**vdat only**.

| group | cases | vdat dims (rows x N) |
|---|---|---|
| main_cases (paper Sec. 3) | reference, patch, more_vs | 1024 x 711 / 676 / 668 |
| dynamics (Sec. 4) | qd, hd, hhd | 1024 x 890 / 641 / 622 |
| resolution (Sec. 5) | 50, 75, 150 | 512 x 681, 1024 x 506, 2048 x 778 |
| supp (App. E) | a22, a24, amb6, b10 | 1024 x 657 / 663 / 705 / 707 |

13 cases x 3 stations gives 39 MAT files. All 39 are downloaded and
CRC-checked, but `dynamics/qd` station 3 is not emitted (see below). That
leaves **38 samples**: 27,788,800 values and 222,310,400 bytes.

The values were probed on the three resolution/50 files:

- Values span from about 1e-27 m/s (deeply locked) up to 4.8–8.9 m/s
  (dynamic rupture).
- The log10 histogram is multi-modal, with peaks near 1e-22, 1e-10/1e-9 and
  1e-7–1e-6, and a rupture tail up to 1e1.
- About 10% of the along-line positions (51 of 512 in res/50) stay exactly at
  the plate loading rate 1e-9 m/s in every snapshot. That value is the only
  repeated one: the distinct fraction is 0.90.
- The values carry 11 significant digits (e.g. `6.4662173242e-10`). No value
  is exactly representable as float32.

Stations 2 and 3 sit symmetrically about the centre line, but they are not
copies. In res/50, their log10 values correlate at r = 0.79, with a mean
absolute difference of 0.48 decades. Apart from the 1e-9 plate-rate entries,
no value is equal at the same position. Station 1 (the centre line) differs
from both by about 2.5 decades on average. All three stations are one
quantity, unit and generator, so they form one series. Stations within a case
share the same event sequence, so their samples are correlated.

This was checked over all cases after the build. Station 2 vs 3 log10
correlation is 0.71–0.85, with a mean absolute difference of 0.30–0.56
decades, in 12 of the 13 cases. The exception is the quasi-dynamic case
`dynamics/qd`: nothing breaks the mirror symmetry there, so station 3 is a
near-copy of station 2 (r = 1.00, 0.02 decades, bitwise different but
redundant). `dynamics__qd__stn3` is therefore dropped (`EXCLUDED` in
`build_samples.py` and `verify_samples.py`). Station 1 vs 2 correlation is
0.49–0.64 in every case.

Not collected:
- `t` and `ndt`, which are tiny time/step bookkeeping.
- The slip and stress station files, which are different quantities.
- The `events/tau_event_*.mat` 2D stress snapshots.
- Other CaltechDATA fault-simulation records (Abdelmeguid, Im), which come
  from different codes.

## Output

- `samples/<id>/rsf_fault_slip_rate_vdat_f64/<group>__<case>__stn<k>.f64`
  holds the raw little-endian float64 vdat bytes, unchanged, in MATLAB
  column-major order. Each snapshot's along-line profile is contiguous.
- `index/<id>/samples.jsonl` has the standard fields plus case, station,
  source member, dims, min/max (computed from the stored values), distinct
  count, mode value/fraction, plate-rate fraction and sha256.
- `filtered/<id>/build_stats.json` holds per-file variable lists and
  statistics.

## Access and decoding

The 9.6 GB zip64 is never fetched whole. `download.sh` fetches:

1. The record JSON, checked for CC0, the DOI, the creators, and the archive
   size and md5.
2. The last 68,063 bytes of the archive: the zip64 central directory with its
   565 entries, plus the EOCD records. These must match every pinned row of
   `scripts/selection.tsv`: offset, range end, sizes and CRC-32.
3. The 39 member ranges, from each local header to the next local header,
   187,381,325 bytes in total. Each range is checked for HTTP 206, the exact
   Content-Range, ETag `"b6f6eee183be9a565d56177d001fcf5d-1832"`,
   Last-Modified `Thu, 11 Dec 2025 17:31:07 GMT` and the exact length. Each
   member is then inflated and checked against its CRC-32.

CaltechDATA redirects every download to a signed OSN S3 URL that is valid
for 60 seconds. Every curl call therefore starts at the `data.caltech.edu`
URL with `-L`, and retries re-resolve the redirect. Each range is a few MB,
so stalls are bounded with `--speed-limit/--speed-time` and the range is
retried; there is no `--max-time`.

`discover.sh` is the maintenance step that produced `scripts/selection.tsv`,
in about 2.3 MB of range reads. The decoders are pure standard library:
`scripts/zipcd.py` for zip64 and `scripts/mat5z.py` for MAT v5. MAT v5 files
have a 128-byte header followed by miCOMPRESSED elements; each is
zlib-inflated to an miMATRIX holding array flags, dims, name and real part,
with small-element tags handled. `scripts/selftest.py` exercises both
decoders, and the independent reader in `verify_samples.py`, on synthetic
zip64 and MAT data on every build.

## Validation

- `build.sh` requires class double stored as miDOUBLE, the pinned dims, and
  values that are finite and strictly positive.
- `verify.sh` decodes every member again with its own reader and
  byte-compares the samples.
- It recomputes the index statistics.
- It rejects samples that are constant, have one value filling 80% or more,
  have a distinct fraction under 0.10, have fewer than half their snapshots
  varying along the line, or lack the rupture regime (max > 1e-3 m/s) or
  6 decades of dynamic range (max/min >= 1e6). A fixed locked threshold such as
  < 1e-12 m/s is not used, because station 2 of the quasi-dynamic case
  (dynamics/qd) never drops below about 1.7e-10 m/s.
- It checks the manifest totals.
