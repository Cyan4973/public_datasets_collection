# ScreenSpot-Pro (Li et al. 2025, GUI Grounding for Professional High-Resolution Computer Use; Hugging Face likaixin/ScreenSpot-Pro, MIT): Native 8-bit Lossless Desktop Screen-Capture Images of 23 Professional Applications (VS Code, PyCharm, MATLAB, AutoCAD, SolidWorks, Blender, Photoshop, Premiere, Vivado, Quartus, Excel, Word, Stata, EViews, ...; macOS, Windows, Linux), Green Channel of the RGBA PNG, One Complete Screenshot per Sample, UInt8

- Candidate id: `hf_screenspot_pro_professional_gui_screenshot_green_u8`
- Width: uint8
- Quantity: 8-bit green-channel intensity of a lossless PNG screen capture (rendered GUI framebuffer: flat UI fills, sub-pixel and anti-aliased text glyphs, icons, plots, viewport renders). Native capture values, e.g. 3840x2160 RGBA, bit depth 8. Only the G plane is emitted. R and B are statistical siblings and A is constant opacity, so neither is emitted.
- Source: https://huggingface.co/datasets/likaixin/ScreenSpot-Pro
- Resources: https://huggingface.co/datasets/likaixin/ScreenSpot-Pro/raw/main/README.md, https://huggingface.co/api/datasets/likaixin/ScreenSpot-Pro?full=true, https://huggingface.co/datasets/likaixin/ScreenSpot-Pro/resolve/main/images/android_studio_mac/screenshot_2024-11-05_16-01-19.png, https://huggingface.co/api/datasets/likaixin/ScreenSpot-Pro/treesize/main/images
- License: MIT
- License evidence: https://huggingface.co/datasets/likaixin/ScreenSpot-Pro/raw/main/README.md
- License quote: Dataset card front matter: 'license: mit' (README title: 'ScreenSpot-Pro: GUI Grounding for Professional High-Resolution Computer Use').
- Natural record: One complete screenshot PNG (one screen capture), G plane only, row-major as stored (typically 3840x2160 = 8.3M values).
- Estimated samples: 79
- Estimated primary values: 500,000,000
- Estimated download bytes: 170,000,000
- Estimated primary bytes: 500,000,000
- Decode path: curl each pinned PNG under images/<app_os>/ (pin a commit sha; per-file sizes from the HF tree API). Stdlib decode: concatenate IDAT, zlib.decompress, apply the 5 PNG scanline unfilters with bpp=4 (colour type 6, bit depth 8, non-interlaced; reject any other IHDR), keep byte 1 (G) of each pixel. Check that A is constant 255 and record it in the log. Pure-Python unfiltering costs about 30-60 s per 4K image; a 1-in-20 subset keeps the build to roughly 1 h.
- Novelty kind: new_modality
- Measurement type: gui_screen_capture_image
- Instrument line: Operating-system screen capture (macOS / Windows / Linux desktop compositors) of professional application GUIs saved as lossless 8-bit RGBA PNG at native display resolution (up to 3840x2160)
- Archive collection: huggingface:likaixin
- Novelty evidence: novelty.py --terms screenspot / 'screen content' / screenshot / webui: 0 hits across recipes, registry, ledger and downstream. --vocabulary has no screen-capture type: the closest are rendered_icon_rgba (emoji renders), the swisstopo map palette index and natural photos and camera frames. --type gui_screen_capture_image and --archive huggingface:likaixin: 0 members. Screen content is a well-known separate compression regime (HEVC-SCC): long exact runs, repeated glyph bitmaps, few colours per region and sharp edges. It is unlike the noisy camera DN that Strict v2 keeps rejecting.
- Homogeneity: One generation process: lossless capture of a desktop GUI framebuffer into 8-bit RGBA PNG. One plane (G), one unit. The apps and OSes vary the content (light and dark themes, CAD viewports, timelines) but not the representation. Selection is a fixed rule: every 20th PNG in sorted path order over the 1,585 images (~79 screenshots across all 26 app folders). Resolutions vary (4K and others); each screenshot is kept whole, with no tiling.
- Risks: (1) Rights: the card declares MIT, but the screenshots show third-party commercial software UIs and possibly visible document content; the judge may weigh this. No personal data is expected (research-team captures), but the builder should skip any image with visible personal information if the card flags it. (2) Fill: dark-theme or empty-canvas screenshots may have one background value above 80% (fill warning). (3) Value statistics were not probed: fetching one 6.7 MB PNG would mean a payload pull, so distinctness rests on the screen-content regime argument. (4) Pure-Python unfilter is slow on 33 MB of RGBA per 4K image; keep the subset modest. (5) The repo has stray .DS_Store files; filter to *.png.
- Probe evidence: HF API (full=true): 1,619 siblings: 1,585 PNG in 26 images/<app_os>/ folders (e.g. matlab_mac 93, word_mac 84, common_windows 82, android_studio_mac 80, vivado_windows 80, autocad_windows 35, illustrator_windows 31), 26 annotation JSONs. treesize API: images/ = 3,375,113,916 B (mean ~2.13 MB per PNG). 64-byte range GET of images/android_studio_mac/screenshot_2024-11-05_16-01-19.png: valid PNG signature, IHDR 3840x2160, bit depth 8, colour type 6 (RGBA), compression 0, filter 0, interlace 0. HEAD content-length 6,700,822 (x-linked-size matches). Repo is public and ungated.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_203436_971038.jsonl`).
