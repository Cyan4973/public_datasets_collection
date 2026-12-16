# NFFA-EUROPE 100% SEM Dataset (Aversa et al. 2018, CNR-IOM Trieste; EUDAT B2SHARE, CC BY 4.0): Scanning-Electron-Microscope Secondary-Electron Images of Nanoscience Specimens (fibres, coated films, porous sponges), 1024x768 8-bit Grayscale (luma plane of the distributed baseline JPEG), One Sample per SEM Image, UInt8

- Candidate id: `nffa_europe_sem_secondary_electron_images_u8`
- Width: uint8
- Quantity: 8-bit SEM secondary-electron detector intensity (topographic surface contrast) per pixel, including the instrument's burned-in data bar
- Source: https://b2share.eudat.eu/records/zja8y-53j14
- Resources: https://b2share.eudat.eu/api/records/zja8y-53j14, https://b2share.eudat.eu/api/records/zja8y-53j14/files, https://b2share.eudat.eu/api/records/zja8y-53j14/files/Fibres.tar/content, https://b2share.eudat.eu/api/records/zja8y-53j14/files/Films_Coated_Surface.tar/content, https://b2share.eudat.eu/api/records/zja8y-53j14/files/Porous_Sponge.tar/content, https://doi.org/10.23728/b2share.80df8606fcdb4b2bae1656f0dc6db8ba
- License: CC-BY-4.0
- License evidence: https://b2share.eudat.eu/api/records/zja8y-53j14
- License quote: metadata.rights: [{'title': {'en': 'Creative Commons Attribution (CC-BY)'}, 'link': 'http://creativecommons.org/licenses/by/4.0/'}]; access: {'record': 'public', 'files': 'public', 'status': 'open'}
- Natural record: One SEM image (one .jpg member of a category tar), decoded to its 1024x768 luma plane as uint8 (786,432 values)
- Estimated samples: 880
- Estimated primary values: 692,000,000
- Estimated download bytes: 398,172,160
- Estimated primary bytes: 692,000,000
- Decode path: curl the complete small category tars (Fibres 80,977,920 B, Films_Coated_Surface 197,632,000 B, Porous_Sponge 119,562,240 B). Walk the members with stdlib tarfile. Each member is a baseline JFIF JPEG (SOF0, 1024x768, 3 components; the probe image is 99.5% achromatic). Decode the Y (luma) component with ffmpeg -pix_fmt gray -flags +bitexact -sws_flags bitexact+accurate_rnd -f rawvideo, the same accepted ffmpeg path as polyhaven_material_roughness_u8. Reject any image that is not SOF0 or not 1024x768.
- Novelty kind: new_modality
- Measurement type: sem_secondary_electron_image
- Instrument line: cnr_iom_tasc_sem_secondary_electron
- Archive collection: eudat_b2share
- Novelty evidence: novelty.py --url https://b2share.eudat.eu/records/zja8y-53j14 --terms nffa b2share 'secondary electron': no matches anywhere. --type sem_secondary_electron_image --archive eudat_b2share: 0 same-type, 0 same-archive. The nearest vocabulary entries are sem_bse_image (EMPIAR serial block-face backscatter slices: compositional contrast of stained resin blocks) and tem_image. Secondary-electron imaging of specimen surfaces (edge brightening, shadowing, charging, wide magnification range) is a different contrast mechanism and specimen regime. No B2SHARE recipe exists.
- Homogeneity: One facility and one modality: SE images acquired at the CNR-IOM TASC SEM laboratory and distributed as 1024x768 8-bit JPEGs. Proposed scope is three complete categories (Fibres, Films_Coated_Surface, Porous_Sponge, about 398 MB download, roughly 880 images at the observed ~450 KB per JPEG), all emitted with no cap and under the 1 GB primary limit. The larger categories (Biological, Tips, Powder, Nanowires, Particles, Patterned_surface, MEMS) are left out to keep within the 1 GB cap. Emit only the luma plane, never interleaved RGB. Probe image: 219 distinct values, H0 6.40, 7% saturated white (data-bar text), zlib 0.645, lzma 0.552.
- Risks: (1) Highest risk: the gate may rate it WEAK. Generic 8-bit grayscale images have collided before (NAIP vs ADCP, Juno ASC vs NICER, SfM RGB vs Parkes); possible near neighbours are empiar_13192 SBF-SEM u8, bbbc030 DIC u8 and NIH chest X-ray u8. (2) The pixels are JPEG-lossy as distributed; decoding the stored Y plane is the native object, but the DCT block structure is part of the statistics. (3) Every image has the burned-in SEM data bar (text, scale bar) along the bottom; it is part of the deposited image and should be documented, not cropped. (4) The image count is estimated from tar sizes; a few members may be other sizes, RGB-coloured or non-SOF0 and should be rejected individually. (5) The B2SHARE API moved from the legacy record id 80df86... to zja8y-53j14; pin the file sizes from /files.
- Probe evidence: The DOI 10.23728/b2share.80df8606fcdb4b2bae1656f0dc6db8ba resolves to /records/zja8y-53j14. The API returns rights CC-BY 4.0 with record and files public, plus 10 category tars with sizes (Fibres 80,977,920 B ... MEMS 3,305,451,520 B; 13.58 GB total). Range GET bytes 0-131071 of Fibres.tar returned 206: a ustar dir entry, then member Fibres/L9_ce66bc...jpg (451,513 B), JFIF, SOF0 768x1024, 3 components. Range-fetching that single member and decoding it with ffmpeg gave a 786,432-byte gray plane; only 0.5% of rgb24 pixels are non-achromatic.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_061000_154695.jsonl`).
