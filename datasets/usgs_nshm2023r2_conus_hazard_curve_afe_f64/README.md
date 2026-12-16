# USGS NSHM CONUS 2023.R2 gridded hazard curves — annual frequency of exceedance (float64)

Source: USGS data release *1.2 CONUS 2023.R2 hazard curves and uniform-hazard ground
motion values* (Revised 2023 U.S. 50-State National Seismic Hazard Model),
doi:[10.5066/P14VGAV4](https://doi.org/10.5066/P14VGAV4), ScienceBase item
`691dfb9ad4be02142cbce6d8`. Computed with `nshm-conus` 6.1.3, `nshmp-haz` 2.6.18 and
`nshmp-lib` 1.7.14.

## Material

Each `curves.csv` holds the long-term mean probabilistic seismic hazard curve of every
0.05-degree CONUS grid site (358,466 sites, identical in all 12 files) for one site condition (Vs30) and one
intensity measure type (IMT). Each row is `lon,lat` followed by 20 annual frequencies of
exceedance (1/yr), one per intensity measure level (IML, in g) given in the header line.
Curves are monotonically non-increasing and span many decades: in the realized build the
maximum is 1.18–2.52 /yr per file (lowest IML, high-hazard sites) and the far tail reaches
about 5e-26 /yr. The smallest non-zero values are 5.2e-26 (scB PGA), 3.1e-22 (scE PGA),
5.2e-22 (scE SA0P2), 1.3e-21 (scD PGA) and 6.0e-21 (scB SA1P0). The other 7 files have
minima from 7.8e-16 (scBC SA1P0) to 6.8e-11. Values below 1e-15 are at most 0.05% of any
file. Apart from 2 values in scBC SA1P0, they occur only in the 5 zero-bearing files. Values are printed with 9 significant digits (`3.99238471e-03`). Exact `0.0`
occurs in the far tail of low-hazard sites in 5 of the 12 files: 0.43% (scB PGA) to 1.59%
(scE PGA) of values, with none in the other 7.

One recipe, one quantity: AFE in 1/yr from one model version, one grid, and one 20-level
curve layout. Site class and IMT change amplitude and curve shape, not unit or generation
process. The 20-level IML grid in the header depends only on the IMT and is identical across
all four site classes: PGA 0.00233–5.17 g, SA0P2 0.00333–7.38 g, SA1P0 0.0025–5.54 g (for
example, scBC PGA and scE PGA both run 0.00233–5.17 g).

## Scope (12 samples)

| site class | Vs30 (m/s) | IMTs |
|:--:|:--:|:--|
| B  | 1080 | PGA, SA0P2, SA1P0 |
| BC | 760  | PGA, SA0P2, SA1P0 |
| D  | 260  | PGA, SA0P2, SA1P0 |
| E  | 150  | PGA, SA0P2, SA1P0 |

Each sample is about 7.1M float64 values (about 57 MB), about 0.69 GB in total. The release
has 8 site classes × 23 IMTs = 184 such files (about 10 GB as float64), so the recipe takes
a bounded, spread-out subset: stiff, reference, soft and softest soil × short-period,
0.2 s and 1.0 s. PGV (cm/s levels) is excluded. `curves-truncated.csv` (a cut variant with
empty fields), `map.csv`/`uhrs-*.csv` (uniform-hazard ground motions, a different
quantity), the test-sites zip and the Alaska/Hawaii releases are not used.

## Pipeline

- `members.tsv`: pinned archive name, size and S3 ETag, plus member name, local-header
  offset, name and extra lengths, compressed and uncompressed sizes and CRC32. These were
  derived on 2026-12-16 from each archive's central directory: plain ZIP, 99 entries,
  23 `curves.csv` per archive.
- `download.sh`: re-reads the ScienceBase item JSON (names, sizes, `publishedS3Uri`).
  For each of the 4 archives it range-fetches the last 64 KiB and parses the EOCD and
  central directory (honouring ZIP64 records or extra 0x0001 if present). It then checks
  Content-Range total, ETag and every pinned member against the live directory, and
  range-fetches exactly `local header + DEFLATE data` of each of the 12 members (about
  520 MB in total). `curl -C -` cannot be combined with `--range`, so resumption appends
  validated 206 sub-ranges to a `.part` file (`--speed-limit 1024 --speed-time 120`, no
  `--max-time`). Each member is checked for local-header name, method and lengths, an exact
  DEFLATE stream end, inflated size, CRC32 and the CSV header. Range SHA-256 values go to
  `download_manifest.json`.
- `build.sh` (`scripts/nshm_build.py`): streams the inflate, parses each row, `float()`s
  columns 3..22 and writes `<d` row-major in source order, giving
  `samples/<id>/nshm_conus_hazard_curve_afe_f64/<scX-vsNNN>_<IMT>.f64`. The index rows carry
  the IML header, site class, Vs30, IMT, site count, min/max (from the stored f64), zero
  count, sha256 and a hash of the lon/lat site sequence. lon/lat themselves are not
  emitted; the grid is the documented regular 0.05° lattice.
- `verify.sh` (`scripts/nshm_verify.py`): an independent whole-buffer inflate and
  `csv`-module parse. It compares every stored float64 bit for bit and re-applies the
  missing-value policy and monotonicity. It checks index min/max, zero counts and sha256,
  requires the same site sequence in all 12 files, rejects degenerate samples (constant,
  fewer than 10k distinct values, more than 5% zeros), and checks manifest
  `sample_count`/`total_size_bytes`.

Missing-value policy (build and verify): an empty, NaN/Inf or negative AFE field, a wrong
field count, an off-lattice site or a non-monotone curve is fatal. `0.0` is kept verbatim.

## License

U.S. Government work, public domain. FGDC metadata: `<accconst>None</accconst>`, and
`<useconst>`: "Acknowledgment of the U.S. Geological Survey, National Seismic Hazard
Mapping Project would be appreciated in products derived from these data." The
distribution liability text states "this information product, for the most part, is in
the public domain". Its copyrighted-materials caveat refers to cited text.

## Notes

- Model output (PSHA integral), not a measurement: it is a pinned, versioned, published
  scientific simulation product.
- Realized build (2026-12-16): 12 samples × 7,169,320 float64 = 688,254,720 bytes
  (86,031,840 values); `manifest.toml` `total_size_bytes` matches and verify enforces it.
- Breadth (Strict v2, `zlsim.py gate` on the full build): the verdict is STRONG. The nearest
  family is FENDL elastic cross sections (fdist 0.56, d_bf 0.78), no clone. The next nearest
  is DE440s SPK Chebyshev coefficients (fdist 0.86). The best depth-3 ratio is only 1.27
  (`zl.sparse_num`), because the mantissas come from decimal text and carry high entropy.
  The production gap is −1.7%, which is near parity. (The earlier probe on partial members
  showed −12.9%; that did not hold up on full files.)
