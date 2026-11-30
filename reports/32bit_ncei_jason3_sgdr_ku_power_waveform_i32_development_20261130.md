# Jason-3 S-GDR Ku-band power waveform int32 development

## Outcome

Accepted `ncei_jason3_sgdr_ku_power_waveform_i32` after one documentation repair cycle.

This is the corpus's first radar-altimeter waveform family. Each sample is one complete half-orbit pass of Jason-3 Poseidon-3B Ku-band (13.575 GHz) 20 Hz echoes, 104 range gates per echo, as stored in the GDR-G S-GDR ("GDR - Expertise dataset") files archived by NOAA NCEI.

The nearest existing material is radar echo power versus delay from radar sounders: `nasa_pds_sharad_radargram_f32` and `nasa_pds_sharad_edr_raw_echo_i8`. This recipe is therefore labelled a new source and a new instrument line, not a new modality.

## Source and rights

- Archive: <https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr/>, one directory per cycle and one NetCDF4 file per pass.
- 24 pinned files: 768,157,169 bytes, with per-file size, ETag, Last-Modified, row count and SHA-256 in `sources.tsv`. The SHA-256 values were recorded on the first download because NCEI publishes no checksums.
- Product pins, checked in every file:
  - `source = "Processing Baseline G v1.01"`
  - `references = "L1 library=V6.2, L2 library=V7.3p2, Processing Pilot=7.2.0"`
  - `institution = CNES`
  - cycle and pass attributes.
- Producer: the Jason-3 Products Handbook §2.5.2 says "The IGDR and GDR families of files are produced solely by CNES, and are available to users from ... NCEI". These are not U.S. Government works, and no public-domain claim is made.
- Distribution: the NCEI ISO record `gov.noaa.nodc:Jason3-xGDR` states "accessLevel: public".
  - Its useConstraints contain only the "Cite as: NOAA/NESDIS OSPO; NOAA/NESDIS OSDPD (2020) ..." request, plus Distribution and Use liability disclaimers.
  - Its one access exception covers only launch-era pre-operational and Cal/Val files.
- Rights rest on this public-access agency distribution with no stated use restriction. The same basis was accepted for `ncei_idd_ionosonde_hourly_critical_frequency_u8` and for the NASA PDS recipes covering CNES-built instruments.
- SPDX: `LicenseRef-NOAA-NCEI-Jason3-Public-Access`. Keep the NCEI citation and the CNES attribution.

## Shape and conversion

- Natural record: one S-GDR pass file, containing the full `/data_20/ku/power_waveform` matrix (n_20hz × 104).
  - Rows are 20 Hz echoes in time order; columns are range gates.
  - Stored values are int32 counts × 1000 (`scale_factor` 0.001, `_FillValue` 2147483647).
- Decode:
  - Uses the repository's pure-stdlib `h5lite.py` for HDF5 metadata navigation.
  - Checks the int32 LE datatype, the deflate(6)-only filter pipeline and chunk dims (R, 35).
  - Inflates each chunk, places it in the n × 104 matrix, and crops the padded edge tiles after checking that the padding is entirely `_FillValue`.
- The stored integers are emitted unchanged; the scale is documented, not applied. C band, 1 Hz data, retrackers and geolocation are not emitted.
- Selection: 24 of the 28 complete cycles with cycle ≥ 614, at evenly spaced indices. In the k-th chosen cycle the pass is 1 + (53k mod 254), so ascending and descending passes alternate on distinct ground tracks.
- Value structure (disclosed in the manifest and README):
  - Within each gate, a pass holds at most 256 distinct values.
  - Each value is round(k × c_g). Here c_g ≈ 1000-1046 is 1000 × the per-gate low-pass-filter correction, and k is the onboard compressed count, from 1 to 1250.
  - All values are below 2^21.

## Accepted output

- Samples: 24 (cycles 614-617, 619-625, 627, 629, 630, 634, 636, 700-703, 705, 708-710; 2025-11-01 to 2026-10-10)
- Primary values: 161,837,624 int32
- Primary bytes: 647,350,496
- Echoes per sample: 57,026-67,035 (1,556,131 total)
- Median sample: 6,785,272 values
- Value range: 0 .. 1,308,617
- Fill echoes: 0
- Zeros: 1.95-7.15% per sample (real noise-floor gates)
- Values > 65535: 43.9-66.0% per sample
- Distinct values per pass: 18,685 (c620_p012) to 24,571 (c630_p182)
- Download kept: 84%
- zlsim: OK. Nearest is `downstream:ncbi_assembly_protein_coding_gene_count_u32` at distance 0.0871 (loss 0.42).

## Judge checks

- `gate.py`: PASS, no warnings. Totals match the manifest and the index.
- `verify.sh`, run by the judge: selftest ok; 24/24 samples byte-identical to the independent decode (own B-tree walk, streamed inflate, row-by-row assembly); index rows and manifest totals re-checked. `build.sh` and the Python make no network calls. The observed SHA-256 values equal the `sources.tsv` pins.
- Bytes, checked with stdlib `array` on c614_p001, c627_p076 and c710_p204:
  - Mean gate profile: a noise floor of about 3-7 counts, a leading edge at gate about 32, a plateau of about 130 counts decaying to about 86. This is a genuine Brown ocean echo. Specular or multi-peak rows appear at pass ends.
  - No duplicate rows.
  - Byte lanes 0-1 are full, lane 2 has 20 values and lane 3 is always 0. The int32 is native and not hollow.
- Lattice, checked on c636_p034: max |value − k × c_g| is 0.7, with c_g = 1041.17 / 1001.53 / 1006.76 at gates 0/50/80. The minimum positive value per gate is identical across cycles 614, 627 and 710, so this is one homogeneous regime.
- Rights: the judge fetched the NCEI ISO XML (accessLevel public, Cite-as-only useConstraints, disclaimers) and extracted the text of the OSPO Jason-3 Products Handbook (CNES producer sentence in §2.5.2, MOU data-policy sentence in §2). The scripts contain no credentials.
- Novelty: the URL, term and breadth-key queries find no prior Jason-3 or radar-altimeter family locally, in the registry, the ledger or downstream.
- Minor and non-blocking:
  - The README phrase "not available in this product" differs from the manifest's "not distributed in the S-GDR"; the meaning is the same.
  - "Consecutive up to about 170" is approximate: gate 0 shows gaps in k from about 83 within one pass.
