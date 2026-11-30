# STEM-Bank-26 Dual-EELS High-Loss Spectrum Images (Gatan DM4, 2048 Channels at 0.25 eV/channel), Native Float32

- Candidate id: `stembank26_eels_highloss_spectrum_images_f32`
- Width: float32
- Quantity: Electron energy-loss spectrum images from STEM: per scan pixel, a 2048-channel high-loss EELS spectrum of dark-subtracted detector counts at 0.25 eV/channel, covering core-loss ionization edges on a power-law background.
- Source: https://huggingface.co/buckets/ghollyer/STEM-Bank-26
- Resources: https://huggingface.co/api/buckets/ghollyer/STEM-Bank-26, https://huggingface.co/api/buckets/ghollyer/STEM-Bank-26/tree?limit=1000&recursive=true&sort=path, https://huggingface.co/buckets/ghollyer/STEM-Bank-26/resolve/_archive_inventory/metric_csvs/eels_dispersion_ev_per_channel.csv, https://arxiv.org/abs/2610.36086
- License: CC-BY-4.0
- License evidence: https://arxiv.org/html/2610.36086v1
- License quote: 5 Availability: The full dataset and codebase is available at https://huggingface.co/buckets/ghollyer/STEM-Bank-26 and at the Materials Data Facility (https://www.materialsdatafacility.org/) under a CC BY 4.0 license.
- Natural record: One 'EELS Spectrum Image (high-loss).dm4' file = one dual-EELS SI acquisition: a 3-D cube of 2048 energy channels × scan Y × scan X.
- Estimated samples: 48
- Estimated primary values: 125,000,000
- Estimated download bytes: 520,000,000
- Estimated primary bytes: 500,000,000
- Decode path: Pure-stdlib DM4 tag-tree parser (big-endian header, version 4, 8-byte tag lengths). Pick the ImageList entry whose Data array is 3-D and DataType 2 (float32 LE), skipping the thumbnail. A DM4 reader already exists in the accepted empiar_10994_sbfsem_bsed_slices_u16 recipe and can be reused. Select files from the bucket inventory CSV (eels_dispersion_ev_per_channel.csv lists path, data_shape and data_dtype), then fetch each file with curl -L from /resolve/data/<path> (302 to the HF xet CDN, byte ranges supported).
- Novelty kind: new_modality
- Measurement type: eels_spectrum_image
- Instrument line: Aberration-corrected STEM with Gatan dual-EELS spectrometer (DigitalMicrograph DM4 spectrum images)
- Archive collection: Hugging Face storage bucket ghollyer/STEM-Bank-26 (mirrored at Materials Data Facility)
- Novelty evidence: novelty.py --url on the bucket shows a same-host-only match (huggingface.co). --terms 'STEM-Bank' 'spectrum image' dm4 matches only the dm4 container of empiar_10994 (SBF-SEM BSE u16 images). EELS spectroscopy is absent from novelty.py --vocabulary; hyperspectral_cube is a single u16 NIR HSI. EELS cubes add an inelastic electron-scattering spectral axis (plasmon tail, element edges) with dark-offset count statistics, a physical regime that is not present.
- Homogeneity: Restrict to title 'EELS Spectrum Image (high-loss)', dispersion 0.25 eV/ch, 2048 channels, float32: 989 files in the inventory (all dual-EELS, 2019-2024). Exclude the paired low-loss SIs (zero-loss-peak dominated, a different regime) and the other dispersions. Prefer mid-size files (about 5-25 MB) spread over many sessions and samples.
- Risks: 1) A mid-file probe found counts of integer + constant fractional offset (e.g. 20.7645, 23.7645, -2.2355), i.e. dark-reference-subtracted integer counts. The data are native float32, but the mantissa structure is semi-quantized, so the zlsim byte gate is not certain to pass. 2) The license is stated in the arXiv paper's Availability section, not in a bucket-level LICENSE file. 3) HF 'buckets' is a new storage type: the download goes through the /resolve/ redirect to a signed CDN URL, and the builder should pin xetHash and size from the tree API. 4) Some SIs are tiny (shape 2048×6×...) and should be excluded with a size floor.
- Probe evidence: Bucket API: 93,536 files, 904 GB. The tree API is paginated (1,000 per page, cursor Link header). The inventory CSV (2.1 MB) was fetched: 7,698 EELS SIs, all float32, of which 1,086 are high-loss at 0.25 eV/ch. A range GET on 'data/B6-Mg(OH)2-03252023/SI data (28)/EELS Spectrum Image (high-loss).dm4' returned HTTP 206 with a DM4 v4 header (file size 0x012f058f = 19.8 MB, shape 2048×47×50). A 4 KB mid-file range decoded as LE float32 in the range -5.2..101.8.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_233229_067457.jsonl`).
