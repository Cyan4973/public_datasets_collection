# EcoSIS CABO 2018-2019 Leaf-Level Spectra v2 (Canadian Airborne Biodiversity Observatory, CC BY): SVC HR-1024i Integrating-Sphere Fresh-Leaf Directional-Hemispherical Reflectance and Transmittance Spectra, 400-2400 nm, Float64

- Candidate id: `ecosis_cabo_leaf_reflectance_transmittance_f64`
- Width: float64
- Quantity: Fresh-leaf hemispherical reflectance and transmittance (fraction, 0-1) at 2001 wavelengths (400-2400 nm, 1 nm), measured with a Spectra Vista HR-1024i spectroradiometer and integrating sphere on leaves from about 70 temperate tree, shrub and herb species (Quebec/Ontario forests, grasslands, urban sites). Published as full 15-17 significant-digit decimals.
- Source: https://ecosis.org/package/cabo-2018-2019-leaf-level-spectra-v2
- Resources: https://data.ecosis.org/dataset/a12286ac-929f-4e3e-9b9c-517e10fe4087/resource/a8f5093c-4383-40ad-85ae-4ad0d7a22eff/download/ref_spec.csv, https://data.ecosis.org/dataset/a12286ac-929f-4e3e-9b9c-517e10fe4087/resource/6e1dc4ab-be82-4ab4-8824-10468ce6bd04/download/trans_spec.csv, https://ecosis.org/api/package/cabo-2018-2019-leaf-level-spectra-v2
- License: CC BY (Creative Commons Attribution)
- License evidence: https://ecosis.org/api/package/cabo-2018-2019-leaf-level-spectra-v2
- License quote: "license": "Creative Commons Attribution" (EcoSIS package record for 'CABO 2018-2019 Leaf-Level Spectra v2', doi 10.21232/58kApoRy, organization: Canadian Airborne Biodiversity Observatory)
- Natural record: One leaf spectrum: one CSV row (sample_id) of ref_spec.csv or trans_spec.csv, 2001 band values. Reflectance and transmittance are two primary series. abs_spec.csv (= 1 - R - T) is excluded as derived.
- Estimated samples: 3,960
- Estimated primary values: 7,924,000
- Estimated download bytes: 145,024,329
- Estimated primary bytes: 63,392,000
- Decode path: curl the two CSVs (72,722,132 and 72,302,197 bytes, Range-capable). Python csv.reader: locate header columns '400'..'2400' and parse each to float. The decimals have 15-17 significant digits, so float() gives the exact source double. Skip NA rows per the missing-value policy and pack with struct '<d'. Trait columns (LMA, N, etc.) are not emitted.
- Novelty kind: new_modality
- Measurement type: leaf_optical_spectrum
- Instrument line: Spectra Vista HR-1024i spectroradiometer + integrating sphere (CABO leaf-level protocol)
- Archive collection: ecosis
- Novelty evidence: novelty.py --url data.ecosis.org/... and --terms ecosis, 'leaf spectra', CABO, 'leaf reflectance': no matches anywhere, including downstream. --type leaf_optical_spectrum --archive ecosis: 0 and 0. The registry has no ecosis/leaf entries. Nearest vocabulary types are spectrum_1d (XRD, mass spectra, DESI, soil MIR at 32), hyperspectral_cube (u16 imaging DN) and brdf_tensor (f32 lab BRDF). None is vegetation contact spectroradiometry with integrating-sphere R/T in the VNIR-SWIR. Forestry/ecology is a focus domain.
- Homogeneity: A single EcoSIS package: one instrument (SVC HR-1024i), one foreoptic (integrating sphere), one processing chain (averaged, interpolated and resampled to 1 nm), one band grid (2001 bands), one target state (fresh leaves). Reflectance and transmittance are separate series with the same unit (fraction). Other EcoSIS packages (ASD/PSR instruments, different processing, rounding and licenses) are deliberately excluded. The superseded v1 package holds identical spectra and is not used.
- Risks: (1) Smooth spectra at full mantissa: the processed-f64 zlsim-WEAK pattern is the main risk, though leaf R/T has distinctive red-edge, water-band and chlorophyll structure. (2) About 2,000 spectra per series (inferred from about 36 KB per row in 72.7 MB files; the package spectra_count 7821 spans all three files), giving about 63 MB primary: modest but well above the floor. (3) Values are interpolated/resampled by the publisher (machine-facing published product, no local remap). (4) Leaves within a species are similar, but leaf-to-leaf variation is about 10% (unlike the TSIS 1e-4 near-duplicates). (5) A few NA cells may exist and need a documented policy.
- Probe evidence: EcoSIS API /api/package/search returned 200 packages. /api/package/cabo-2018-2019-leaf-level-spectra-v2 gave license 'Creative Commons Attribution', DOI 10.21232/58kApoRy, resources abs/trans/ref_spec.csv, Instrument Model hr-1024i, Foreoptic integrating sphere. A range GET bytes=0-0 on ref_spec.csv returned 206 with total 72,722,132, and on trans_spec.csv 206 with total 72,302,197. A 120 KB prefix parse of ref_spec.csv: 2001 band columns 400..2400. First row values 0.0416130877175337, 0.041585829550295, ...; band ~1400: 0.236720347261577. Decimal digits: 15 (73%), 16 (19%), 14 (7%). Zero of 4002 values round-trip through f32.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_144434_044325.jsonl`).
