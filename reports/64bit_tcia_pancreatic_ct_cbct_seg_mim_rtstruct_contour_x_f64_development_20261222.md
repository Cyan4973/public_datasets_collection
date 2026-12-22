# TCIA Pancreatic-CT-CBCT-SEG MIM RTSTRUCT contour x float64 development

## Outcome

Accepted `tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64` after one repair cycle.

The recipe takes all 130 DICOM RT Structure Sets in TCIA's Pancreatic-CT-CBCT-SEG collection, which covers 40 locally advanced pancreatic cancer patients:
- 40 planning-CT sets
- 80 daily-CBCT sets
- 10 observer-study CBCT sets

All of them were written by MIM Software (6.9.7 for 120 sets, 7.1.6 for 10). Each sample is the x coordinate of every ContourData vertex of one structure set, as float64 little-endian in file order.

Two accepted families share the same DICOM modality: `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64` and `tcia_pediatric_ct_seg_aria_rtstruct_contour_x_f64`. This one differs in three ways:
- **Writer:** MIM, not GammaPlan or ARIA.
- **Precision:** 3-decimal DS on a 0.001 mm lattice that traces voxel boundaries at sub-mm pixel spacing (0.21–0.30 mm modal step).
- **Compressibility:** much higher. The best depth-3 OpenZL ratio is 52.6×, against 11.3× for ARIA and 1.3× for GammaPlan.

Strict v2 measured it as STRONG:
- production gap −30.56%
- nearest family `fare_amount_usd_f64` at fdist 0.331 (d_bf 1.65)
- pediatric ARIA contour family at fdist 0.654, GammaPlan at ≥1.13
- no clone, sibling, fill or interleave flags

The cycle-1 repair corrected three documentation errors, with the sample bytes unchanged:
- The alignment-dependent copy metric was replaced by an exact (x,y,z) per-contour sha1 key.
- The ROI composition is now quantified.
- The oblique-plane tilt axes are described correctly.

## Source and rights

- **Source:** TCIA NBIA REST API v1.
  - `getSeries?Collection=Pancreatic-CT-CBCT-SEG&Modality=RTSTRUCT`, about 113 KB.
  - One `getImage` ZIP per series, holding `LICENSE` + `00000001.dcm`.
- **Collection:** DOI 10.7937/TCIA.ESHQ-4D90. Version 1 (2021-10-15) has 120 RTSTRUCT; version 2 (2022-08-23) adds the 10 observer sets.
- **Pinned:** 130 SeriesInstanceUIDs with StudyInstanceUID, DICOM FileSize, MIM version, SeriesDescription and DICOM sha256 (`pinned_series.tsv`, sha256 `9b5d8c58c667f1390493523da67b98f3f60cb62a080b349fb8e3a21ab568af3f`). NBIA rebuilds the ZIP container on every request, so the DICOM member is pinned instead.
- **Sizes:** DICOM bytes 422,956,282; ZIP transfer about 93 MB.
- **License:** CC BY 4.0, from three sources:
  - every listing row's LicenseURI and LicenseName;
  - the embedded LICENSE: "The Pancreatic-CT-CBCT-SEG collection is distributed under the CC BY 4.0 at https://creativecommons.org/licenses/by/4.0/";
  - the TCIA collection page.
- **Usage policy:** TCIA's data usage policy forbids re-identification. The data are de-identified, samples hold only coordinates, and PatientID is not stored.

## Shape and conversion

Each natural record is one RTSTRUCT object, i.e. one structure set. The build works in four steps.

1. **Object checks.** It checks the pinned DICOM size and sha256, the RTSTRUCT SOP class and modality, the MIM Software Inc. vendor, MIM model and pinned version, and the SeriesInstanceUID.
2. **Walk.** It walks the Implicit VR LE dataset, whose sequences and items have undefined lengths, to ROIContourSequence (3006,0039) > ContourSequence (3006,0040) > ContourData (3006,0050). ReferencedROINumber is mapped to ROIName through StructureSetROISequence; this is used only for index metadata.
3. **Parse.** It splits DS on backslash and requires each token to match `-?\d+(\.\d{1,3})?`. Each contour must have 3×NumberOfContourPoints values, be CLOSED_PLANAR, be planar within 0.005 mm, and be tilted at most 10° from axial.
4. **Emit.** It keeps `values[0::3]` (x) as float64 LE.

There is no rescaling, reordering, resampling or deduplication. y is left out as the in-plane sibling, and z because it is constant per plane.

About the values:
- Only 1.38% are float32-exact, so float64 is the standard decoding of DS. An integer micrometre rescale would be a local remap, and the GammaPlan and pediatric precedents use the same decode.
- MIM contours trace voxel boundaries, so consecutive x values step in multiples of the scan's pixel spacing and form long staircase runs.

Four 7.1.6 observer sets lie on planes tilted 0.07–2.1°:
- 006 is tilted about x.
- 086 and 041 are tilted about y, and 025 about both. In these three, x shifts from plane to plane, giving 11,607–15,384 distinct x per sample (0.77% of values).
- The sets are kept and flagged through per-sample plane-normal fields.

## Accepted output

- Primary samples: 130 (`rtstruct_001.bin` .. `rtstruct_130.bin`)
- Contours: 37,734
- Primary values: 19,877,376
- Primary bytes: 159,019,008
- Minimum sample: 38,001 values
- Median sample: 138,361.5 values
- Maximum sample: 347,221 values
- By MIM version: 6.9.7 has 120 samples and 19,262,359 values; 7.1.6 has 10 samples and 615,017 values
- Coordinate range: x −182.227..180.908 mm
- Distinct x per sample: 405–1,491, except 025/041/086 at 11,607–15,384
- x decimals: 3-place 17,848,066; 2-place 1,827,679; 1-place 170,321; 0-place 31,310
- Modal pixel step per sample: 0.212–0.303 mm (0.244 mm in 57 samples)
- ROI share of values:

| ROI | share |
|---|---:|
| LUNG_L | 30.2% |
| LUNG_R | 40.3% |
| stomach/duodenum | 11.4% |
| small bowel | 10.6% |
| VOI `ROI` | 5.9% |
| observer structures | 1.6% |

  The lung structures appear on the collection page only in the abbreviation key (LL/LR). Their provenance is not described.
- Cross-record copies:
  - Exact (x,y,z) contour redundancy is 745,105 values (3.75%), 97.4% of it LUNG_L/LUNG_R contours carried verbatim between a patient's planning-CT and CBCT sets.
  - The translation-invariant count is 890,233 (4.48%).
  - Six samples have more than half their values copied: 038 0.892, 044 0.745, 062 0.734, 010 0.609, 101 0.604, 055 0.511.
- Aggregate decoded SHA-256 (samples concatenated in pin order): `8fa1e6eaf79e2b8cb47867fc8f1a6ae8575c74dcb9a06abbfc36ce73922085d8`
- Measured breadth: STRONG (best_bf 52.59 `zl.range_pack`, gap −30.56%, nearest `tr_ood:fare_amount_usd_f64` at fdist 0.331)

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` and got verify=ok. It re-derives every sample by a raw tag scan, byte-compares, and recomputes the copy accounting.
- **Local build and credentials:** `build.sh` reads only local ZIPs, curl appears only in `download.sh`/`discover.sh`, and a grep finds no credentials.
- **Independent re-derivation:** my own naive implicit-VR scan of all 130 ZIPs, written separately from both recipe parsers, reproduces every `.bin` exactly. From the same scan I independently recomputed:
  - the redundant count, 745,105;
  - the six samples above 0.5;
  - 104/117 at 43.4%. The builder was right and the prior judge's ≈0.74 expectation was wrong.
- **Plane normals:** the scan also reproduces the oblique-plane table (006 ny −0.034; 086 nx +0.035; 041 nx +0.0013; 025 (−0.018, +0.023), |nx| ≤ 0.020).
- **Struct pass over all 130 samples:**
  - lattice, ranges and decimal mix as listed above;
  - one shared 4 KB prefix (016/085, 5,812 copied lung values), already covered by the copy accounting;
  - no fill (mode share 0.0036).
- **Rights:** I read all 130 cached listing rows (one license pair), the embedded LICENSE in two ZIPs, and the TCIA collection page.
- **Breadth versus the other contour families:** recomputed from the Strict v2 library, the pediatric ARIA family sits at fdist 0.654 with best_bf 11.25, and GammaPlan at 1.13 (local) and 1.24 (tr_ood). This closes the follow-up left in the pediatric report.
- **Novelty:** `novelty.py --url` crashes in `urlparse` ("Invalid IPv6 URL") because of another recipe's bracketed URL. I grepped `datasets/`, `attempts/` and `reports/` instead.
  - The DOI also appears in `tcia_eclipse_rtdose_u32`, which holds 3 RTDOSE dose grids at u32: a different object class and quantity, so there is no source-file overlap.
  - `--type rt_structure_contour` lists only the GammaPlan and pediatric families. The instrument and archive queries matched 0 and 0.
- **Minor wording left in the recipe:** these do not affect the bytes.
  - The README says the collection page "never mentions" the lung structures; it lists LL/LR only in its abbreviation key.
  - The manifest's 0.227–0.228 mm step figure comes from the probes; across samples the step is 0.212–0.303 mm.
  - `deterministic_notes` says sha256 is pinned "where observed", although all 130 are pinned.
