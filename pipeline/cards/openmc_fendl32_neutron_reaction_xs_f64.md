# FENDL-3.2 Pointwise Neutron Reaction Cross Sections at 294 K (OpenMC official HDF5 library): Elastic (MT2) and Radiative-Capture (MT102) sigma(E) per Nuclide, Native Float64

- Candidate id: `openmc_fendl32_neutron_reaction_xs_f64`
- Width: float64
- Quantity: Continuous-energy neutron reaction cross sections in barns versus incident neutron energy (eV), NJOY-processed (resonance-reconstructed, linearized, Doppler-broadened to 293.6 K) from the IAEA FENDL-3.2 evaluated nuclear data library, as written by openmc.data into per-nuclide HDF5 files: /<Nuc>/reactions/reaction_002/294K/xs (elastic) and reaction_102/294K/xs (n,gamma), each on the nuclide's /<Nuc>/energy/294K grid (from threshold_idx). Energy grid optional auxiliary series.
- Source: https://openmc.org/data/
- Resources: https://anl.box.com/shared/static/3cb7jetw7tmxaw6nvn77x6c578jnm2ey.xz, https://openmc.org/data/, https://github.com/openmc-dev/data
- License: CC-BY-4.0 (openmc.org data page content license); underlying FENDL-3.2 is an IAEA evaluated library distributed openly
- License evidence: https://openmc.org/data/
- License quote: Content License: Creative Commons Attribution 4.0 International (CC-BY-4.0) Credit must be given to the creator ... The data libraries listed here have been produced by the OpenMC development team
- Natural record: One HDF5 reaction dataset per nuclide: /<Nuc>/reactions/reaction_MT/294K/xs (float64 vector, length = NES - threshold_idx). Proposed series: (A) elastic MT2 per nuclide, (B) radiative capture MT102 per nuclide; 192 neutron nuclides -> ~192 samples per series (drop the few with <1000 points). Cr50 energy grid is 50,320 points; typical grids 1e4-2e5 points.
- Estimated samples: 380
- Estimated primary values: 15,000,000
- Estimated download bytes: 335,955,104
- Estimated primary bytes: 120,000,000
- Decode path: curl the single tar.xz (resumable); Python stdlib tarfile.open(mode='r:xz') streams members fendl-3.2-hdf5/neutron/*.h5 (lzma is stdlib). HDF5 files are superblock v0 with old-style groups (symbol-table B-tree type 0 + SNOD + local HEAP) and CONTIGUOUS uncompressed little-endian float64 datasets (verified on photon Nb.h5: ~80% of bytes are plausible doubles, energies readable in place; neutron Cr50.h5 energy/294K parsed as shape (50320,), dtype float64 class 1 size 8). A ~150-line pure-Python v0 group/object-header walker (dataspace 0x1, datatype 0x3, layout 0x8, attribute threshold_idx) suffices; precedent pure-stdlib HDF5 readers exist in datasets/apple_hypersim_normal_cam_f16/scripts/hypersim_h5.py. Write xs arrays unchanged as <f8.
- Novelty kind: new_modality
- Measurement type: nuclear_cross_section
- Instrument line: njoy2016_openmc_hdf5_fendl32
- Archive collection: openmc.org/official-data-libraries (anl.box.com)
- Novelty evidence: novelty.py --url https://openmc.org/data/ and --url https://nucleardata.lanl.gov/lib/Lib80x.zip: no URL matches; terms ENDF/FENDL/openmc/'cross section' match nothing relevant in datasets/, staging/, registry, ledger or downstream (only unrelated 'neutron' imaging/merger families at 32-bit). --type nuclear_cross_section --archive openmc.org: 0 same type, 0 same archive. Evaluated nuclear reaction data are absent from the vocabulary (closest: molecular_levels, spectrum_1d).
- Homogeneity: One generation process (FENDL-3.2 evaluation -> NJOY 2016 -> openmc.data HDF5), one temperature (294 K only; verified kTs/294K single entry for Cr50), one unit (barns), one axis type (eV grid). Keep elastic and capture as separate series; do not mix other MTs or photon data. Values span ~1e-6..1e5 b with resonance structure; NJOY rounds to ~7 significant digits but the container dtype is native float64.
- Risks: Rights: the CC-BY-4.0 notice is the openmc.org site content license on the page listing the libraries, not a per-file license; IAEA FENDL terms page was behind a JS challenge and could not be read (judge may want stronger per-object evidence). Decimal-limited mantissas (~7 sig digits, like ExoMol/WIOD which passed OK). Download is a non-seekable 336 MB tar.xz (must stream whole file, includes photon dir). anl.box.com redirects to public.boxcloud.com signed URLs (curl -L works; 206 on range). Some light nuclides have short grids; filter <1000 points.
- Probe evidence: Range GET bytes=0-0 on the box URL -> HTTP 206, content-range bytes 0-0/335955104, filename fendl32.tar.xz. Partial 14 MB range lzma-decompressed (24 MB) -> tar listing: fendl-3.2-hdf5/cross_sections.xml (192 neutron + 61 photon libraries), photon/*.h5, then neutron/Cr50.h5 (15,115,296 bytes). HDF5 signature + superblock v0 confirmed; Cr50 tree: energy/294K float64[50320], kTs/294K, reactions/. Other OpenMC libraries are 0.8-11 GB (endfb80 3.38 GB), so FENDL-3.2 is the bounded choice.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_64bit/scout.20261129_233610_137882.jsonl`).
