# NeuroVault Collection 6618 (CC0): Individual Brain Charting (IBC, Pinho et al. 2020) Single-Subject First-Level fMRI GLM Z-Statistic Maps, nilearn Native Float64 NIfTI on the 1.5 mm MNI Grid (105x127x105), One Contrast Map per Sample

- Candidate id: `neurovault_ibc_single_subject_zmap_f64`
- Width: float64
- Quantity: Voxelwise Z statistic of a first-level GLM contrast for one IBC subject/session/task contrast (nilearn output; 0.0 outside the brain mask). Signed, spatially smooth inside a contiguous brain mask, with about 70% exact zeros. Native float64 with full 53-bit mantissas: 0% of probed nonzero voxels are float32-exact.
- Source: https://neurovault.org/collections/6618/
- Resources: https://neurovault.org/api/collections/6618/images/?format=json&limit=100, https://neurovault.org/media/images/6618/left-right_button_press.nii.gz, https://neurovault.org/media/images/6618/talk-no_talk_3.nii.gz
- License: CC0 1.0 (NeuroVault site-wide terms for all public collections)
- License evidence: https://neurovault.org/FAQ
- License quote: 13. What license is the data distributed under? All data in NeuroVault (with exclusion of private collections) is distributed under CC0 license.
- Natural record: One NIfTI-1 .nii.gz image = one single-subject Z map (one subject x session x task contrast), 1,400,175 float64 voxels in the stored x-fastest order. Each map is emitted whole as one sample; no tiling.
- Estimated samples: 36
- Estimated primary values: 50,400,000
- Estimated download bytes: 111,000,000
- Estimated primary bytes: 403,000,000
- Decode path: curl each .nii.gz URL taken from the paged NeuroVault API (collection 6618; filter map_type == 'Z map', analysis_level == 'single-subject'). Python gzip/zlib, then parse the 348-byte NIfTI-1 header with struct: assert dim = (3,105,127,105), datatype = 64 (FLOAT64), bitpix = 64, scl_slope in (0,1) and scl_inter = 0, little-endian sizeof_hdr = 348. Read the voxels from vox_offset and emit little-endian float64 unchanged. Pick about 36 maps spread across the paradigms (standard/spatial/social/emotional localizers, syntax-semantics, mental time travel, working memory, ...) and the 12 subjects, chosen deterministically by API id.
- Novelty kind: new_source
- Measurement type: fmri_statistical_map
- Instrument line: Siemens Prisma 3T BOLD fMRI (IBC, NeuroSpin) processed with nilearn first-level GLM
- Archive collection: neurovault_collection_6618
- Novelty evidence: novelty.py (patched copy) with --url https://neurovault.org/collections/6618/ --terms neurovault 'z map' 'brain charting': no URL, recipe, registry, ledger, downstream or downstream_registry matches. --type fmri_statistical_map --archive neurovault: 0. No IBC/ds002685 recipe exists in datasets/, attempts/ or pipeline/. The existing mri_volume families are raw acquisitions or derivatives at 8/16/32 bits (BOLD i16, T1w f32, DTI f32, FreeSurfer u8); there is no 64-bit MRI volume and no statistical-map family at any width.
- Homogeneity: A single map type (all 9,532 images in the collection are 'Z map', 'single-subject', per the API over 1,000 sampled records), a single pipeline (nilearn first-level GLM; the NIfTI descrip field reads 'stat of contrast [array(...)]'), a single grid (105x127x105, 1.5 mm isotropic, MNI) and a single dtype (float64). Contrasts and paradigms vary, but the quantity and unit (unitless Z) and the compression regime (zero mask plus smooth signed field) are the same. Verify must reject any image whose header deviates.
- Risks: (1) Strict v2 could find the smooth in-brain f64 mantissas equivalent to an existing noisy float family; the roughly 70% contiguous zero mask and the 3.7x gzip ratio argue otherwise but are unproven. (2) The Z maps are derived statistics, not raw acquisitions; they are the hosted CC0 artifact, computed natively in float64 by nilearn, not widened. (3) Some IBC contrasts are near-duplicates (e.g. _1/_2/_3 session repeats of the same contrast), so selection should spread across distinct contrasts. (4) The API counts include sessions; cap at about 36 maps (about 400 MB primary) to stay well under 1 GB.
- Probe evidence: API: collection 6618 'Individual Brain Charting dataset extension...' number_of_images 9532; median file_size 3,062,049 B gz. HEAD of talk-no_talk_3.nii.gz: 200, content-length 3,062,183, accept-ranges bytes; a one-byte range GET returned 206. Header of left-right_button_press.nii.gz: dim (3,105,127,105), datatype 64, bitpix 64, pixdim 1.5 mm, slope 1.0, intercept 0.0. Inflated the first 1.5 MB gz: 668,829 voxels decoded, 186,881 nonzero (183,152 distinct), 0.0% float32-exact, sample values 1.1557721001880825... Cross-check: HCP collection 4337 (18,070 maps, 91x109x91 f64) and BrainPedia 1952 (53x63x46 f64) are also full-precision f64, but HCP is set aside because of HCP data-use terms.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_64bit/scout.20261216_103602_590570.jsonl`).
