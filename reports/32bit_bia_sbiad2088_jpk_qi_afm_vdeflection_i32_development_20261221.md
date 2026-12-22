# BioImage Archive S-BIAD2088 JPK QI vDeflection int32 development

## Outcome

Accepted `bia_sbiad2088_jpk_qi_afm_vdeflection_i32`. It holds raw cantilever vertical-deflection (vDeflection) ADC codes from JPK NanoWizard Quantitative-Imaging (QI) force-curve maps of live *E. coli* (Thappeta et al. 2025).

This is the corpus's first AFM force-spectroscopy family. The existing AFM families (`contact_engineering_nanoscope_afm_height_codes_i16`, `contact_engineering_nanoscope_v9_zsensor_height_codes_i32`) are spatially smooth topography height rasters. This recipe is a time-domain deflection signal: at every pixel the tip approaches, indents and retracts, sampled at about 80 kHz. Novelty kind: `new_quantity`. The AFM instrument class is already present; force-curve deflection is a new measured quantity. Strict v2 verdict: OK (nearest `tr_ood:wa_airborne_gamma_k_pct_f32`, fdist 0.291, d_bf 0.10, c_top3 0.22; transformer gap -4.08%).

## Source and rights

- Source: EMBL-EBI BioImage Archive study S-BIAD2088, `Files/Thappeta_2025_1/AFM.tar.gz`
  - 7,835,578,594 bytes
  - ETag `"1d30970e2-64ccb0fe4f840"`, Last-Modified 2026-03-12
- Downloaded scope: bytes [0, 2,800,000,000), fetched as 64 MiB range chunks, each validated for HTTP 206, exact Content-Range and the pinned ETag.
- Prefix SHA-256: `b6236e28c523c904e3736aed5c3a501c557d8adb5feca8fc9557075d32713d0e`
- License: CC BY 4.0
  - Study-level `License` attribute in `S-BIAD2088.json`, with URL https://creativecommons.org/licenses/by/4.0/legalcode
  - DOI 10.6019/S-BIAD2088, released 2025-07-05
  - download.sh re-checks the accession, DOI, license and AFM/QI section text on every run.
- No credentials; no personal data. The only header identity is a generic `jpkuser` field, which is not emitted.

## Shape and conversion

- The prefix decompresses to 3,356,864,608 tar bytes holding 54 members:
  - 3 directory/`.DS_Store` entries
  - 25 complete `AFM/cell_height/*.jpk-qi-data` maps
  - 25 `.jpk-qi-image` fit images (skipped as derived)
  - 1 map cut by the prefix end (dropped)
- Each `.jpk-qi-data` is a ZIP of Java-properties headers and raw channel files. Per pixel, segment 0 (extend) and segment 1 (retract) each hold `channels/vDeflection.dat`, big-endian int32 (lcd-info `integer-data`, encoder `signedinteger`).
- All 25 complete maps share one encoder: multiplier 5.558344915867221E-9 V, offset 1.9149945792863469E-4 V.
- One sample per map:
  - pixels 0..P-1; for each pixel, the extend points as stored (1..N, shortened when the setpoint trigger ends the approach early) followed by exactly N retract points
  - byte-swapped to little-endian, with no scaling
- N per map: 300 in 13 maps, 400 in 8 maps, 500 in 3 maps.
- Ordinal 11 (`cell no1 pro-data-2025.04.24-20.55.57.754`) is dropped. Its header says N=250, but 10,000 of its 10,128 pixels have longer segments.
- Pixel policy:
  - A pixel is skipped if it is incomplete.
  - A map is dropped if more than 1% of its pixels are skipped.
  - In the kept maps, no pixel was skipped.
- Height and measuredHeight are not emitted, because they are smooth piezo ramps.

## Accepted output

- Primary series: `jpk_qi_vdeflection_i32` (int32, little-endian)
- Samples: 24
- Primary values: 180,423,046
- Primary bytes: 721,692,184
- Minimum sample: 2,270,686 values (`cell no16 null-data-2025.04.02-23.46.22.947`)
- Median sample: 6,108,168 values
- Maximum sample: 17,093,231 values (`cell no13 pro-data-2025.03.20-00.11.40.742`)
- Code range across maps: -308,089,760 .. +154,507,412
- Distinct codes per map: 55,004–156,183
- Cells: glycogen, protein-aggregate and control cells, scanned 2025-03-17 to 2025-04-24.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh`, run by me: exit 0. Its independent gzip/tar walk and sequential ZIP parser (CRC and size checks) re-derived all 24 maps byte for byte and independently dropped ordinal 11.
- build.sh uses only the local prefix; curl appears only in download.sh. No secrets in any script.
- Bytes:
  - Code lattice: sorted distinct codes step by multiples of about 105 (best-fit step 105.03, GCD 1). This is native instrument int32 storage, not widening, and the upper bytes are used.
  - Curve shape: inspected pixel curves show an approach baseline with about ±3M-code noise, a contact rise and a retract excursion.
  - Each sample's min and max occur exactly once, so nothing is clipped at a rail.
  - No duplicate maps (first-20k-value fingerprints and SHA-256s are distinct).
  - xz ratio on 1M-value slices: 0.47–0.53 in every map.
- Homogeneity: I extracted QI settings from the 500-, 300-, 400- and 250-point maps myself.
  - Sample rates: 79.79 kHz for the 500- and 300-point maps, 79.11 kHz for the 400- and 250-point maps.
  - The encoder is identical in every map; only ramp length, setpoint and photodiode baseline vary, all within one unit.
- Rights: I read the license attribute and the AFM section (JPK NanoWizard V, QI mode) in the downloaded study JSON.
- Novelty:
  - grep finds no other use of S-BIAD2088, JPK or NanoWizard in datasets, the registry or the ledger.
  - `novelty.py --type/--instrument/--archive` returns 0 members for each.
  - `novelty.py --url` crashed on an unrelated recipe URL that contains a bracket (tool bug), so the host and path check was done by grep.
- Caveats:
  - Single study and single instrument.
  - Curve boundaries inside a sample are recoverable only from the per-pixel headers; the index records extend totals and short-extend counts.
