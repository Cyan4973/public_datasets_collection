# HSMV sys-casa Microptic SCA 200x sperm microscopy frames uint8 development

## Outcome

Accepted `hf_dfl_hsmv_sca_casa_sperm_microscopy_frames_u8`. It holds native 8-bit grayscale camera frames from the CASA subset of **HSMV: A Dataset of Human Sperm Microscopy Videos** (NJIT Data Fusion Lab and Ovation Fertility; Sivri et al., *Scientific Data* 2026, doi:10.1038/s41597-026-08776-x; dataset doi:10.57967/hf/11092). The frames were recorded by a Microptic Sperm Class Analyzer (SCA) computer-assisted semen analysis microscope at 200x.

This is the first sperm phase-contrast microscopy family in the local corpus, and nothing comparable exists downstream. The corpus already has 8-bit microscopy images (BBBC030 DIC, BBBC007 widefield fluorescence, Remoscope brightfield blood, EM counting frames). This family therefore adds a new source and instrument within a known modality; it is not a new modality, despite the scout card's claim. Strict v2 measures it as OK: the nearest family is `bbbc030_cho_dic_images_u8`, at fdist 0.276, d_bf 0.217 and c_top3 0.217.

## Source and rights

- Source: Hugging Face dataset `DFL-KamLab/HSMV_A-Dataset-of-Human-Sperm-Microscopy-Videos`, pinned git revision `25ad3109b14619cd526cffa5f139747b9ebc9e22` (lastModified 2026-12-17)
- Subset: `sys-casa/rawdata`, 27 subject folders, 140 uncompressed AVI clips of exactly 1,179,674,112 bytes each, plus 140 JSON sidecars
- License: CC BY 4.0. The dataset card front matter at the pinned revision declares `license: cc-by-4.0`, and download.sh re-checks that line on every run. The HF API reports cardData.license `cc-by-4.0`, gated false, private false.
- Safety: the card states that the images are microscopy views only, that healthy donors aged 18-35 gave samples under IRB-approved protocols with informed consent, and that no personal identity or clinical history was collected. Only pixel intensities are emitted.

## Shape and conversion

Each clip is RIFF AVI 1.0 with one `vids` stream: BI_RGB, 8 bpp, a 256-entry palette with palette[k] = (k,k,k), 1280x1024, 33,333 µs/frame, and 900 frames (30 s). The movi list holds an empty `00dc` chunk followed by 900 `00db` chunks of 1,310,720 bytes at a fixed stride of 1,310,728 bytes. The idx1 index has 901 entries. All 65 kept clips share an identical layout: first frame at 4104, idx1 at 1,179,659,304.

Because the palette is the identity grey map, each stored index is the grey intensity. Each kept frame's `00db` payload is copied unchanged as raw uint8 in its stored bottom-up row order. There is no palette lookup, flip, crop or re-encode, and none of the AVI framing is emitted.

Selection is content-blind. It keeps every sys-casa clip whose sidecar declares `Magnification: "200"`: 65 of 140, covering all 27 subjects. The 75 400x clips are excluded so the object scale stays fixed, and the sys-opt Swift microscope with its consumer camera is excluded as a different instrument. From each clip, 0-based frames 225 and 675 are kept (7.5 s and 22.5 s into the clip). Each frame is fetched as an exact HTTP range bound to the clip's pinned LFS sha256 (`x-linked-etag`) and size, with an exact Content-Range. Whole clips (76.7 GB for the 65) are never fetched.

## Accepted output

- Series: `sca_casa_200x_frame_u8` (primary, native_numeric, uint8)
- Clips: 65 (27 subjects; 70 washed and 60 unwashed frames; 106 undiluted, 20 at 1:5, 4 at 1:10)
- Primary samples: 130, each 1,310,720 values ([1024, 1280])
- Primary values and bytes: 170,393,600
- Download: 172,001,710 bytes
- Per-frame statistics: min 13-40 DN, max 164-255 DN (median 197), mean 26.8-72.3 DN (median 41.8), most common value covering 5.2-39.0% of pixels (median 19.5%), 112-230 distinct values
- Aggregate SHA-256 of the samples in index order: `c7b772a93e9c456e1492af8cd55094a51be6af35881dd8bcf51f0c6394e473ce`

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`, run by me: `verify ok samples=130 total_bytes=170393600 clips=65 subjects=27`. build.sh and verify.sh use only local files, and the verifier does not import the build parser.
- Selection: I fetched the HF tree API (27 subject folders, 140 AVI files all of 1,179,674,112 bytes) and all 140 sidecars myself. They split into 65 at 200x and 75 at 400x, all SCA at 30 fps. The 200x set equals the 65 pinned clips exactly, and every pinned LFS sha256 matches the tree API oid.
- Pin independence: I range-fetched frame 675 of `sub-HC012_ses-01_run-001` and of `sub-HC025_ses-01_run-003` myself. Both SHA-256 values equal the clips.tsv pins, which closes the builder's open question about 128 pins taken from the first download.
- Bytes: stdlib statistics on 13 frames, and visual renders of four frames after flipping them bottom-up. All show genuine phase-contrast sperm fields, correctly aligned (flat row and column means), with no burned-in text or tracking overlays. The 255 values occur only in two clips, as small clusters on sperm heads (at most 1.1e-4 of pixels). Frames 225 and 675 of the same clip are correlated but not duplicates: 10-23% of pixels are identical, and the mean absolute difference is 1.7-5.9 DN.
- Novelty: novelty.py finds no URL match on huggingface.co/datasets/DFL-KamLab (the full resolve URL crashes the URL parser, so I also grepped datasets/, attempts/ and the ledger for DFL-KamLab, HSMV and HSTLI). Term hits are unrelated (sperm-whale dive depth, Drosophila FLIM, OMIE). The breadth-key query returns 0/0/0. Strict v2 shows no redundant series, sibling clones, fill warnings or interleave warnings.
- Rights: I read the downloaded card front matter and the ethics section, and probed the HF API at the pinned revision. No credentials appear in any script.
- Notes, not blocking: the manifest's missing_value_policy still says "SHA-256 mismatch (once pinned)" although all 130 values are now pinned, and download.sh does not pass `--require-pins` (verify.sh does enforce the pins). The scout card's "5 s clips" was wrong; the README correctly says 30 s.
