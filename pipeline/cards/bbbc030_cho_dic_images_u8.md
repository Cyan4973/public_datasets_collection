# BBBC030 (Broad Bioimage Benchmark Collection): Differential Interference Contrast (DIC) Microscopy Images of Chinese Hamster Ovary Cells, Olympus Cell-R 20x, Native 8-bit Grayscale (1376x1032), UInt8

- Candidate id: `bbbc030_cho_dic_images_u8`
- Width: uint8
- Quantity: Transmitted-light DIC image intensity (8-bit grayscale DN), which encodes the optical-path-length gradient along the shear axis (relief-like phase-gradient contrast) of unstained, freshly attaching CHO cells
- Source: https://bbbc.broadinstitute.org/BBBC030
- Resources: https://data.broadinstitute.org/bbbc/BBBC030/images.zip
- License: CC BY 3.0 Unported
- License evidence: https://bbbc.broadinstitute.org/BBBC030
- License quote: The BBBC030v1 image set are licensed under a Creative Commons Attribution 3.0 Unported License by Peter Horvath and Krisztián Koós.
- Natural record: One DIC field-of-view image (images/choNN.png): 1376x1032 = 1,419,912 uint8 values. The PNGs are stored as 8-bit RGB with R=G=B (gray triplicated), so one channel is emitted losslessly.
- Estimated samples: 60
- Estimated primary values: 85,194,720
- Estimated download bytes: 51,142,753
- Estimated primary bytes: 85,194,720
- Decode path: curl the single 51.1 MB images.zip. Python zipfile (stdlib) reads the 60 images/*.png entries; skip the 60 __MACOSX/._* resource forks. A pure-stdlib PNG decoder (zlib inflate plus scanline unfilter for filters 0-4; IHDR 1376x1032, bit depth 8, colour type 2) gives RGB. Assert R==G==B for every pixel, then write the G plane as a raw uint8 .bin per image. My probe decoder already does this and was verified on 4 images (cho08, cho17, cho07, cho02): all 1376x1032, colour type 2, R==G==B exactly.
- Novelty kind: new_modality
- Measurement type: dic_microscopy_image
- Instrument line: Olympus Cell-R widefield microscope, DIC, 20x
- Archive collection: Broad Bioimage Benchmark Collection (BBBC)
- Novelty evidence: DIC (Nomarski) transmitted-light microscopy does not appear in novelty.py --vocabulary. The closest types are fluorescence_microscopy_image (BBBC007/021/039), sem_bse_image, tem_image, digital_hologram and histology_rgb_image; DIC is a different contrast mechanism. novelty.py --url on images.zip matched only the same host (the BBBC007/021/038/039 recipes and staging), so BBBC030 itself has never been used. --type dic_microscopy_image --archive bbbc returned 0/0. The id is absent from datasets/, staging/, attempts/dataset_status.tsv and pipeline/candidates.tsv. Byte-level evidence: I ran a read-only zlsim feature probe (family_features plus percentile_distance against all 352 width-8 library families) on the 4 decoded G planes. Nearest families: nyu_dublin2015 RIEGL FWF waveform 0.073, FAST ESA IES counts 0.092, ASTAR SPED patterns 0.092, IUE SWP raw 0.094, Voyager ISS raw 0.101. All are above the 0.05 redundancy distance, so WEAK is unlikely. With a single image the nearest was 0.088 (FAST IES). As a sanity check, the same probe returns 0.0 for an accepted family against itself (hc18, THEMIS).
- Homogeneity: One instrument (Olympus Cell-R, 20x lens), one cell line (CHO), one acquisition stage (cells starting to attach to the dish), one contrast mode (DIC) and identical geometry (1376x1032) for all 60 images. One material, one compression regime. Do not merge with other BBBC DIC sets (BBBC003 embryos, BBBC009 RBC, BBBC019 migration, BBBC028 polymer structures): they use different specimens and microscopes.
- Risks: (1) Probe was 4 of 60 images and ran features only, not the compression-loss leg; the median over 12 samples could shift, but the nearest distance of 0.073 leaves margin. (2) Population is small and fixed: 60 samples / 85 MB is the whole set; it clears the floors (median 1.42M values) and meets the 50+ sample guidance. (3) The RGB-to-single-channel step must be justified as lossless de-duplication, with R==G==B asserted for every image, not as colour conversion; if any image fails the assert, emit that image's three planes or drop it and record why. (4) The images may carry display scaling from acquisition software; they are still the published native 8-bit images. (5) The ground_truth.zip contours are not needed (do not emit them as primary).
- Probe evidence: HEAD https://data.broadinstitute.org/bbbc/BBBC030/images.zip returned HTTP/2 200 with content-length 51142753. A range GET of the first 8 MB parsed local headers (images/cho08.png, deflate with a data descriptor). A range GET of the last 64 KB parsed the central directory: 123 entries, 60 images/*.png, compressed sizes ~785-865 KB each, 51.12 MB in total. Four PNGs were fetched by byte range and decoded with stdlib zlib: 1376x1032, colour type 2, R==G==B. The landing page shows 'The image set consists of 60 Differential Interference Contrast (DIC) images of Chinese Hamster Ovary (CHO) cells. The images are taken on an Olympus Cell-R microscope with a 20x lens' and the CC BY 3.0 licence statement. Citation: Koos et al. 2016, Sci Rep 6.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_141226_418509.jsonl`).
