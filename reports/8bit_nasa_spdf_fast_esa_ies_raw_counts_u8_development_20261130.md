# FAST ESA ion-survey 8-bit count-code development

## Outcome

Accepted `nasa_spdf_fast_esa_ies_raw_counts_u8` with no repair cycle.

The recipe collects the native 8-bit telemetry count codes of the FAST (Fast Auroral SnapshoT Explorer) ion electrostatic analyzer (IESA). Each sweep contributes one 32 angle-bin x 48 energy-step block, and each orbit file is one sample.

It is the ion sibling of the accepted electron recipe `nasa_spdf_fast_esa_ees_raw_counts_u8`, but not a slice of it:
- different analyzer;
- different product and DOI (10.48322/9t9w-1q28 vs 10.48322/0ydx-j139);
- different S3 prefix (`ies/` vs `ees/`), so no file is shared;
- different lattice (32 x 48 vs 32 x 96);
- different window (whole mission vs 2003-2006).

zlsim places it nearest to a synthetic PIV image family, not the electron family.

## Source and rights

- **Source:** SPDF/CDAWeb Level-2 product `fa_esa_l2_ies` (FAST SOC, `_v02`), read from NASA GSFC's anonymous HelioCloud bucket at `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/fast/esa/l2/ies/`.
- **Prefix population:** 45,383 per-orbit files, 1996-10 to 2009, 475.8 GB, listed 2026-11-30.
- **Pinned selection:** 80 files at indexes `floor((2k+1)*45383/160)` of the start-time-sorted listing (orbits 00628 to 50912, 2-7 per calendar year, 0.17-23.3 MB each), 861,557,721 bytes in total.
  - Each file is pinned by size and S3 ETag (single-part MD5, recomputed locally) and must carry the CDF v3 magic.
  - The SHA-256 of `sources.tsv` (`0ab20a0d...968c`) is enforced by both readers.
- **License:** CC0 1.0.
  - The DataCite record for DOI 10.48322/9t9w-1q28, "FAST Electrostatic Analyzer (ESA), Ion Survey 0.625 s Data" (Space Physics Data Facility, 2023), has `rightsIdentifier` `cc0-1.0`.
  - The SPASE record `NASA/NumericalData/FAST/ESA/L2/Ion/Survey/PT0.625S` names `spdx.org/licenses/CC0-1.0`.
  - The NASA Science Data license page states that NASA-led mission data are CC0 with no usage restrictions.
  - `download.sh` re-fetches and checks all three pages.

## Shape and conversion

- **Natural record:** one per-orbit CDF. A sample is that file's kept sweeps in stored record order, shaped `kept_sweeps x 32 x 48`, energy fastest. Column 0 is about 26.8 keV and column 47 about 4.6 eV; the energy table is identical in files from 1996, 1997, 1999, 2005 and 2009.
- **Conversion:**
  - Decode the zVariable `data` (CDF_UINT1 [64,96], GZIP CVVRs with occasional legal plain VVRs, FILLVAL 255).
  - Copy rows 0-31 x columns 0-47 unchanged (1,536 bytes per sweep).
  - Any nonzero byte in the padding is fatal; none occurred.
- **Value meaning:** the onboard quasi-logarithmic compression codes, not decompressed counts. Codes 0-15 equal counts exactly. The pooled histogram shows the frequency jumps at codes 16 and 24 expected where the bin width changes.
- **Sweep policy:**
  - Keep a sweep if valid = 1 and mode/nbins/nenergy = 0/32/48.
  - The interleaved mode_ind 1 sweeps (64 x 48) are a different lattice and are dropped.
  - A sweep containing 255 is kept only if its `data_quality` counter-overflow bit (2) is set and no angle row is entirely 255; otherwise it is dropped as fill.
- **File skip rules:** a file yields no sample if it keeps fewer than 1,000 values or if 90% or more of its kept values are zero.

## Accepted output

- **Source records:** 151,025.
- **Sweeps:** 60,210 kept. Dropped: 90,553 other-mode (mode_ind 1), 0 invalid, 262 fill.
- **Fill sweeps:** every one of the 262 is 255 in all 1,536 cells. All mode-0 sweeps of orbits 28602 (2003-10-16) and 46554 (2008-03-03) are like this, so those two files are skipped.
- **Overflow:** 6,557 kept sweeps carry flagged-overflow 255. That is 63,302 values (0.068%) in 41 samples, at most 0.67% of any one sample.
- **Accumulation:** 59,680 kept sweeps at 1.9 s or more (about 2.5 s) and 530 below 1.9 s (about 1.27 s). 529 of the short ones are in orbit 02383 (1997-03).
- **Primary samples:** 78, covering all 14 years 1996-2009.
- **Primary values and bytes:** 92,482,560.
- **Sample size:** 10,752 to 2,128,896 bytes (median 1,188,096). Sweeps per sample: 7 to 1,386 (median 773.5).
- **Per sample:** zero fraction 0.0156-0.8132 (median 0.432), 29-256 distinct codes, maximum code 28-255.
- **Pooled histogram:** 0 = 42.27%, 1 = 14.19%, 2 = 7.38%, 3 = 4.99%, codes 0-15 = 88.24%. Codes 230-254 decay smoothly (3,234 down to about 1,600 each) beneath 255 at 63,302.
- **zlsim breadth:** OK. The nearest family is `hf_pivtools_turbulent_channel_synthetic_particle_images_u8` at distance 0.0746 (loss 0.0444, mode share 0.729).

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself (exit 0).
  - Its verifier (`verify_samples.py`) imports neither `cdfrange.py` nor `fast_ies.py`; it has its own zVDR/VXR walk with `gzip.decompress`.
  - It byte-matched all 78 samples, recomputed every index field and the `ingest_stats` totals over all 80 files, re-derived both skips, and checked the 14 years and the manifest totals.
- **Local-only build:** `build.sh` only runs the self-test and `fast_ies.py build` against `.data/downloads`.
- **Bytes (stdlib scan of all 60,210 sweeps):**
  - Every energy column is 55-72% nonzero, rising toward the low-energy end, and angle rows carry data in 99.3% of sweeps. No hollow padding survives the crop.
  - 255 clusters in energy columns 44-47 and in particular angle sectors (rows 0-5 and 20-31). Of about 237k neighbour slots, 207k hold codes 224-255, and only 3 of 63,302 cells have all four neighbours below 64. This is coherent counter saturation, so keeping flagged 255 is justified.
  - The electron recipe dropped all 255 because its 255s were partly isolated spikes; the ion data does not show that pattern.
  - Native quirks, left as published:
    - 193 all-zero sweeps, about 2 per orbit at file edges (109 of their repeats are consecutive);
    - 252 isolated bit-flip-like spikes (codes 128/160/192 between near-zeros), 169 of them in orbit 45068, i.e. 0.0003% of values.
- **Rights:** I read the local DataCite JSON, SPASE page and NASA license page. All state CC0 for this product. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --url` on the `ies/` prefix, the DOI and the SPASE URL matched only same-host or same-path SPDF recipes for other products.
  - `--terms` (fa_esa_l2_ies, IESA, Ion Survey, fast_esa_ies, 9t9w-1q28) found nothing in the registry or downstream.
  - The breadth-key query found no other recipe on the same instrument line. The same measurement type and archive appear only in the electron sibling, which is byte-distant per zlsim.
  - All 80 pinned keys are under `/l2/ies/`.
- **Documentation inaccuracies:** neither affects the data, and neither justified spending a repair cycle.
  1. README "Realized output" says "Distinct values per sample: 87-256"; the true range is 29-256. Six short or quiet orbits sit below 87, the lowest being the 7-sweep orbit 01223 at 29.
  2. README "Scripts" says `scripts/cdfrange.py` is "copied unchanged". In fact it has one change, documented in its own header: plain VVR leaves are accepted inside GZIP variables, which is legal CDF. The independent verifier reads both leaf types and agrees byte for byte.
