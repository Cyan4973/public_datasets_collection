# FAST ESA electron-survey 8-bit count-code development

## Outcome

Accepted `nasa_spdf_fast_esa_ees_raw_counts_u8` after one repair cycle.

This is the corpus's first raw space-plasma particle-count family. It holds the native 8-bit telemetry count codes of the FAST (Fast Auroral SnapshoT Explorer) electrostatic analyzer for electrons, one 32 angle-bin x 96 energy-step block per sweep. The closest local material is RBSP REPT Level-3 electron flux. That is a calibrated float64 energy x pitch-angle distribution from a solid-state telescope on another mission, so it is a different instrument class, quantity and width.

Repair cycle 1 corrected three things: the realized statistics, the code-to-counts figures, and the claim that every sweep was "0.625 s-class". The survey files interleave about 0.63 s fast-survey sweeps and about 2.5 s slow-survey sweeps. The mix is now disclosed, counted per sample in the index, and recomputed by `verify.sh`. The sweep policy, the selection and the sample bytes did not change.

## Source and rights

- Source: SPDF/CDAWeb Level-2 product `fa_esa_l2_ees` (FAST SOC, `_v02`, CDF v3.6), read from NASA GSFC's anonymous HelioCloud bucket at `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/fast/esa/l2/ees/`.
- Prefix population: 37,945 per-orbit files from 1996-08 to 2006-12, about 752 GB.
- Pinned selection: 50 files, 1,099,335,488 bytes. Each is pinned by size and S3 ETag (single-part MD5 or multipart MD5 over 8 MiB parts, recomputed locally). The SHA-256 of `sources.tsv` is enforced by both readers.
- License: CC0 1.0.
  - The DataCite record for DOI 10.48322/0ydx-j139, "FAST Electrostatic Analyzer (ESA), Electron Survey 0.625 s Data", has `rightsIdentifier` `cc0-1.0`.
  - The SPASE record `NASA/NumericalData/FAST/ESA/L2/Electron/Survey/PT0.625S` declares CC0-1.0, names the CDAWeb dataset `FA_ESA_L2_EES`, and links both the SPDF `fast/esa/l2/ees/` directory and HelioCloud.
  - The NASA Science Data license page states CC0 for data from NASA-led missions.
  - `download.sh` re-fetches and checks all three pages.

## Shape and conversion

- **Natural record:** one per-orbit CDF. Each sample is that file's kept sweeps in stored record order, shaped `kept_sweeps x 32 x 96` (energy fastest; column 0 is about 33 keV, column 95 about 9 eV).
- **Regime:** mode_ind 2 only (32 x 96), from files starting in [2003-01-01, 2007-01-01). That window holds 14,176 orbits; 50 are taken at indexes `floor((2k+1)*14176/100)`, 12/13/12/13 per year. The 1996-2002 mode 0/1 sweeps are excluded because they use a different angle and energy lattice.
- **Conversion:** decode the zVariable `data` (CDF_UINT1 [64,96], GZIP CVVRs, FILLVAL 255) and copy angle rows 0-31 unchanged. Rows 32-63 must be zero; a nonzero value there is fatal.
- **Value meaning:** the values are the onboard quasi-logarithmic 16-to-8-bit compression codes. They are not decompressed counts. Codes 0-15 equal counts exactly. Above that, an eflux-ratio probe on orbit 34062 gives 16 ≈ 16.5, 32 ≈ 65.6 and 64 ≈ 265 counts. The code is monotone in counts.
- **Sweep policy:** keep a sweep if valid = 1 and mode/nbins/nenergy = 2/32/96. Drop the whole sweep if it contains 255. Keep sweeps with nonzero `data_quality`, and count them.
- **time_delta:** read only to count the two accumulation kinds; it never selects sweeps.

## Accepted output

- Source records: 95,088. Kept sweeps: 94,943. Dropped: 0 invalid, 3 other-mode, 142 containing 255.
- Kept sweeps with nonzero `data_quality`: 53.
- Accumulation mix of kept sweeps: 59,947 with `time_delta` < 1.5 s (59,945 at about 0.6 s, plus 2 at 0.0) and 34,996 at about 2.5 s. The per-sample short share runs 0-0.84 (median 0.63).
- Primary samples: 50, none skipped.
- Primary values and bytes: 291,664,896.
- Sample size: 669,696-10,472,448 bytes (median 6,246,912). Kept sweeps per sample: 218-3,409 (median 2,033.5).
- Per sample: zero fraction 0.0926-0.4163 (median 0.299), 91-255 distinct codes, maximum code 90-254.
- Pooled histogram: 0 = 29.0%, 1 = 9.55%, 2 = 6.45%, 3 = 4.86%, then a smooth decay. Value 255 is absent.
- zlsim breadth: OK. The nearest family is `mpc_modis_mod15a2h_fpar_u8` at distance 0.0777 (loss 0.0131). Own compression ratio: 2.43.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed. It re-derives all 50 samples with an independent CDF walker, byte-compares them, recomputes every index field (including the two `time_delta` counts) and the `ingest_stats` totals, and checks the manifest totals.
- **Independent decode:** a separate pass with `cdfrange.py` confirmed:
  - every kept 3,072-byte block equals the first 3,072 bytes of its source record;
  - `time_end - time_start` equals `time_delta` in every kept sweep;
  - the 59,947 / 34,996 split;
  - `compno_96` is the constant 1..96 in all 50 files, so the code table is fixed.
- **Bytes:** the energy profile is physical: low counts at keV energies and high counts at the low-energy end. Column 0 has an elevated floor, consistent with first-step retrace. Angle rows are flat.
- **Native quirks:** rare and left in place, as published.
  - Bit-error-like spikes (0xA0/0x90/0xB4 codes between zeros, in angle rows 7/15/23/31) appear in 121 kept sweeps, 1,301 values in total, 103 of those sweeps with `data_quality` 0. Most are in orbits 37000 and 38981.
  - There are 91 all-zero sweeps (about 2 per orbit, at file edges) and 48 consecutive repeated sweeps.
- **README nuance on 255:** about half of the 255s in the dropped sweeps of orbits 38981 and 40950 sit in high-value runs, and the rest are isolated spikes. All of those sweeps have `data_quality` 2 or 6. "Saturated top code" is therefore only part of the story, but every such sweep is dropped, so the output is unaffected.
- **Rights:** I read the local copies of the DataCite JSON, the SPASE page and the NASA license page myself. Each states CC0, and the SPASE record names `FA_ESA_L2_EES`. No credentials appear in any script.
- **Novelty:** `novelty.py` on both resource URLs matched only same-host SPDF recipes for other quantities. The terms hit nothing in the registry or downstream. The breadth-key query returned 0 matches for measurement type, instrument line and archive collection.
