# ncnr_bt1_powder_diffraction_counts_u16

Raw neutron counts from the NIST Center for Neutron Research (NCNR) **BT-1
high-resolution powder diffractometer**. The instrument has 32 He-3 detectors
spaced 5 deg apart in 2-theta. The recipe emits one sample per ICP raw
step-scan file (`*.bt1`), as little-endian `uint16`, laid out detector-major.

## Source

- Public anonymous HTTPS tree `https://www.ncnr.nist.gov/pub/ncnrdata/bt1/`
  (NCNR data repository, DOI 10.18434/t4201b). It contains 186 cycle
  directories (`199404` .. `202610`) with nested user and experiment
  directories. Each directory has a JSON-LD listing (`?format=jsonld`) that
  reports `contentSize` and `sha256` for every file.
- License: the NCNR Data Management Plan grants "unrestricted use and
  distribution of all NCNR raw data", with attribution to the researchers and
  to NCNR. This is the same grant as the accepted
  `ncnr_ng7sans_ornl_detector_counts_i16`. See `manifest.toml` `[license]`.

## Selection (pinned in `sources.tsv`)

`discover.sh` crawled 2,659 listings on 2026-12-16 and found 34,773 `.bt1`
files (1.39 GB). `scripts/select_sources.py` keeps a file when:
- it sits in a numeric cycle directory;
- its listed size is 10,000..200,000 bytes;
- the listing gives a sha256.

That leaves 30,436 eligible files. Sorted by path, every 2nd file is taken
(starting at index 1), skipping repeated sha256. Result: **15,218 files,
680,979,074 bytes, 184 cycles**. `download.sh` only consumes `sources.tsv`.

## File format (verified on 185 files, one per cycle, 1994-2026)

```
'lacoo018.bt1' 'Jan 26 2003' 1 0 0 0 1 1   20000.    6  'NEUT'  201  'RAW'
  ...captions / free-text sample line...
 15 20 7 0 0 0 0  1.5402  10.0 0.0 5.0  32 ...    <- token 7 wavelength, token 11 #Det
 ...collimation, motor start/step/end, detector efficiencies...
 Detector Relative Scalefactors     CU311          <- monochromator tag
 ...floats...
 Detector Relative Zero Angles      CU311
 Data in 'N' Detector Blocks with N = #scl
$ M4=      3.000  T= 10.0080 C=   1.68 N=           0
$                0               0               0               0     <- auxiliary, NOT counts
 61,30,39,32,19,25,87,31,44,106,39,41,38,48,366,52,187,51,126,143,69,220,47,122,
 99,190,142,119,167,213,191,179                                         <- exactly #Det counts
$ Stat Fail: -- det no. 25 -- av:    22  cur:    47  26-Jan ...         <- ICP message, skipped
...
$ 26-Jan-2003 ...                                                       <- trailer
```

Variants handled strictly:
- **1996-97 block files.** There is no auxiliary `$` line, and count lines
  end with a trailing comma.
- **1994-96 stream files.** There are no `$` lines at all. Counts are
  step-major, 32 per step.
- **Message lines.** `$` lines that contain letters (`Stat Fail`,
  `Rocking motor ...`, the timestamp) may appear between steps only.
- **Stopped scans.** A file may have fewer steps than header `#pts`, but
  never more.

Any other irregularity rejects the whole file. Examples: a step with
≠ #Det counts, two auxiliary lines, or a stray non-count line.

## Selection rule (build)

The rules apply in this order:
1. Step lines without an `M4=` angle (`$  T= ...` temperature scans,
   `$  C= ...` fixed-position scans; no `$ M4=` line in the file): exclude as
   `exclude_not_angle_scan`. These are not 2-theta diffraction patterns.
2. Any other parse error: reject.
3. Type ≠ `RAW`: exclude.
4. Preset tag ≠ `NEUT` (`TIME`-preset scans): exclude.
5. #Det ≠ 32: exclude.
6. Monochromator ≠ `CU311`: exclude.
7. Fewer than 1,000 values (alignment/test scans): exclude.
8. Any count above 65,535: reject. Values are never clipped.
9. All counts zero: exclude.
10. Fewer than 16 distinct count values (near-empty background scans): exclude.
11. Exact duplicate payload: exclude.

**Homogeneity.** Only Cu(311) is kept (λ ≈ 1.54 Å). Ge(311) (λ ≈ 2.08 Å),
Ge(733), Si(531) and Cu(220) give different wavelengths and flux levels, so
they are left out to keep one count regime.

Among the pinned NEUT/RAW 32-detector files, the realized split is:

| monochromator | files |
|---|---|
| Cu(311), kept | 6,719 |
| Ge(311) | 7,696 |
| Ge(733) | 149 |
| Si(531) | 138 |
| Cu(220) | 21 |

The early probes suggested Cu(311) was the majority. Over the whole pinned
set Ge(311) is slightly larger:

| decade | Cu(311) | Ge(311) |
|---|---|---|
| 1990s | 1,083 | 309 |
| 2000s | 3,194 | 2,901 |
| 2010s | 2,532 | 4,025 |
| 2020s | 55 | 566 |

These counts are before the later exclusion rules. Cu(311) was kept as the
single regime because it covers the whole period, 1994-2020, most evenly.

The monitor preset still varies between experiments (1,000-1,060,000 monitor
counts in the kept set). That scales the count level of a scan but
not the generation process: Poisson counts at a fixed monitor per step.
The preset is recorded in the index (`monitor_preset`, `prefactor`) as
metadata only.

## Output

- `samples/<id>/bt1_cu311_detector_counts_u16/<cycle>__<path>.u16le.bin` holds
  32 × n_steps little-endian `uint16` values.
  - It is detector-major: detector 1's full sweep, then detector 2's, and so
    on.
  - Each detector's run is its own coherent diffraction-pattern segment.
  - Scans are never concatenated.
- `index/<id>/samples.jsonl` has one row per sample. Besides the standard
  fields it records `sample_shape` [32, n_steps], `min`/`max`,
  `sample_sha256`, `source_path`/`source_url`/`source_sha256`, `cycle`,
  `file_layout`, `monochromator`, `wavelength_angstrom`, `monitor_preset`
  and `prefactor`.
- `filtered/<id>/decisions.jsonl` records one decision per pinned file.
  `build_summary.json` has the counts per reason.

**Width.** The source stores ASCII integers, with no native binary width.
Kept counts fit `uint16`: realized per-sample maxima run from 20 to 64,964
(median 1,097). Files with a count above 65,535 are
rejected.

## Realized scope

Build of the 15,218 pinned files (2026-12-16):

| decision | files |
|---|---|
| keep | 6,719 |
| exclude_mono_not_cu311 | 8,004 |
| exclude_preset_not_neut | 257 |
| exclude_not_angle_scan | 193 |
| exclude_short_scan | 1 |
| exclude_low_information | 2 |
| reject_count_above_u16 | 7 |
| reject_parse_error | 35 |

- 6,719 samples, 41,086,976 values, 82,173,952 bytes. Cycles: 178, from
  199404 to 202009. No Cu311 NEUT scans appear in the pinned files after
  2020-09.
- 1,152 to 6,464 values per sample (median 6,432, i.e. 201 steps × 32).
- 184 samples use the 1994-96 stream layout; 6,535 use the block layout.
- Monitor presets range from 1,000 to 1,060,000 (index metadata only).
- The 35 parse rejects:
  - 24 early-2004 files whose line 4 lacks the #Det token. #Det is never
    guessed.
  - 6 truncated 1994-96 streams whose count total is not a multiple of 32.
  - 2 files with non-ICP line 1 (`monrec`).
  - 2 1996 files with bare `$` separators.
  - 1 file with more steps than header #pts.

## Breadth (Strict v2 zlsim gate on the full build)

`zlsim.py gate` on all 6,719 built samples (2026-12-16) returned verdict
`OK`, with no redundant series, sibling clones, fill warnings or interleave
warnings.
- Own ratio / best_bf: 2.36; top op `zl.delta_int`.
- Nearest neighbour: `tr_ood:nanopore_raw_signal_i16`, fdist 0.242 against a
  clone threshold of 0.15. Its compression profile is close (d_bf 0.036,
  c_top3 0.061, both under their thresholds), but the feature distance keeps
  it from being a clone.
- Other neighbours, all with fdist ≥ 0.25: local nanopore slow5 i16, LoC
  item years u16, bike-sharing counts, EOBS accelerometer u16.
- The low-count u16 families the screener named (NG7 detector counts,
  MESSENGER GRS, PIXL XRF) are not among the 10 nearest neighbours.

The earlier probe run (116 samples) gave nearest fdist 0.30.

## Scripts

- `discover.sh`: author-time listing crawl (`scripts/crawl_listings.py`, which
  uses curl) and pinning (`scripts/select_sources.py`).
- `download.sh`: batched curl downloads (50 per connection, 1 s pause) of
  `sources.tsv`. Each file is checked for size and sha256 before it is
  renamed into place; re-runs resume. A final audit checks the ICP header
  line.
- `build.sh`: runs `scripts/bt1_recipe.py build`, with the parser in
  `scripts/bt1_parse.py`.
- `verify.sh`: runs `scripts/verify_bt1.py`. This is an independent decoder
  that classifies every line and checks a grammar. It re-derives every
  decision, byte-compares every sample, recomputes min/max from the stored
  `uint16` values, and checks index, manifest scope and degeneracy.
