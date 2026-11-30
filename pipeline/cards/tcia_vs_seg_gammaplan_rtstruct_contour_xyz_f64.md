# TCIA Vestibular-Schwannoma-SEG Elekta GammaPlan DICOM RTSTRUCT Contour Point Coordinates (ROIContourSequence ContourData, patient-space mm) Float64

- Candidate id: `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`
- Width: float64
- Quantity: Radiotherapy structure-set contour vertex coordinates (x, y, z in mm, DICOM patient coordinate system) for tumour and organ-at-risk delineations (vestibular schwannoma, cochlea) drawn in Elekta GammaPlan 10.2.1/11.1.1 on T1-contrast/T2 MRI; interleaved xyz triplets per closed planar contour, z constant within each contour
- Source: https://doi.org/10.7937/TCIA.9YTJ-5Q73
- Resources: https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=Vestibular-Schwannoma-SEG&Modality=RTSTRUCT, https://services.cancerimagingarchive.net/nbia-api/services/v1/getImage?SeriesInstanceUID=1.3.6.1.4.1.14519.5.2.1.273869960852548210966343849276120704763
- License: CC BY 4.0
- License evidence: https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=Vestibular-Schwannoma-SEG&Modality=RTSTRUCT
- License quote: LICENSE file embedded in every getImage ZIP: "The Vestibular-Schwannoma-SEG collection is distributed under the CC BY 4.0 at https://creativecommons.org/licenses/by/4.0/"; live NBIA series metadata: LicenseName 'Creative Commons Attribution 4.0 International License'. TCIA data usage policy additionally forbids re-identification.
- Natural record: One DICOM RTSTRUCT series (one structure set per patient study, ~0.15-1.2 MB DICOM object). Sample = all ContourData (3006,0050) DS values of all ROIContourSequence items concatenated in file order, as float64 xyz triplets.
- Estimated samples: 484
- Estimated primary values: 21,500,000
- Estimated download bytes: 265,000,000
- Estimated primary bytes: 172,000,000
- Decode path: curl NBIA getImage per SeriesInstanceUID (ZIP with 00000001.dcm + LICENSE) -> zipfile -> pure-Python DICOM walk (explicit/implicit VR LE, nested SQ for ROIContourSequence/ContourSequence) -> split each ContourData DS string on '\\' -> float() -> struct.pack('<d'). Verified on a sample: 123 contours, 47,319 values, 7-decimal strings like '17.9728564'. Existing tcia_eclipse_rtdose_u32 recipe has DICOM parsing to reuse.
- Novelty kind: new_quantity
- Measurement type: rt_structure_contour
- Instrument line: Elekta GammaPlan (Leksell Gamma Knife TPS) RTSTRUCT on MRI
- Archive collection: tcia_nbia_vestibular_schwannoma_seg
- Novelty evidence: novelty.py --type rt_structure_contour --archive tcia: 0 same measurement type. Term matches: only tcia_gamma_plan_rtdose_u16 (same collection, but RTDOSE dose voxels u16, a different DICOM object and quantity) and rejected tcia_rtplan_mlc_positions_f32 (RTPLAN). There are no RTSTRUCT/contour recipes in datasets, staging, the registry, the ledger or downstream. The URL host is shared with 8 TCIA image recipes, all pixel modalities at 8/16/32 bits.
- Homogeneity: Single TPS (Elekta GammaPlan 10.2.1 and 11.1.1), one collection and one coordinate convention (mm, patient space). Contour strings carry 6-9 decimal digits (mostly 7), so the f64 mantissa is genuinely used. Do NOT mix in Pediatric-CT-SEG (Varian ARIA, 2-decimal lattice) or Pancreatic-CT-CBCT-SEG (MIM, pixel lattice, few distinct values): different regimes.
- Risks: Byte-similarity risk vs natural_earth_10m_geometry_xy_f64 / geo point coordinate families (all polygon vertex coordinates). Mitigating: xyz triplets with z constant per contour, and mm-scale signed values with 7-decimal precision. 484 RTSTRUCTs over about 242 patients (T1 and T2 structure sets per patient) is fine as natural records. Estimates are extrapolated from one series (47k values per 584 KB DICOM, with collection total 264.9 MB). NBIA API changes would break discovery, so pin the SeriesInstanceUIDs plus FileSize from getSeries.
- Probe evidence: getSeries?Modality=RTSTRUCT returned 67,844 series; Vestibular-Schwannoma-SEG has 484 series, total 264.9 MB, min/median/max 152 KB/584 KB/1.2 MB, Manufacturer Elekta GammaPlan. Downloaded one series (584,076 B): 123 contours, 47,319 values, 30,474 distinct, decimal-digit histogram {7: 37,969, 6: 4,432, 8: 4,118}, 115 distinct z planes. LICENSE text inside the ZIP confirmed CC BY 4.0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_011514_846724.jsonl`).
