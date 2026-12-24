# LCROSS NIR Camera 1 raw video frames uint8 development

## Outcome

Accepted `nasa_pds_lcross_nir1_raw_video_frames_u8`, built from the NASA PDS Imaging Node LCROSS archive volume `LCRO_0001` (dataset `LCROSS-E/L-NIR1-2-RAW-V1.0`).

It has one primary series, `nir1_raw_dn_u8`. Each sample is one complete raw frame from the LCROSS shepherding spacecraft's Near-Infrared Camera 1: an InGaAs camera covering 1.4-1.7 µm, with a 320×240 12-bit detector whose output went out as analog NTSC and was re-digitized on the spacecraft to 720×486.

The corpus already has several 8-bit spacecraft camera families (Voyager ISS, Cassini ISS, JunoCam, Viking lander, CTX, HiRISE). This recipe adds a new mission and instrument in that modality: a near-IR analog-video camera, re-digitized, wavelet-compressed for downlink, with dark digitizer edges.

## Source and rights

- Source: `https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/` (PDS3, released 2010-03-17, files Last-Modified 2010-06-09).
- Selection evidence, pinned by size and SHA-256:
  - `INDEX/NIR1_RAW_INDEX.TAB`: 691,476 B, `934990e5…907d`
  - `INDEX/NIR1_RAW_INDEX.LBL`: 4,413 B
  - `CATALOG/NIR1_RAW_DS.CAT`: 11,289 B
- Per-file SHA-256 for all 1,900 `.IMG` and `.LBL` files are frozen in `sources.tsv`. These are recipe-side pins from the first validated download; upstream publishes no checksums.
- Rights: NASA PDS public mission data. Every label names NASA Ames Research Center as producer. The NASA SMD scientific information policy says SMD research data are made publicly available and held as a public trust. The volume carries no restriction or licence text. This is the same basis as the accepted Voyager ISS, JunoCam, Cassini ISS and Viking lander PDS recipes.
- Citation: Colaprete, A., LCROSS NIR1 Raw Data V1.0, NASA PDS, 2010.

## Shape and conversion

1. The index has 1,987 rows.
2. Drop the 88 `TARGET_NAME = TEST_IMAGE` rows (ramps and all-high or all-low initialization frames, including all 46 QUICKLOOK rows). This leaves 1,899 science frames: MOON 1,779 and EARTH 120.
3. Sort by START_TIME and keep every 2nd frame, giving 950 products.

Each detached label must declare:
- RECORD_BYTES 720, FILE_RECORDS 486
- BANDS 1, MSB_UNSIGNED_INTEGER, SAMPLE_BITS 8, OFFSET 0, SCALING_FACTOR 1
- NIR_ENHANCEMENT_MODE OFF
- a phase and target that agree with its index row

The whole 349,920-byte `.IMG` is the IMAGE object and is written unchanged, line-major. There is no rescaling, clipping, rotation or tiling.

Before archiving, the spacecraft's lossy wavelet downlink compression was applied, and the ground pipeline kept only the red channel. Both steps belong to the archived RAW product and are disclosed in the manifest and README.

An exclusion rule drops frames where one value covers 80% or more of the pixels, frames with fewer than 8 distinct values, and byte duplicates. It removed nothing.

## Accepted output

- Samples: 950 (SWINGBY 152, EARTHLOOK1 25, MIRLOOK 32, EARTHLOOK2 35, PREIMPACT 592, IMPACT 114)
- Values per sample: 349,920 (486×720 uint8)
- Primary values and bytes: 332,424,000
- Excluded by rule: 0
- Dominant-value share per frame: max 47.6%, median 9.6%
- Distinct values per frame: 28 to 220, median 212
- Aggregate histogram: largest single value 3.8% (DN 43); DN 0 0.09%; DN 255 0.04%
- Aggregate decoded SHA-256 (samples concatenated in index order): `53ba0dc5af97b038db03e4b2172e6450652dc132a4533a59b2e5012b55039959`
- Strict v2: OK; best_bf 4.27 (top op `zl.tokenize_numeric_sorted`); gap_pct -9.01
  - Nearest family: `nasa_pds_juno_junocam_perijove_rgb_framelets_u8`, fdist 0.239, d_bf 0.32
  - No redundant-series, sibling-clone, fill or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** run independently: `verify_ok emitted=950 excluded=0 total_bytes=332424000`, all 6 phases.
- **Verify independence:** verify.py re-parses the index as CSV, re-derives the selection, re-checks labels with regexes, byte-compares every sample against its source `.IMG`, and checks the manifest totals.
- **Local-only build:** build.py reads only `.data/downloads`.
- **Checksum pins:** pins frozen at 03:21 predate the driver's 03:23 build, which enforced them for all 1,900 files. verify.py does not re-check the pins itself (minor). `download.latest.log` predates the freeze (`sha256_pinned=0`); download.sh itself is unchanged.
- **Bytes**, inspected with stdlib Python from `/tmp/autocollect/…`:
  - Dark Earth-look frames sit at DN ~23-32.
  - Lunar descent frames show terrain and shadow structure, mean ~95.
  - About 90 OPR-15 IMPACT and OPR-12 MIRLOOK frames are near-saturated (mean ~222-228, mostly DN 215-245). They are real data at about 9% of samples.
  - Digitizer edges are dark: columns 716-719 average about 2-5 DN, rows 0 and 485 about 9-13 DN.
  - Consecutive kept frames are never identical: median MAD 0.9-2.4 DN in the lunar phases, about 0.1 in the dark Earth-look phase.
  - No zero-filled rows or columns, and no concatenation.
- **Rights:** I fetched the NASA SMD policy page with curl; the frame labels name Ames as producer; `AAREADME.TXT` has no restriction text. No credentials in any script.
- **Novelty:**
  - `novelty.py --terms lcross LCRO_0001 NIR1` found no prior recipe, registry, ledger or downstream LCROSS entry.
  - `--type/--instrument/--archive` returned 0.
  - The `--url` mode crashed on a malformed URL from another recipe (tool bug), so I grepped the manifests directly: no other recipe uses `/img/data/lcross/`.
  - Labelled `new_content_same_modality` because 8-bit spacecraft camera rasters already exist in the corpus.
- **Card mismatch:** the card's "1,941 non-test" estimate differs from the realized 1,899. The manifest and README state the realized numbers.
