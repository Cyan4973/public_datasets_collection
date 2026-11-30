# PIVtools Turbulent Channel Validation Dataset (Southampton, CC BY 4.0): Synthetic Planar PIV Particle Images Rendered from JHTDB Channel-Flow DNS (Case A clean, 2048x2048 8-bit TIFF), UInt8

- Candidate id: `hf_pivtools_turbulent_channel_synthetic_particle_images_u8`
- Width: uint8
- Quantity: Per-pixel 8-bit scattered-light intensity of synthetic particle-image-velocimetry recordings: about 85,000 Gaussian tracer particles (diameter ~3 px) in a 1.2 mm laser sheet, positioned from JHTDB turbulent channel DNS (Re_tau ~1000), rendered onto a 2048x2048 planar camera with no sensor noise.
- Source: https://huggingface.co/datasets/MTT69/TurbulentChannel
- Resources: https://huggingface.co/datasets/MTT69/TurbulentChannel/resolve/02ce80485cf859692126cc5f90fdc5b727608951/planar_clean/B00001_A.tif, https://huggingface.co/datasets/MTT69/TurbulentChannel/resolve/02ce80485cf859692126cc5f90fdc5b727608951/planar_clean/B00001_B.tif, https://huggingface.co/datasets/MTT69/TurbulentChannel/resolve/02ce80485cf859692126cc5f90fdc5b727608951/LICENSE, https://huggingface.co/api/datasets/MTT69/TurbulentChannel?blobs=true
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/MTT69/TurbulentChannel/resolve/main/LICENSE
- License quote: 'Creative Commons Attribution 4.0 International (CC BY 4.0) Copyright (c) 2026 Morgan T. Taylor, J. M. Lawson, B. Ganapathisubramani, University of Southampton ... Adapt — remix, transform, and build upon the material for any purpose, even commercially.' The card YAML also says 'license: cc-by-4.0'.
- Natural record: One synthetic PIV camera frame (frame A or B of image pair B0000N) from planar_clean/: an uncompressed 2048x2048 8-bit grayscale TIFF of 4,194,304 values. Take the first ~50 pairs (B00001..B00050, A and B) = 100 frames, in pair order.
- Estimated samples: 100
- Estimated primary values: 419,430,400
- Estimated download bytes: 419,500,000
- Estimated primary bytes: 419,430,400
- Decode path: Pure stdlib TIFF read. Each file is little-endian 'II' with an IFD at offset 8, W=H=2048, BitsPerSample=8, Compression=1 (none), Photometric=1 (min-is-black), one strip at offset 122 with StripByteCounts 4194304 and PlanarConfig 1. Parse the IFD with struct, assert those tags, then slice bytes [stripoff, stripoff+4194304). No decompression is needed. Verified on the headers of planar_clean/B00001_A.tif and planar_noisy/B00001_A.tif.
- Novelty kind: new_modality
- Measurement type: piv_particle_image
- Instrument line: PIVtools synthetic planar PIV camera model (2048x2048, 8-bit, JHTDB channel-flow DNS particles, Case A noise-free)
- Archive collection: huggingface:MTT69
- Novelty evidence: novelty.py --url gives same-host HF matches only. Term 'piv' matches only zenodo_morphodunes_piv_f64 (derived PIV velocity vectors, f64) and its downstream twin; there are no raw particle-image recordings at any width. Byte probe on a 128 KB mid-image strip of planar_clean/B00001_A: 70% exact zeros (dark background), smooth Gaussian blobs up to 255, H0 2.6 bits, delta entropy 3.25 bits. This differs from 8-bit EM counting frames (Poisson 0-3 counts, no smooth peaks) and from the noise-like and smooth-raster u8 families.
- Homogeneity: One case (Case A clean planar), one renderer, geometry and particle density (85k particles, 2048x2048, 8-bit); A and B frames of a pair come from the same process. Do not mix in planar_noisy (Gaussian noise mean 80/std 16, a different regime), the stereo geometries (1440x2080, Scheimpflug) or the 16-bit experimental cam4_normalised images (those are a separate future 16-bit candidate).
- Risks: (1) The value distribution is dominated by 0 (~70%). That is genuine unlit background, not fill, and the judge must accept the justification. (2) Synthetic: this is a published upstream simulation rendering (protocol rule 2 allows real published simulation outputs), not a local numericization. (3) zlsim could find it near sparse-count families (empiar_10511 K2 counting u8) or bitmap-like downstream families (mnist/quickdraw). The smooth 3-px Gaussian peaks reaching 255 and the dense particle field should separate it, but this is untested. (4) Uncompressed TIFFs mean download ≈ primary (~420 MB for 100 frames); keep the cap at about 100 frames. (5) HF xet CDN redirects: use curl -L with resume.
- Probe evidence: HF API: license cc-by-4.0, not gated, revision 02ce80485cf859692126cc5f90fdc5b727608951. planar_clean has 8001 files (33.6 GB, 4000 pairs, about 4.19 MB each); planar_noisy 8000; stereo_* 8000 each; experimental/cam4_normalised 4200 (16-bit 512x1836). 8 KB range GETs returned the TIFF IFDs (8-bit, uncompressed, single strip at offset 122). 128 KB range GETs at row 1024 gave the byte statistics (clean: 219 distinct values, 70.4% zeros, mean 8.1; noisy: H0 6.2, mean 81.5). The README specification table confirms '8-bit TIFF', particle diameter ~3 px and 85,000 particles per image for Case A.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_084201_926066.jsonl`).
