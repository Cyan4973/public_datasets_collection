# ESO VLTI PIONIER PICNIC-era raw fringe-scan int16 development

## Outcome

Accepted `eso_vlti_pionier_picnic_raw_fowler_fringe_scan_codes_i16`. It holds raw science fringe-scan exposures from PIONIER, the VLTI 4-telescope H-band integrated-optics beam combiner, taken while it used the Rockwell PICNIC HgCdTe detector (before the late-2014 RAPID upgrade).

This is the first raw long-baseline optical-interferometer detector material in the corpus. The ESO recipes already accepted are:
- GRAVITY reduced OIFITS visibilities (f64);
- ESPRESSO S1D spectra (f64);
- HARPS raw CCD flats (u16, 2-D frames).

Multi-read IR-array ramps already exist through JWST NIRCam uncal cubes (u16), so the novelty is a new source and a new content type (interferometric OPD-scan pixel time streams), not a new modality.

## Source and rights

- Source: ESO Science Archive Facility.
  - Selection: TAP `dbo.raw`, instrument PIONIER, SCIENCE, `FRINGE,OBJECT`, exp_start < 2014-11-01. That gives 22,169 files, of which 3,170 are in the regime size class.
  - Files: anonymous `dataportal_new/file/<dp_id>` (`.fits.Z`, Unix-compress LZW).
- Pinned: 67 dp_ids in `sources.tsv`, each with size, 128 KiB prefix SHA-256, primary-header SHA-256, DATE-OBS, object and programme.
  - `download_plan.tsv` records the full `.Z` SHA-256 and the decompressed size and SHA-256.
  - Download: 2,331,063,694 B.
- License: CC BY 4.0. The ESO data access policy says "All data in the ESO archive retain ESO's copyright, and are distributed according to the terms of the Creative Commons Attribution 4.0 International license". It also says raw and processed files "may be distributed by third parties ... Credit to the ESO provenance of the data must be acknowledged, and the file headers preserved."
  - `download.sh` re-checks these sentences on every run.
  - The original files and headers stay at ESO under the pinned dp_ids, which the index records with prog_id for attribution.

## Shape and conversion

- **Natural record:** one raw exposure file. Its `IMAGING_DATA` BINTABLE has 51,200 rows (100 OPD scans x 512 steps) of 658 bytes. `DATA1..DATA24` are `12I` with `TDIM (1,3,4)`, i.e. 3 spectral pixels x 4 Fowler reads, pixel fastest. No TZERO/TSCAL/TNULL.
- **Sample:** for each output n = 1..24, the central spectral pixel (cell `3*s+1`, s = 0..3) of every row in read order, outputs concatenated.
  - Shape `[24, 51200, 4]` = 4,915,200 values = 9,830,400 B.
  - Native int16, big- to little-endian swap only.
- **Dropped:** the two edge spectral pixels are near-identical siblings (correlation 0.996-0.998 with the central pixel), so one representative is kept. Lead columns (OPD, TIME, ...) and the other HDUs are not emitted.
- **Regime, enforced at download, build and verify:** FOWLER, NSAMPPIX 4, SMALL prism, NDIT 100, SCAN NREADS 512, DET SAT F, and the exact table layout.
- **Quality policy (fatal):**
  - ADC rail codes at most 0.1%;
  - each output's minimum within -30,000..-22,000;
  - at least 256 distinct codes per output;
  - median per-scan read-0 ramp at least 100 codes;
  - no duplicate samples.

## Accepted output

- Primary samples: 67 (35 nights, 2014-01-11..2014-10-17; 53 objects; 24 programmes; DIT 0.387584 s for all)
- Primary values: 329,318,400
- Primary bytes: 658,636,800
- Sample size: 4,915,200 values for every sample (fixed)
- Code range: -29,035 .. +28,697; per-exposure output minima -29,035 .. -26,600
- Rail codes: 0 in all exposures
- Per-output median scan ramp: 631 .. 33,019 codes
- Distinct codes per output: at least 1,113
- Strict v2: OK. Best depth-3 ratio 2.729 (`zl.range_pack`), production gap 0.0%, mode share 0.09%. Nearest family is Meteo-France SIM2 soil wetness index i16 (fdist 0.382, d_bf 0.072, c_top3 0.114); not a clone. No redundant, sibling, fill or interleave flags.

## Judge checks

- **`gate.py`:** PASS, no warnings.
- **`verify.sh` (re-run by the judge):** `verify_ok samples=67 total_size_bytes=658636800 values=329318400`. Each sample was re-derived along an independent path (gzip -dc, own card parser, struct) and matched byte for byte.
- **Build:** the build log shows the LZW and FITS selftests passing. build.sh and verify.sh have no network access. `unlzw.py` is identical to the accepted HARPS copy. No credentials in any script.
- **Independent FITS parse (judge's own code)** of `PIONI.2014-08-02T01:01:10.177`:
  - the HDU list and regime cards are as claimed;
  - STEPPING_PHASE cycles 1..512 and EXPTIME = DIT;
  - the stored sample matches the raw cells at rows 0/1/777/51199 for outputs 1/6/24.
- **Byte inspection of 4 samples spread across the year:**
  - sawtooth scan ramps from a reset pedestal around -25,600 to -27,000;
  - brightness-dependent ramp heights, with slope modulation inside a scan for a bright target;
  - consistent tens-of-codes steps between the 4 reads of a row;
  - 82% of values in -28,672..-20,481 with a natural tail to positive codes;
  - no duplicates, near-duplicates or rail codes.
- **Rights:** read the policy page sentences from the local evidence copy; they cover raw files and third-party redistribution.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no PIONIER or raw-fringe-scan family.
  - The `--url` mode crashed on an unrelated manifest URL, so the ESO hosts were grepped by hand: only the GRAVITY, ESPRESSO and HARPS recipes use them.
  - The vocabulary lists JWST NIRCam uncal ramps (`raw_space_ramp_cube`), so the label is `new_source`, not `new_modality`.
- **Documentation caveats (minor):**
  - The manifest and README value-range prose comes from the first ~600 decoded rows and is labelled that way. The full output reaches a minimum of -29,035 and a maximum ramp of about 33,000 codes, not the "about -28,400" and "~40,000" stated.
  - The card's claim that the reads fall "as the pixel integrates" is not borne out: integration raises codes across rows, while the 4 reads within a row step down as a readout pattern. Neither affects the material.
