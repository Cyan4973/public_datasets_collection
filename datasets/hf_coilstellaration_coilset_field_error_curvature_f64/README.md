# CoilStellaration coilsets: normalized normal-field error maps on the plasma boundary (float64)

Source: Proxima Fusion, [CoilStellaration](https://huggingface.co/datasets/proxima-fusion/coilstellaration)
(Hugging Face), pinned commit `518e95068887fb4a539f01cd5a319b42c27f355b`. License: **MIT**. The dataset card
front matter says `license: mit` and the body says "**Curated by:** Proxima Fusion **License:** MIT". The
repository is public and ungated. Paper: arXiv:2611.12689 (NeurIPS 2026 Datasets track). Code:
github.com/proximafusion/coilstellaration.

The dataset id still contains `curvature`, because the recipe was first built with `coil_curvatures` series as
well. Those series were dropped: zlsim found them compression-equivalent to an accepted f64 family (see
*Not emitted*).

## What is collected

CoilStellaration pairs 14,496 ConStellaration QI plasma boundaries with randomly sampled engineering
requirements. For each sample, REGCOIL designed a filament coilset, and for two thirds of the samples DESC then
refined it. Every coilset was evaluated with Biot-Savart on the boundary's DESC equilibrium, with currents
scaled to about 1 T on axis. The `metrics` config (343,272 objects, about 200 parquet parts, 213 GB) holds the
full evaluation of each coilset as one JSON object per parquet row. Its large arrays are usually base64 `.npy`
blobs, but some rows store them as JSON nested decimal lists instead (see *Two source encodings* below).

This recipe takes **metrics/part-0.parquet** (1,715 coilsets, 1,069,718,219 bytes) and keeps all 1,715. It
writes one array per coilset, unchanged, as native little-endian float64:

| series | metrics field | shape | meaning |
|---|---|---|---|
| `desc_normalized_field_error_f64` | `normalized_field_error` | 81 x 161 | \|B·n\|/\|B\| on the plasma boundary, DESC-refined coilsets |
| `regcoil_normalized_field_error_f64` | `normalized_field_error` | 81 x 161 | same quantity, REGCOIL-only coilsets |

Each sample is one coilset's metrics object, which is the natural record.

**Field-error lattice.** The array shape is (81, 161). `surf_eval_coords`, checked on every row, shows that
the flat C-order sequence has the poloidal angle θ_k = (k+½)π/81 varying fastest: 81 points over half a
poloidal turn, using stellarator symmetry. The toroidal angle ζ_j = 2πj/(161·nfp) varies slowest: 161 stations
over one field period. A prefix probe confirmed the field-error data follows this order: the mean |Δlog| is
0.12–0.42 at lag 1, 0.54–0.72 at lag 81 and 0.82–1.01 at lag 161. The lattice is identical in normalized
angles for every coilset. The physical toroidal extent depends on nfp (2–5), which is recorded per sample in
the index.

**Why REGCOIL and DESC are separate series.** They are the same quantity under the same evaluation, but the
statistics differ visibly. The median per-sample maximum is 0.044 for DESC and 0.30 for REGCOIL, and the median
per-sample minimum is about 4e-7 for DESC and 6e-6 for REGCOIL. Origin comes from the official `results` table:
a metrics id listed in `results.desc_metrics_id` is DESC, one in `results.regcoil_metrics_id` is REGCOIL. All
343,272 metrics ids map to exactly one origin. In part-0, 818 are DESC and 897 are REGCOIL, and every one passes
the gate. Each sample's index row records `origin`, `source_encoding`, `metrics_id`, `n_coils_per_half_period`
(null in 55 rows, kept as metadata), `n_field_periods`, `shape`, `min`, `max` and `sha256`.

**Not emitted.**
- `coil_curvatures` (n_coils x 401 signed curvature, 1/m). It was built and measured, then dropped. zlsim
  marked both the DESC and the REGCOIL curvature series redundant: the nearest match is
  `bkg_igs_galileo_broadcast_ephemeris_f64:galileo_inav_omega_arg_perigee_rad_f64`, at distance 0.037/0.040
  with under 1% compression loss. Both field-error series were novel (OK).
- `quadratic_flux`: signed B·n with different units. It is redundant with the field-error ratio given |B|.
- `local_quadratic_flux`, `coil_torsions`, and the minor-radius-normalized JSON-decimal duplicates.
- Coordinate arrays, scalars and per-coil summaries.
- The other ~199 metrics parts. Part-0 alone gives 178,922,520 bytes of primary output.

**Two source encodings.** 1,237 of the 1,715 part-0 rows store the arrays as base64 `.npy` blobs. The other
478 (252 DESC, 226 REGCOIL, spread over all 39 row groups) store every array as a JSON nested list of decimals
instead. The decimals come from a shortest round-trip formatter: Python repr digits in a different style,
e.g. `7.175290419593477e-6` or `0.0000569433197665566`. The JSON parser hook requires
`Decimal(text) == Decimal(repr(float(text)))` for every decimal in the object, and rejects NaN/Infinity tokens
and non-float elements. That proves `float(text)` is exactly the double that was serialized, so packing the
list in C order gives the same bytes an `.npy` blob would. On the full build, 0 decimals failed the check. A
probe of 86 list rows found 15–17 significant digits for almost all values, i.e. full precision.

The list rows are almost all nfp=3 (249 of 252 DESC, 224 of 226 REGCOIL), so they look like a separate
generation batch; the blob rows span nfp 2–5. Within nfp=3 the two encodings have matching distributions of
the per-sample maximum:

| nfp=3 | q10 | q25 | median | q75 | q90 |
|---|---|---|---|---|---|
| DESC, list (249) | 0.014 | 0.023 | 0.051 | 0.20 | 0.99 |
| DESC, blob (176) | 0.011 | 0.019 | 0.041 | 0.20 | 1.00 |
| REGCOIL, list (224) | 0.20 | 0.25 | 0.32 | 0.41 | 1.00 |
| REGCOIL, blob (204) | 0.19 | 0.25 | 0.34 | 0.43 | 0.99 |

So both encodings are kept. A consequence is that part-0 over-represents nfp=3: 425 of 818 DESC and 428 of
897 REGCOIL maps. Each index row records `source_encoding` (`npy_blob` or `json_decimal_list`).

**Realized output.**

| series | samples | bytes | from blobs / lists |
|---|---|---|---|
| `desc_normalized_field_error_f64` | 818 | 85,340,304 | 566 / 252 |
| `regcoil_normalized_field_error_f64` | 897 | 93,582,216 | 671 / 226 |

## Inputs (download.sh)

`resources.tsv` lists every byte fetched, each with a pinned size and SHA-256:
- `metrics/part-0.parquet`: the whole file, resumable `curl -C -`. The SHA-256 is the LFS oid. The script also
  checks the PAR1 magic and the footer (1,715 rows, 39 row groups, columns `id`/`json`).
- For each of the 4 `results` parquet files (309 MB in total), only the leading byte range up to the end of
  the `desc_metrics_id` column chunk (1.4–12.5 MB) and the footer (~129 KB) are fetched, by HTTP Range
  request. That is 28.7 MB instead of 309 MB.
- The dataset card, validated for the license text and for the documented metrics and results columns.

Expected download: 1,098,390,819 bytes, including the 16,435-byte card.

## Acceptance gate (build and verify)

A coilset is kept only if all of these hold:
- id and json are non-null.
- The id is unique and is referenced by exactly one results origin column.
- `n_coils_per_half_period` is null or an int between 4 and 8 (metadata only).
- Every JSON decimal is the shortest round-trip form of its double, and there are no NaN/Infinity tokens.
- Each array is either an `.npy` blob with descr `<f8` and `fortran_order` False (with matching
  `content_length` and payload sizes), or a rectangular JSON list of floats. The field-error shape is
  exactly (81,161).
- `surf_eval_coords` has shape (2,81,161) and lies on the lattice above, with nfp between 2 and 5 and
  tolerance 1e-12.
- All values are finite and the field error is non-negative.
- The array is not constant, and its content is not a duplicate.

A failing coilset would be dropped and its specific reason counted in `filtered/<id>/ingest_stats.json`. No
part-0 coilset fails. An earlier build dropped 423 rows under a generic `normalized_field_error` reason; the
real cause was the JSON-list encoding, which this gate now decodes.

## Decoder

`scripts/minipq.py` is copied unchanged from the accepted recipe
`hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64`. It is a pure-stdlib reader that handles the
Thrift compact footer and page headers, raw Snappy, PLAIN dictionary pages, RLE_DICTIONARY indices and
definition levels. `scripts/coilstellaration.py` adds three pieces:
- a `RangeFile` reader over sparse byte ranges, used for the results prefix and footer files
- an `.npy` v1–v3 header parser, and a JSON nested-list packer with the shortest-decimal check
- the gate, build and verify logic

The json column is streamed one row group at a time, since each dictionary page is about 43 MB uncompressed.
The Snappy throughput measured on a real prefix is about 48 MB/s.

Self-tests run on every build and verify:
- `selftest_minipq.py`: synthetic snappy and parquet tests.
- `selftest_coil.py`: synthetic `RangeFile`, `.npy` v1/v2, JSON-list rows in the source's decimal style (packed
  bytes must equal the `.npy` path's bytes), and the gate's rejection cases, including non-shortest decimals,
  NaN/Infinity tokens, int/null/bool elements, ragged or empty lists, missing fields, shape, nfp,
  grid, NaN, inf, negative value, constant array, f4, big-endian or Fortran-order arrays, bad base64, and
  `content_length` mismatch. It also decodes parquet through sparse ranges.

## Scripts

- `download.sh`: fetches the pinned resources and validates license, size, SHA-256 and parquet structure.
- `build.sh`: self-tests, origin map, streaming decode. Writes the samples, the index and the ingest stats.
- `verify.sh`: re-decodes everything independently of the build outputs, and rejects stray series directories. It re-derives every sample and
  compares stored bytes exactly. It also checks the index fields, sha256, and min/max recomputed from the
  stored doubles. It rejects constant, low-distinct-count or duplicate samples, and checks the ingest stats
  and the realized counts and bytes against the manifest.

## Caveats

- Same publisher as the accepted ConStellaration VMEC++ recipe, but a different dataset, generation process
  (coil optimization plus Biot-Savart evaluation) and quantity (boundary field-error maps, not equilibrium
  Fourier spectra).
- The field-error maps are smooth 2-D fields spanning several decades: the per-sample minimum is around 1e-11
  to 5e-4.
- Heavy tails are kept, not filtered. |B·n|/|B| is bounded by 1 by construction. 81 DESC and 73 REGCOIL maps
  reach ≥ 0.99 somewhere, where the local coil field is almost normal to the boundary (poor coil designs or
  coils passing close to the surface).
- nfp=3 is over-represented in part-0, because of the JSON-list batch; see above.
