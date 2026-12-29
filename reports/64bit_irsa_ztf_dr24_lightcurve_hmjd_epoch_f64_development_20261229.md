# ZTF DR24 lightcurve epochs (hmjd) float64 development

## Outcome

Accepted `irsa_ztf_dr24_lightcurve_hmjd_epoch_f64`. It is the first Zwicky Transient Facility material in the corpus at any width, locally or downstream.

The recipe emits the native Parquet DOUBLE `hmjd` column of IRSA's original ZTF DR24 lightcurve release. `hmjd` is the Heliocentric Modified Julian Date at mid-exposure of every single-exposure PSF-photometry detection of every lightcurve. One sample is the whole column of one release file (one field / CCD / quadrant / filter), flattened lightcurve after lightcurve with epochs in published order.

The stream is an ascending-per-lightcurve sawtooth. Its values are drawn from a quadrant's shared exposure sequence, plus a per-object heliocentric correction at the 1e-5-day level. Strict v2 rates it STRONG: nearest family is local `hsl_gtfs_static_schedule_numeric:stop_times_shape_dist_traveled_f64` at fdist 0.7124, best_bf 20.2 (top op `zl.tokenize_numeric_sorted`), production gap -32.3%.

## Source and rights

- **Source:** https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24/ (README.txt last modified 2026-01-08). It holds 187,936 Parquet files, one per field / chip / quadrant / filter, all listed in `checksum.md5`.
- **Selection:** 50 evenly spaced start positions in the sorted checksum list. From each, the recipe walks forward to the first file with at most 2^23 hmjd epochs (64 MiB as float64).
  - 487 over-cap files were skipped whole, never truncated. They are mostly dense Galactic-plane field blocks, so high-cadence quadrants are under-represented. This is documented.
- **Access:** anonymous HTTPS range GETs, two per file: the footer (SHA-256 pinned) and the hmjd column chunk. Both must carry the pinned Apache ETag and object size. Each file must still be listed in `checksum.md5` with its pinned MD5.
  - Download: 173,053,550 range bytes plus about 15.8 MB of checksum list and pages (188.9 MB in 510 s).
- **License:** CC0-1.0 under IRSA "Terms of Use of Data Hosted by IRSA" (last updated 2026-11-23).
  - §1.1: public data have "no usage restrictions, and fall under a CC0 license ... This license is conveyed with the data when it is shared with a third party."
  - §1.3 allows commercial use. §1.4 names Euclid and DSS as the only copyrighted exceptions.
  - The AWS Open Data registry entry `ztf.yaml` (ManagedBy IRSA) sets `License:` to that page for the DR24 Lightcurves (DOI 10.26131/IRSA598).
  - ZTF is NSF/partnership-funded, so the basis is IRSA's own public-data grant, not NASA SMD policy.
  - Citation: DOI 10.26131/IRSA598, plus the ZTF/NSF and IRSA acknowledgements.

## Shape and conversion

- **Leaf:** `hmjd.list.item`, optional list<optional double>, max_def 3, max_rep 1. Written by parquet-cpp-arrow 11.0.0 (pandas): single row group, SNAPPY, PLAIN dictionary page plus RLE_DICTIONARY v1 data pages.
- **Decoder:** pure-stdlib Snappy, Thrift compact and RLE/bit-packed levels (`scripts/ztfpq.py`), with a synthetic self-test that runs in download, build and verify.
- **Kept values:** only definition-level-3 elements, copied as exact 8-byte IEEE-754 patterns to little-endian. There is no rounding, sorting, dedup or text round trip.
- **Fatal checks:** any page-walk mismatch (compressed size, uncompressed size, num_values), a repetition-0 count different from the footer row count, any non-finite, out-of-range (58000-61500) or off-lattice value, or decoded min/max different from the footer statistics.
- **Not emitted:** `mag`, `magerr`, `clrcoeff`, `catflags`, `objectid`, `nepochs`, `objra`/`objdec` and the pandas index.
- **Natural record:** the publisher's per field/CCD-quadrant/filter file. Its lightcurve rows average about 88 epochs and share the quadrant's exposure sequence. This is consistent with the NEOWISE per-pixel and Argo per-float file precedents.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 50 (50 distinct fields; 26 zg, 19 zr, 5 zi) |
| Lightcurves | 1,364,676 |
| Primary values | 119,730,828 |
| Primary bytes | 957,846,624 |
| Minimum sample | 39,963 values (ztf_001712_zi_c06_q3, 132 distinct) |
| Median sample | 1,246,677.5 values (gate) |
| Maximum sample | 8,115,610 values (ztf_000828_zg_c16_q1) |
| Distinct epochs per file | 132 to 17,545 |
| Value range | MJD 58198.38 to 60969.55 |
| Dropped null/empty/null-item levels | 0 |
| Within-lightcurve decreases | 0 |

- Aggregate SHA-256 of the samples in index order: `eaceb9b5f56ac24e528b50851ddd4356433487543a3803913435086a94747ca1`
- `samples.jsonl` SHA-256: `ebe3a5ad2b6cbca39a353e145aead10bdf501261a3e56ffe3a2d3a5b590b4f61`

Some descriptive text understates the distinct-epoch range: the manifest says "hundreds to a few thousand" shared epochs, the README gives "500-4,000" probe figures, and the builder summary gives a maximum of 14,853. The realized range is 132-17,545. These are descriptive approximations, not scope claims, so they do not block acceptance.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself. It passed in 1:52: 50/50 byte-identical after independent Dremel reassembly, index and min/max match.
- **build.sh:** grep found no network calls in it or its Python modules.
- **Bytes:** inspected 7 samples with `struct`.
  - Exponent field is 1038 throughout, so IEEE-754 binary64 is correct. Values sit on the 1e-5 lattice and are not float32-representable, so the 64-bit width is honest.
  - Lightcurve restarts every 4.7-264 values (mean epochs per lightcurve varies by file). Mode share is at most 0.023.
- **Near-duplicates:** across all 50 samples, the largest distinct-set containment between any pair is 1.3%.
- **Decode cross-check, independent of the recipe's repetition levels:** on `ztf_000245_zr_c02_q3` I range-fetched the publisher's `nepochs` INT64 chunk (ETag `4fb801-647950fdc0bb4` matched) and split the stored sample by it.
  - All 12,789 lightcurve lengths matched.
  - 365,540 of 365,540 values were consumed.
  - 0 lightcurves were non-ascending.
  - Dictionary size equals the distinct count in all 50 files.
  - The IRSA lightcurve-API comparison could not be done: the service timed out.
- **Rights:** I read the downloaded IRSA terms page, `ztf.yaml` and the ZTF mission page. No ZTF-specific restriction was found.
- **Novelty:**
  - `novelty.py --terms` found no ZTF match in local, registry, ledger or downstream layers.
  - `--url` crashes on a malformed URL in an existing manifest (tooling bug). A manual grep of manifests, registry and ledger found only this candidate.
  - type/instrument/archive queries returned 0/0/0.
  - The downstream 64-bit tree has no ZTF or astronomical exposure-epoch family.
- **Timestamps as primary:** irregular observation-epoch columns are accepted as primary by precedent (e.g. Argo trajectory JULD). This one encodes real survey scheduling and per-object detection subsets, not a uniform sampling clock.
