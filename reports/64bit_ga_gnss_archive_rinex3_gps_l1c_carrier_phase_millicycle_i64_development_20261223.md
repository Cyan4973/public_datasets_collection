# GA GNSS Archive GPS L1C carrier phase / C1C pseudorange int64 development

## Outcome

Accepted `ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64`, built from the Geoscience Australia GNSS Data Archive. It has two primary series, one sample per station-day:

- GPS L1 C/A carrier phase (RINEX L1C) in exact millicycles.
- GPS L1 C/A code pseudorange (RINEX C1C) in exact millimetres.

Both are native little-endian int64, taken from all 186 ARGN/AuScope daily 30-s Compact RINEX 3 observation files available for 2025-07-01 (doy 182).

**Relation to existing families.** GNSS carrier phase and pseudorange already exist at 64 bits as float64:

- local: `noaa_cors_rinex_observations_f64`;
- downstream: `noaa_cors_carrier_phase_f64` (OOD) and `noaa_cors_pseudorange_f64` (training).

This recipe is therefore new content in a known modality. It differs from those families in three ways:

- a new source: the GA archive, ARGN/AuScope network;
- the exact restored CRINEX integer instead of a parsed decimal float;
- per-satellite de-interleaving.

On the bytes it is far from them: NOAA CORS phase is at fdist 0.88, pseudorange at 0.85. It is also far from every other 64-bit family (Strict v2 STRONG).

## Source and rights

- Archive: https://data.gnss.ga.gov.au/. The anonymous API `/api/v2/rinexFiles` returns presigned S3 URLs, requested at run time and never stored.
- Files: `<SITE>00CCC_R_20251820000_01D_30S_MO.crx.gz` (CRINEX 3.0 of RINEX 3.04, multi-GNSS).
- Download: 186 files, 1,026,661,678 bytes.
- Pinning:
  - every file by name, API fileSize, S3 versionId and fileId;
  - sha256 for 3 files (ALIC, ANDA, CA07);
  - observed digests are logged to `download_plan.tsv` on every run.
- Station population, from the GA site-log API `corsSites` (2,029 sites):
  - 212 sites have an open ARGN or AuScope tenancy;
  - 6 PRIVATE sites are excluded;
  - the remaining 206 PUBLIC sites have only GA or international tenancies (APREF, ARGN, AUSCOPE, IGS, NPIC, RVS) and no state or commercial CORS network;
  - 20 of those 206 have no daily file for the day, leaving 186.
- License: CC BY 4.0. The GA eCat ISO 19115-3 record "Geodesy - Continuously Operating" has these identifiers:
  - UUID c692fb4b-4d67-719d-e044-00144fdd4fa6
  - eCat 74501
  - DOI 10.4225/25/552B5AAD0C34A
  - record XML sha256 `2b7a8d5eb165e26f109fdcb822705e20476952bba0fe1743af21a54a109cdb9e`

  The record's MD_LegalConstraints reads "Creative Commons Attribution 4.0 International Licence, CC-BY 4.0". Its abstract covers data from the ARGN and AuScope networks. The archive web pages state CC BY 3.0 AU. Both licences are permissive and require attribution to Geoscience Australia.

## Shape and conversion

- Natural record: one station-day RINEX observation file.
- Decoder: gzip, then Hatanaka decoding with the pure-stdlib `crxd1c.py`, imported from the accepted `igs_bkg_rinex3_gps_l1_doppler_i32` recipe.
- Stored value: the restored CRINEX integer (F14.3 × 1000), written unchanged as `<q`.
- Order: satellites in PRN order, then each satellite's epochs in time order.
- Missing values: blank or untracked epochs are skipped, with no fill and no sentinels. LLI/SSI flags are dropped.
- Excluded values: GPS signals other than L1C/C1C and all other constellations.
- Not emitted: off-day, off-grid and non-monotonic epochs. They are still decoded to keep the Hatanaka state exact.
- Selection rules: at least 1,000 values, at least 4 satellites, at most 30% of values ending in 0, and C1C within 1.5e10–3.5e10 mm. No station-day was dropped by these rules.
- Receivers: 104 Trimble Alloy, 77 Septentrio PolaRx5, 3 PolaRx5TR, 2 Trimble NetR9. All align the L1C ambiguity to the range, so every value is above 2^36.

## Accepted output

| Series | Samples | Values | Bytes | Values/sample min / median / max | Range |
|---|---|---|---|---|---|
| `gps_l1ca_carrier_phase_l1c_millicycle_i64` | 186 | 5,908,827 | 47,270,616 | 9,443 / 32,038 / 36,667 | 102,975,274,877..139,232,884,350 |
| `gps_l1ca_pseudorange_c1c_mm_i64` | 186 | 6,042,739 | 48,341,912 | 9,489 / 32,713 / 36,769 | 19,595,538,477..26,495,114,391 |

- Primary total: 11,951,566 values, 95,612,528 bytes, 372 samples.
- Decode errors: 0. Selection drops: 0.
- Aggregate SHA-256 (sample files concatenated in index order):
  - L1C: `a5b774fff1b75e986cc26e898aafaeaa4f6f9e1ed9d99c3881594acf9cf6cba6`
  - C1C: `5e91801cce69e219efb33bbfce86b9353873650f66f9e40403d9539603ee044b`
- Strict v2: STRONG.

| Series | best_bf | top op | gap | Nearest family |
|---|---|---|---|---|
| L1C | 3.92 | delta_int | −12.1% | tr_ood chandra_asol_mnc_ra_dec_roll_f64, fdist 0.180 (d_bf 0.62) |
| C1C | 4.38 | delta_int | −10.8% | chandra_asol, fdist 0.262 |

Strict v2 reports no redundant series, no sibling clones, no fill warnings and no interleave warnings.

## Judge checks

- `gate.py` passes with no warnings.
- `bash verify.sh`, run by me, exits 0. All 372 samples match the independent decoder byte for byte; decisions, segments, index and manifest totals all check.
- build.sh is local-only: no network imports in any script or in `crxd1c.py`, and `git status datasets/` is clean.
- Bytes, inspected with struct on ALIC, ANDA, KBRU and CA07:
  - L1C has 37–38 bits in use (byte 4 varies, bytes 5–7 are zero), so the width is honest;
  - all values in a sample are distinct;
  - per-satellite |d1| median is about 5.5e7 and |d2| median about 2.6e5 millicycles per 30 s, consistent with range rate;
  - L1C last digits are flat.
- Physical decode cross-check: L1C×λ_L1 − C1C changes by a median of 0.18–0.37 m per epoch, i.e. code noise.
- Receiver signatures:
  - Trimble files contain ±1 ms receiver-clock jumps (exactly 1.5754e9 millicycles and 2.998e8 mm) in a median of 2.7% of second differences, at most 10.5%. Steered Septentrio clocks show essentially none.
  - Trimble C1C has a +33% excess at last digits 3 and 8.
  - Both stay within one quantity, unit and lattice, so they are accepted as receiver-level variation, not a regime split.
- Co-located pairs: STR2/STR3, YAR2/YAR3, KAT1/KAT2, HOB2/HOB5, GGT1/GGTN and EDS1/EDSV share about 99% of their second-difference geometry. Their offsets, clocks and noise are independent, so they are not byte duplicates. This is accepted as the natural population of the network.
- Rights: I re-fetched the eCat record myself and its sha256 matches the pin. I grepped the recipe and logs: no presigned credentials (X-Amz/Signature) were found.
- Novelty: `novelty.py` with URL/terms, `--type/--instrument/--archive` and `--vocabulary` finds no GA GNSS archive recipe. The type `gnss_carrier_phase` exists at 64-bit through NOAA CORS f64 and COSMIC RO, hence the label new_content_same_modality. I recomputed fdist against the Strict v2 library:
  - NOAA CORS phase: 0.883; NOAA CORS pseudorange: 0.850;
  - GRAIL KBR1A: 1.50; JANUS i64: 1.57–1.61; tuwien i64: 0.210;
  - L1C vs C1C: 0.115, with d_bf 0.113 (not a clone).
- Caveats:
  - only one day is covered;
  - sha256 is pinned for only 3 of 186 files;
  - the decoder is imported from another accepted recipe, but the in-recipe verify decoder would catch any drift;
  - the README calls 5 of the excluded sites "PROPOSED", while `stations.tsv` labels all 6 PRIVATE. They are excluded either way.
