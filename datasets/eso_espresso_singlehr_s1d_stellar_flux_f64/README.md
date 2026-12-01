# ESO VLT ESPRESSO singleHR 1-D stellar spectra: FLUX and ERR (float64)

High-resolution (R ~ 140,000) optical stellar spectra from ESPRESSO, the
fibre-fed cross-dispersed echelle spectrograph at the ESO VLT. The recipe
takes ESO Phase-3 `SCIENCE.SPECTRUM` products: order-merged, flux-calibrated
1-D spectra (S1D) on a fixed 443,262-pixel barycentric (`SPECSYS=BARYCENT`)
wavelength grid from 3772.00274 to 7899.97910 Å (header `TDMIN1`/`TDMAX1`).
The grid is uniform in ln λ, not in λ: dlnλ = 1.66776e-6 per pixel, about
0.5 km/s. The step is therefore 0.00629 Å at 3772.00 Å, 0.00910 Å at about
5459 Å (`SPEC_BIN` = 0.000910401878 nm is the step at the central pixel) and
0.01318 Å at 7899.98 Å. It emits two primary series:

| series | source column | unit | typical range |
| --- | --- | --- | --- |
| `espresso_s1d_flux_f64` | `SPECTRUM.FLUX` (`443262D`) | erg cm⁻² s⁻¹ Å⁻¹ | about 1e-15 to 1e-10, line-dense; exact 0.0 at uncovered grid ends |
| `espresso_s1d_err_f64` | `SPECTRUM.ERR` (`443262D`) | erg cm⁻² s⁻¹ Å⁻¹ | roughly FLUX divided by the per-pixel S/N; smooth |

Both columns are stored natively in the FITS files as big-endian IEEE binary64
with full mantissas (a scout probe found 0% of values float32-exact). The
recipe byte-swaps them to little-endian without any arithmetic. Each product
gives one 3,546,096-byte sample per column. FLUX and ERR are never interleaved.
`WAVE` is identical in every product (`WAVELMIN` and `SPEC_BIN` are checked)
and is not emitted. `SNR`, `QUAL` and `CONTRIB` are not fetched.

Each ADP S1D is the esotk combination of all exposures of one OB (for
example, the WASP-117 product lists 98 associated per-exposure `ES_SFLA` files
with `EXPTIME` 29,400 s), so one sample is one Phase-3 science record, not a
local concatenation.

## Credit and license

All data in the ESO archive "retain ESO's copyright, and are distributed
according to the terms of the Creative Commons Attribution 4.0 International
license (CC BY 4.0)"
([ESO data access policy](https://archive.eso.org/cms/eso-data-access-policy.html),
checked 2026-11-30). Please acknowledge:

> Based on data obtained from the ESO Science Archive Facility, ESPRESSO
> Phase-3 science spectra, under ESO programmes listed in `products.tsv`
> (column `proposal_id`). ESO Science Archive Facility, ESPRESSO processed
> data, DOI https://doi.org/10.18727/archive/21.

ESO's policy requires processed data to cite the data-stream DOI
([ESO Phase-3 data streams](https://www.eso.org/sci/observing/phase3/data_streams.html)).
The products span 39 observing runs from 24 ESO programmes, for example 1102.C-0744 (ESPRESSO GTO),
1104.C-0350, 0102.C-0311 and 103.200L. Instrument reference: Pepe F. et al.
2021, A&A 645, A96. Only products whose `obs_release_date` is before the
2026-11-30 pin are listed (actual range 2019-10 to 2024-10), so none are
proprietary. ESO asks users to stay at or below five concurrent downloads, so
`download.sh` uses 3 parallel workers by default (`PARALLEL`, capped at 5).
The recipe does not redistribute ESO files; it fetches them from ESO.

## Product selection: one mode, one product generation, stars only

`products.tsv` (committed, 79 rows) pins the products. `discover.sh` produced
it from the ESO TAP ObsCore service plus a header check of every chosen
product:

1. TAP query: `obs_collection='ESPRESSO'`, `dataproduct_type='spectrum'`,
   `em_res_power=140000` (singleHR; the 190k UHR and 70k 4-UT MR modes are
   excluded), `access_estsize<20000`, `obs_release_date < 2026-11-30`. This
   returned 2,996 rows.
2. Keep the 6-column 443,262-pixel layout only: `17,700 <= access_estsize <=
   17,950` KB and ORIGFILE `ES_SOBF_*_HR_[12]x1_U[1-4].fits`. This drops the
   half-size 4x2-binned products and the 14 `ES_SFLX` products. The 18-column
   variant (55 MB, with extra `FLUX_EL`/`FLUX_CAL` columns) is already out
   through the size cut.
3. Keep one product generation: `dp_id < 'ADP.2021-09'`. Header sampling
   across ingestion months showed that the April 2021 ingestion is all
   `PROCSOFT = esotk/0.8.4` with `espdr/2.2.1`. Later products use esotk
   0.9.2, 0.9.4, 0.9.6, 0.9.8 and 0.9.9 with espdr 2.3.4 to 3.3.13. They have
   the same layout and grid, but they are a different DRS generation and are
   not mixed in.
4. Keep stars only: drop programme `1102.A-0852` (the GTO quasar targets
   HE 0515-4414, J1333+1649, QSO J0430-4855, QSO J2220-2803) and products with
   `snr <= 0`, which removes the 44 products of target `RA02`
   (4104.L-0074, no signal).
5. That leaves 484 products. Cluster them by sky position (30″, greedy in
   dp_id order) into 79 targets. For each target, rank its products by `snr`
   (descending, then dp_id) and fetch a 96 KiB header prefix, extended when
   the headers are longer. Pin the first product that passes every check
   below. All 79 first choices passed.

The pinned set covers 79 targets and 39 observing runs from 24 ESO programmes. Observations run from
2018-10-25 to 2020-03-22 on all four UTs: 50 products have 1x1 binning and 29
have 2x1. The targets are FGKM dwarfs and subgiants hosting planets (tau Cet,
51 Peg, pi Men, e Eri, WASP and K2 hosts, ...), metal-poor stars (HD 140283,
BD/TYC halo stars), young T Tauri stars in Chamaeleon (CR/CT/VW/VZ/WW/WX Cha;
S/N 12-68) and M dwarfs (Barnard's star, TRAPPIST-1 at S/N 1.1). Per-target
highest S/N runs from 1.1 to 3,108, with a median of about 400. Flux levels
span about 3 orders of magnitude across targets (same unit and generation
process).

## Header checks (discovery, download, build and verify)

The data start is the end of the `SPECTRUM` extension header (its `END` card)
rounded up to 2880 bytes. It is never hardcoded: it ranges from 80,640 to
190,080 bytes across the pinned products. Required keywords:

- primary: `INSTRUME=ESPRESSO`, `PRODCATG=SCIENCE.SPECTRUM`,
  `PROCSOFT=esotk/0.8.4`, `ESO PRO REC1 PIPE ID=espdr/2.2.1`,
  `ESO INS MODE=SINGLEHR`, `SPEC_RES=140000`, `FLUXCAL=ABSOLUTE`,
  `WAVELMIN=377.200274400483`, `SPEC_BIN=0.000910401878263656`, and an
  ORIGFILE matching the pinned value and pattern
- extension: `XTENSION=BINTABLE`, `EXTNAME=SPECTRUM`, `NAXIS1=17730480`,
  `NAXIS2=1`, `PCOUNT=0`, `TFIELDS=6`, `NELEM=443262`, `TTYPE1..6 =
  WAVE/FLUX/ERR/SNR/QUAL/CONTRIB` with `TFORM 443262D` x4 and `443262J` x2,
  `TUNIT2 = TUNIT3 = erg.cm**(-2).s**(-1).angstrom**(-1)`, no `TSCAL`/`TZERO`

## Download (range requests only)

For each product, `download.sh` makes two HTTP range requests:

1. `[0, data_start)`: the primary and extension headers. Their sha256 must
   equal the value pinned in `products.tsv`, and the header checks are rerun.
2. `[data_start + 3,546,096, data_start + 10,638,288)`: the FLUX and ERR
   vectors, which are contiguous in the single table row. The span is fetched
   into a `.part` file, and an interrupted transfer resumes from the bytes
   already received.

Every response must be `206` with the exact `Content-Range` and the pinned
total file size. Transfers are stall-bounded (`--speed-limit 1024
--speed-time 120`), never time-bounded. A FLUX span that is degenerate (all
zero, all non-finite, or fewer than 1,000 distinct values) fails the download.
`product.json` records offsets and the span sha256. Re-runs reuse complete,
hash-consistent products.

Expected transfer: 7,326,720 header bytes plus 79 x 7,092,192 span bytes, or
567,609,888 bytes in total. The full files would be 1.41 GB.

## Build and verify

`build.sh` (local files only) unpacks each column as `>443262d` with `struct`
and writes it as `<443262d` to
`samples/<id>/<series>/<dp_id with ':' replaced by '-'>.bin`. It writes the
index to `index/<id>/samples.jsonl`. Each row has the standard fields plus
`dp_id`, `origfile`, `target_name`, `proposal_id`, finite min/max computed
from the stored values, `zero_count`, `leading_zero_run`,
`trailing_zero_run`, `negative_count`, `nonfinite_count` and `sha256`.
`filtered/<id>/ingest_stats.json` holds per-series totals and any skipped
samples.

`verify.sh` re-derives every sample independently (an `array('d')` byteswap
instead of `struct`). It byte-compares the result with the sample file and
re-checks the pinned header hashes and header layout, the index type, size,
hash, min/max and count fields, the degeneracy rule, the set of files on disk,
and the manifest `sample_count` and `total_size_bytes`.

### Missing values and edge zeros

All values are kept bit-exactly. Where no echelle order covers a grid pixel,
the DRS writes exact `0.0`. In the realized output these occur only as a
leading run at the blue end (1,617 to 1,746 values) and a trailing run at the
red end (896 to 1,627 values), 0.591% to 0.737% per spectrum, with no
interior zeros (`zero_count == leading_zero_run + trailing_zero_run` in every
sample). These zeros are source values and are counted per sample. Low-signal
pixels contain negative noise values, which are also kept; the largest
negative FLUX excursions (down to about -1e-11) occur in noisy blue-end pixels
next to the leading zero run. A sample is skipped, and listed in `ingest_stats.json`, if it has no
finite values, all finite values are zero, it has fewer than 1,000 distinct
values, or more than half its values are non-finite. `verify.sh` applies the
same rule independently.

## Caveats

- S1D is a DRS product: resampled and order-merged onto a common grid, then
  flux-calibrated. It is the official, stable Phase-3 deliverable, not a local
  transform.
- ERR is smooth relative to FLUX. It is a separate primary series so it can be
  judged, or dropped, on its own.
- The nearest 64-bit `spectrum_1d` family in the corpus is
  `mast_jwst_nirspec_g395h_tso_x1dints_flux_f64`: space-based, low-resolution
  infrared transit time series in Jy. This recipe is ground-based optical
  R~140k echelle spectra in erg cm⁻² s⁻¹ Å⁻¹ with dense absorption-line
  forests.

## Files

- `discover.sh`: re-derives `products.tsv` (TAP plus header ranges; metadata only)
- `products.tsv`: the pinned product list
- `download.sh`, `build.sh`, `verify.sh`: the standard recipe scripts
- `scripts/espresso_s1d.py`: FITS header parser, decoders, build/verify and
  the synthetic self-test (stdlib only; never does network I/O)
