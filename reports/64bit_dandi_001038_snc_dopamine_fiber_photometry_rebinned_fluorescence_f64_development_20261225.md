# DANDI:001038 SNc dopamine-subtype fiber photometry, raw 470 nm fluorescence, float64: development

## Outcome

Accepted `dandi_001038_snc_dopamine_fiber_photometry_rebinned_fluorescence_f64`. This is the corpus's first fiber-photometry family.

Each sample is the complete raw 470 nm green-fluorescence trace of one implanted optical fiber in one head-fixed treadmill session. The source is `/acquisition/FiberPhotometryResponseSeries/data` (ndx-fiber-photometry), which the publisher binned to 100 Hz from the 4 kHz PicoScope stream. The values are written as native little-endian float64, bit for bit.

The only earlier fiber-photometry attempt was `dandi_001767_striatal_fiber_photometry_raw_f64`. It was rejected as a Strict v2 clone of ClimSim state fields because it was generic noisy full-mantissa photometry. This material is different: each value is an exact bin mean of a coarse scope lattice. Its nearest Strict v2 neighbour is at fdist 0.350.

## Source and rights

- Source: DANDI Archive dandiset 001038, published (immutable) version 0.261209.0921.
  - DOI 10.48324/dandi.001038/0.261209.0921.
  - Azcorra et al., "Unique functional responses differentially map onto genetic subtypes of dopamine neurons" (Nature Neuroscience 2023).
- Size of the published version: 1,238 NWB files (22,761,302,654 bytes) from 102 subjects in 5 genetic cohorts.
- License: CC-BY-4.0, from the version metadata (`"license": ["spdx:CC-BY-4.0"]`, access `dandi:OpenAccess`).
  - `download.sh` re-checks this on every run.
  - It also checks that every pinned asset is OpenAccess, application/x-nwb and Mus musculus.
- Citation: copied verbatim from the version's `citation` field.

## Shape and conversion

**Census.** An HDF5 header census over 4 KiB byte ranges of all 1,238 files (`series_census.tsv`) found the series in 1,190 files: 885 two-fiber files stored as (N, 2) and 305 one-fiber files stored as (N,).
- The 48 files without it are all 46 sessions of Calb-1789..1792 dated 2021-04-06/08, plus 2 sessions of VGlut-A997.
- All eligible files together would be 1.53 GB of float64, above the 1 GB cap.

**Selection.** 26 sessions per cohort, dealt round-robin over subjects sorted by id. Each subject's sessions are spread evenly by path index. That gives 130 sessions covering all 102 subjects, pinned in `sessions.tsv` and recomputed against the live listing on every run.

**Download.** Only HTTP byte ranges of the S3 blobs are fetched:
- 130 single deflate chunks, 62,300,318 bytes;
- 1,207 HDF5 metadata blocks of 4 KiB;
- the version metadata and the listing pages.

That is about 72 MB in total, against 2.50 GB of whole files. Every 206 response must carry the pinned Content-Range total and ETag.

**Reader.** The decode uses the accepted pure-stdlib HDF5 reader from `dandi_001211`. It requires:
- the exact group type and description;
- H5T_IEEE_F64LE data, unit `n.a.`, conversion 1.0, offset 0.0;
- one chunk covering the whole dataspace, deflate level 4 only, filter mask 0;
- `starting_time` rate 100.0.

**Decode.** The chunk must inflate to exactly N × fibers × 8 bytes. Fiber k is every fibers-th 8-byte word starting at k, so no value is reinterpreted.

**Value policy.** NaN bins are kept as stored, as quiet NaN `0xFFF8…`. Any other non-finite word, and any finite |v| > 10, is fatal. The degenerate and duplicate rules dropped nothing.

## Accepted output

| Measure | Value |
|---|---|
| Sessions | 130 (88 two-fiber, 42 one-fiber) |
| Subjects | 102 |
| Recording dates | 2020-01-24 to 2022-10-30 |
| Primary samples (fiber traces) | 218 (Anxa 52, VGlut 45, Calb 41, Dat 41, Raldh 39) |
| Primary values | 21,370,813 |
| Primary bytes | 170,966,504 |
| Sample length, minimum | 27,004 values |
| Sample length, median | 90,017 values (session median 90,517) |
| Sample length, maximum | 210,041 values |
| NaN bins | 90,722 (0.42%); no leading NaN; trailing runs up to 974 bins; at most 6 interior per trace |
| Value range | 0.223–2.808 (per-trace minima 0.223–2.710, maxima 0.296–2.808) |
| Distinct finite values per trace | 1,311–35,236 (median 8,738) |
| Top-value share | at most 1.0% |
| Float32-exact share | 5.4–8.2% |
| Aggregate SHA-256 | `096fa27c946f3764a30838800d5a5f0b58e336dc5225fc03ccf64f264574dafc` |
| Strict v2 | OK. Nearest `local:noaa_coops_water_level:water_level_f64`, fdist 0.350; best_bf 6.80 (top op `zl.tokenize_numeric_sorted`); gap_pct +1.42. No redundant series, sibling clones, fill or interleave warnings. |

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **Verify, run myself (31 s).**
  - The self-test passes, including all 17 corruption rejections and the end-to-end build+verify.
  - Then `verify ok samples=218 bytes=170966504 dropped=0 aggregate_sha256=096fa27c…dafc`, equal to the manifest pin.
  - verify_fp.py decodes independently: `zlib.decompress` and `struct.iter_unpack('<QQ')` against the build's decompressobj and array slicing, with its own group walk.
- **Local-only build.** `build.sh` touches only local files. `meta-plan` fails if a block is missing and has no network path. All network I/O is curl in `download.sh`.
- **Bytes, checked with struct on all 218 samples (8 inspected in detail).**
  - Positive, smooth amplitudes: sd(diff)/sd is 0.04–0.2.
  - The two fibers sit at clearly separate levels (e.g. 0.286–0.322 vs 1.113–1.281 for Anxa-2558), which confirms the de-interleave is correct.
  - Mantissas end in repeating hex digits (…eeeeeef, …5555555, …8888889): exact means of float32 lattice sums divided by 15·2^k. Together with the 5.4–8.2% float32-exact share, this shows float64 is honest, not a widening.
  - No clipping: extremes repeat at most 3 times.
  - No near-duplicates: 1,000-value head windows and mid windows are unique across all traces.
- **Rights.** I fetched the version metadata live; the license and access fields match the cached copy. No credentials in any script. Mouse data only.
- **Novelty.**
  - `novelty.py` by URL finds nothing. By terms (001038, fiber photometry, FiberPhotometryResponseSeries, Azcorra, Dombeck, Awatramani) it finds only the rejected 001767.
  - `--type fiber_photometry_fluorescence` finds no family with the same type or instrument line.
  - Downstream has no photometry, GCaMP or calcium families.
  - The nearest local modality is GCaMP ROI fluorescence traces at f32 (`dandi_001076`), so this is labelled `new_source`, not `new_modality`.
- **Homogeneity.**
  - 207 of 218 traces share the same fine-gap mode (1.017e-5 ≈ 0.002594/255) and the k/15 mantissa signature.
  - The other 11 traces come from 7 VGlut sessions dated 2020-01-24 to 2020-03-05 (1,099,156 values, 5.1%). They use a k/17 bin denominator: period-2 hex repeats …0f0f, …1e1e, …6969, and gap mode 8.97e-6 ≈ 0.002594/289.
  - In those traces the rate, dtype, unit and value scale are identical, and the raw scope step is the same. Only the number of samples averaged per bin differs.
  - I judged this to be within-family acquisition variation, not a regime split. Contrast `dandi_002055`, which excluded a 300 Hz regime on a 20× coarser lattice. The README does not mention this variant; it is recorded here.
- **Documentation note.** The manifest and README give a "median 91,017". That figure is the upper median of the session lengths. The exact medians are 90,517 for sessions and 90,017 for samples.
