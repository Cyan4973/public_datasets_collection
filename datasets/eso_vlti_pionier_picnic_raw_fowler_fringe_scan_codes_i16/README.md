# ESO VLTI PIONIER raw fringe-scan exposures, PICNIC era (FOWLER-4, SMALL prism), int16 detector codes

Raw science exposures of **PIONIER**, the 4-telescope H-band integrated-optics beam
combiner of the ESO Very Large Telescope Interferometer, from the period it used the
Rockwell **PICNIC** HgCdTe detector (before the late-2014 RAPID upgrade). Each sample is the
native signed 16-bit ADC stream of one complete fringe-scan exposure, restricted to the
central spectral pixel of each of the 24 combiner outputs.

## Material

- Instrument line: VLTI PIONIER, 4 ATs or UTs, 6 baselines x ABCD phase quadrature = 24
  outputs, H band dispersed by the SMALL prism over 3 pixels per output.
- Detector: PICNIC, readout mode FOWLER with NSAMPPIX = 4 (4 non-destructive reads of
  every pixel at every OPD step), reset once per OPD scan.
- Exposure (`DPR TYPE = FRINGE,OBJECT`, template `PIONIER_obs_scan`): 100 OPD scans x 512
  steps = 51,200 rows of the `IMAGING_DATA` binary table. Columns `DATA1..DATA24` are
  `12I` with `TDIM = (1,3,4)`: 1 x 3 spectral pixels x 4 Fowler reads, first axis fastest,
  so the central pixel of read `s` is cell index `3*s + 1`. This was checked on real rows
  (indices 0/3/6/9 share one pedestal, 1/4/7/10 another, 2/5/8/11 a third) and on a
  synthetic table with tagged cells (`scripts/selftest.py`).
- Signal: each output stream is a sawtooth of 100 integration ramps. Every scan starts at
  the reset pedestal (about -28,400 to -24,000 codes) and climbs by roughly 600 to 40,000
  codes over its 512 steps depending on target brightness (bright targets reach positive
  codes); the white-light fringe packet
  modulates the slope where the delay-line sweep crosses zero OPD; the 4 reads of a step
  differ by tens of codes. On the first ~600 decoded rows of the 67 pinned exposures, codes span -28,444 to +11,868.

## Sample layout

One sample per raw exposure file, `int16` little-endian, shape `[24, 51200, 4]` =
(combiner output, OPD step row, Fowler read), i.e. DATA1's stream, then DATA2's, and so
on: 4,915,200 values = 9,830,400 bytes. No bias subtraction, Fowler differencing, scaling,
cropping or splitting. The two edge spectral pixels are not emitted: they are near-identical
sibling streams of the central one at offset pedestals, so one representative is kept.

## Selection (`discover.sh`, author-time; result pinned in `sources.tsv`)

1. ESO TAP (`https://archive.eso.org/tap_obs/sync`, `dbo.raw`, URL-encoded ADQL):
   `instrument='PIONIER' and dp_cat='SCIENCE' and dp_type='FRINGE,OBJECT' and
   exp_start<'2014-11-01'` gives 22,169 files (2013-08-21 .. 2014-10-31).
2. Cheap pre-filter: `det_ndit = 100`, `filter_path = 'H,FREE'` (drops ND-filtered files),
   `access_estsize` 28,000-40,000 kB (the 33.7 MB table barely compresses with LZW).
   Result: 3,170 files, 305 (night, object) groups over 51 nights. Night = exp_start - 12 h.
3. The first two objects of every night (97 groups) are probed: 400 kB range GET, partial
   `gzip -dc`, `scripts/pionier_fits.py check-prefix`. That checks the full regime (FOWLER,
   NSAMPPIX 4, SMALL, NDIT 100, 512-step scans, `DET SAT = F`, IMAGING_DATA layout) and
   applies the quality policy to the ~600 decoded rows. Up to 3 files per group are tried in
   time order. The size class turned out to mix in NSAMPPIX 2 and 6 files, FREE-prism files
   and saturation-flagged files, which the probe drops. Outside the size class, author-time
   probes also found NSAMPPIX 1, 1024-step scans and DOUBLE-readout image cubes.
4. All rank-0 groups (one per night), then evenly spaced rank-1 groups up to 72 exposures.

Realized (2026-12-22): 157 files probed, 67 passing groups (35 rank-0 + all 32 passing
rank-1). That is **67 exposures over 35 nights** (2014-01-11 .. 2014-10-17), 53 distinct
objects and 24 programmes, all with DET DIT 0.387584 s. Off-regime probes: 72 NSAMPPIX 2,
3 NSAMPPIX 6, 12 FREE prism, 3 `DET SAT = T`. Download: 2,331,063,694 bytes of `.Z`.
Primary output: 67 x 9,830,400 = 658,636,800 bytes. The archive's PICNIC-era holdings start
in 2013-08, and the 2013 candidates in the size class were all NSAMPPIX 2, so the realized
span is 2014.

## Quality and missing-value policy (build and verify, fatal)

- ADC rail codes (-32768 / 32767) are kept as recorded but may cover at most 0.1% of an
  exposure. None were seen in the probes, and `DET SAT = F` is required;
- every output's minimum (its scan-start reset pedestal) lies in -30,000 .. -22,000. This
  also rejects the RAPID-era code scale (around +3,000);
- every output has at least 256 distinct codes;
- every output's median per-scan ramp of read 0 (row 511 minus row 0 of each scan) is at
  least 100 codes. This rejects dark or no-flux exposures;
- no duplicate samples. Nothing is patched, masked or skipped. A failing exposure stops the
  build, and the fix is to re-pin `sources.tsv`.

## Scripts

- `download.sh`: sequential curl (`-C -`, retries, stall detection, no `--max-time`) into
  `.part` files. It checks the `.Z` magic `1f 9d`, the pinned size, the 128 KiB prefix
  SHA-256, `gzip -t`, the full regime via `gzip -dc | pionier_fits.py check-stream`, and the
  pinned primary-header SHA-256. It writes `download_plan.tsv` with the full `.Z` hash and
  the decompressed size and hash. It also re-checks the ESO policy page sentences.
- `build.sh`: runs `scripts/selftest.py`, then `scripts/build.py`. That uses the pure-stdlib
  LZW decoder `scripts/unlzw.py` (copied from the accepted HARPS recipe), whose output must
  equal the gzip decode recorded at download. It then runs `pionier_fits.walk`, extracts
  with strided array slices, applies the quality policy, and writes the samples and
  `index/<id>/samples.jsonl`.
- `verify.sh`: `scripts/verify.py` re-derives every sample along an independent path
  (`gzip -dc`, its own card parser, struct row unpacking) and requires byte equality. It
  re-applies the quality policy to the stored values and checks the index against pins,
  plan and manifest totals.

## License and provenance

ESO data access policy (https://archive.eso.org/cms/eso-data-access-policy.html): "All
data in the ESO archive retain ESO's copyright, and are distributed according to the terms
of the Creative Commons Attribution 4.0 International license (CC BY 4.0)." It also says
raw and processed files "may be distributed by third parties ... Credit to the ESO
provenance of the data must be acknowledged, and the file headers preserved." All pinned
files are 2014 science data past their proprietary period.

Acknowledgement: *Based on observations collected at the European Organisation for
Astronomical Research in the Southern Hemisphere under the ESO programmes listed in the
sample index (`prog_id`); data obtained from the ESO Science Archive Facility.* PIONIER:
Le Bouquin et al. 2011, A&A 535, A67. The original files with full headers remain at ESO
under the pinned `dp_id`s.

## Novelty

There is no PIONIER or other raw long-baseline-interferometer fringe-scan material in the
local corpus, the registry or the downstream mirror (checked with `novelty.py`). The ESO
recipes already present are GRAVITY reduced OIFITS visibilities (f64), ESPRESSO S1D
spectra (f64) and HARPS raw CCD flats (u16, a 2-D image modality). An early Strict v2 gate on proxy samples from 5 MB prefixes of 6 exposures returned STRONG
(nearest MESSENGER MASCS VIRS DN i16, fdist 0.48). The Strict v2 gate on the full built output
(2026-12-22, `tools/autocollect/strict_v2.py gate`) returned verdict OK: best depth-3 ratio
2.729 (top op `zl.range_pack`), production gap 0.0%, mode share 0.09%, no interleave
warning. Nearest family: Meteo-France SIM2 soil wetness index i16 (fdist 0.382, d_bf 0.072,
c_top3 0.114, so not a clone). Next: LRO Diviner EDR counts u16 (0.504), MOLA MEGDR i16
(0.512), voltage-clamp Im i16 (0.529).
