# FPP-ML-Bench VIRTUS-FPP simulated fringe-projection camera frames uint8 development

## Outcome

Accepted `hf_fppmlbench_virtus_fringe_projection_images_u8` from the authors' Hugging Face dataset `aharoon/fpp-ml-bench`, pinned at revision `4b4a095c2e8018a19dced96d5f8991c1b10ce874`.

This is the corpus's first family of structured-light (fringe-projection profilometry, FPP) camera frames. These are the raw intensity images that phase-shifting profilometry demodulates into depth. A projector lights an object with fringe patterns and a camera records them, deformed by the surface. The frames are rendered by VIRTUS-FPP, a physics-based virtual projector and camera in NVIDIA Isaac Sim (OptiX ray tracing). They are simulated, not captured by a physical camera. They are an upstream published simulation, not a local numericization, like the accepted PIVtools, Procgen and Hypersim precedents.

The nearest existing camera-raster family with fringes is `zenodo_offaxis_dhm_holograms_u8`, which holds physical-camera interference fringes. The novelty label is therefore `new_content_same_modality` rather than the scout's `new_modality`.

## Source and rights

- Source: `https://huggingface.co/datasets/aharoon/fpp-ml-bench`, folder `fpp_synthetic_dataset/<object>/<A0..A300>/A_<k>.png`. That is 50 objects (YCB and NVIDIA Physical AI Warehouse assets) x 6 viewpoints 60° apart x 52 fringe frames, 960x960 8-bit grayscale. The mirror at `mengmengqqq/fpp-ml-bench` is not used.
- Pinned files: 900 PNGs (282,754,408 bytes; 71,837–595,168 bytes each) plus the dataset card (14,812 bytes, sha256 `b457c9c9ab927cca08f2df4c1397ec0069539a2a52ae812dab9cc89f54731567`). Per-file size and LFS sha256 are listed in `pins.tsv`, generated from the tree API by `discover.sh`.
- License: MIT. The pinned card's YAML front matter opens with `license: mit`, the HF API reports `cardData.license = mit`, and the repo is public and ungated. `download.sh` fails if the card's hash or licence line changes. The card names no copyright holder, so attribution goes through the two citations: Lakshman S, Haroon, Li, arXiv:2601.08900 (2026), and Haroon et al., VIRTUS-FPP, arXiv:2509.22685 (2025).

## Shape and conversion

Each natural record is one rendered camera exposure: one PNG frame of one object at one viewpoint. The recipe keeps a fixed frame set, chosen by position, for every viewpoint:

- `A_0`: low-frequency horizontal sinusoidal fringe. This is the card's documented single-shot model input.
- `A_25`: first frame of the high-frequency vertical phase-shift block (about 45 periods across).
- `A_43`: first frame of the binary-stripe block.

The card documents only an "18-step phase shifting + Gray-code" 52-frame sequence. The roles of A_25 and A_43 are inferred from probed frames, and the manifest says so.

`scripts/fpp_frames.py` applies a strict pure-stdlib PNG contract:
- signature and chunk CRCs
- IHDR first, exactly 960x960, bit depth 8, colour type 0, non-interlaced
- consecutive IDAT chunks, no PLTE and no unknown critical chunk
- IEND last with no trailing bytes
- zlib stream ending exactly at 960x961 bytes, filters 0–4

The 960 rows are written top row first, unchanged, as one raw uint8 sample of 921,600 bytes. Build and verify both treat as fatal any constant image, fewer than 16 levels, a modal share above 60 %, or a duplicate decoded payload.

Not emitted: the other 49 frames per viewpoint, `depth_information/`, phase `.mat` files, meshes, point clouds, and the `training_datasets/` copies (A_0 duplicates, some with the background zeroed).

## Accepted output

- Primary samples: 900 (50 objects x 6 viewpoints x 3 frames)
- Values per sample: 921,600 (960 x 960)
- Primary values and bytes: 829,440,000
- Download: 282,769,220 bytes (900 PNGs plus the card)
- Per-sample range: min 0–40, max 194–221; mean 99.3–115.8; distinct levels 173–221 (per-frame minimum: A_0 173, A_25 176, A_43 179)
- Modal share: median 0.0208, maximum 0.0611 (wooden_boards/A120/A_43, a dark shadow mode)
- Order-0 entropy (10 samples per frame): A_0 6.76 bits, A_25 6.77 bits, A_43 5.85 bits. Delta entropy along the fringe direction: 0.61 (A_0 horizontal), 1.05 (A_25 vertical), 0.87 (A_43 vertical).
- Aggregate SHA-256 over `<sample name>\t<sample sha256>` lines: `9c613c03c1c94a8df2d4f23cc2667d0415c969db440b7202a0f5b04a399cd38e` (pinned)
- zlsim breadth: OK, nearest `downstream:mitbih_v1_u8` at 0.0634 (loss 0.0003)

## Judge checks

- `gate.py`: PASS, no warnings. 900 samples, 829,440,000 values, median 921,600, width 8.
- `verify.sh` (run by the judge, exit 0): all 900 frames re-derived byte-identically from the pinned PNGs by `fpp_verify.py`. That code has its own chunk walker, a one-shot inflate and a per-byte unfilter, and shares no decoding code with build. Index fields, statistics, degeneracy bounds, duplicate checks, manifest totals, resource pins and the aggregate pin all pass. The driver's build log shows the selftest passing: 57 synthetic PNGs round-trip through both decoders, and both reject 15 malformed PNGs.
- `build.sh` and the decoders make no network calls, and no script contains credentials.
- Rights: the judge read the pinned card directly. It opens with `license: mit` and describes the `fpp_synthetic_dataset/` fringe images as dataset content.
- Bytes:
  - A 6-tile contact sheet (pitcher/A0 and banana/A60, all three frames) and a full-resolution crop show clean rendered fringe images, with the fringes deforming across each object.
  - The three frames with a dark mode (value 2) are large flat objects (magazine_stack, open_book, wooden_boards at A120, A_43) at 5–6 % share. That is shadow, not fill.
- Redundancy (the main caveat): each frame index shares one flat reference-plane fringe background across all 300 object-viewpoints.
  - The object covers 2.5–11 % of pixels, measured against a 9-object per-pixel median background.
  - Over 12 random cross-object pairs per frame, a median of 49–61 % of pixels are byte-identical, about 93 % are within ±3 DN, and the median MAD is 4–5 DN.
  - Background corner patches differ by only 0–4 DN between objects.
  - This is how FPP scans are acquired, not record duplication. Every sample is a distinct natural record, and none is an exact duplicate.
  - No repair would add diversity: cropping would be local preparation, the background-removed variant would be zero-fill, and fewer viewpoints would only cut coverage.
- Homogeneity: one renderer, camera, projector, exposure chain and DN unit. Only the projected pattern differs, within one documented acquisition sequence, with the same frame set at every viewpoint.
- Novelty: `novelty.py --url/--terms` found no structured-light or FPP material locally, in the registry, in the ledger or downstream. `--type` and `--instrument` each returned 0 matches. The label was lowered to `new_content_same_modality`.
- Minor note: the manifest's "probed frames" statistics (197–215 levels, modal share 2–5 %) are narrower than the realized 173–221 levels and 1.8–6.1 %. The text is labelled as probe values, and the realized numbers are recorded above.
