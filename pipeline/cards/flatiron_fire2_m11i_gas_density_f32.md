# FIRE-2 Public Release (Gizmo MFM Cosmological Zoom-in m11i_res7100): Per-Particle Gas Mass Density (PartType0/Density) per Snapshot, Native Float32 HDF5

- Candidate id: `flatiron_fire2_m11i_gas_density_f32`
- Width: float32
- Quantity: Gas-element mass density in Gizmo code units (1e10 Msun h^-1 / (kpc h^-1)^3) for every gas resolution element of one snapshot. Particles are in the code's domain-decomposition order. Probe: 6e-13 to 1.3 (more than 12 decades), essentially all distinct values with local correlation.
- Source: https://flathub.flatironinstitute.org/fire
- Resources: https://users.flatironinstitute.org/~mgrudic/fire2_public_release/core/m11i_res7100/output/, https://users.flatironinstitute.org/~mgrudic/fire2_public_release/core/m11i_res7100/output/snapshot_600.hdf5, https://users.flatironinstitute.org/~mgrudic/fire2_public_release/README.txt
- License: CC-BY-4.0
- License evidence: https://flathub.flatironinstitute.org/fire
- License quote: FlatHUB FIRE page and the release README: 'We release FIRE-2 data under the Creative Commons BY 4.0 license. If you use these data, we request that you cite as follows: "We use the publicly-available FIRE-2 cosmological zoom-in simulations (Wetzel et al. 2023, 2025)..."'
- Natural record: One snapshot's complete PartType0/Density dataset (about 4.4M float32 = 17.6 MB at z=0 for m11i). Snapshots are single HDF5 files (about 912 MB). Only the Density byte range is fetched (HTTP range, accept-ranges: bytes), giving an exact projection.
- Estimated samples: 26
- Estimated primary values: 115,000,000
- Estimated download bytes: 470,000,000
- Estimated primary bytes: 460,000,000
- Decode path: Pure stdlib HDF5 superblock v0 with old-style symbol-table groups and v1 object headers. Density has contiguous layout (class 1) with no filters, little-endian float32. The accepted datasets/noaa20_cris_fsr_sdr_radiance_spectra_f32/scripts/h5v1.py parsed it unchanged over a lazy range-fetching buffer (needs only a find() and a struct.unpack_from shim). That located data_addr and data_size, so download.sh can curl -r exactly [data_addr, data_addr+data_size) after fetching the first few 64 KB metadata blocks. Probe fetched 196 KB of metadata in total.
- Novelty kind: new_source
- Measurement type: hydro_sim_particle_density
- Instrument line: Gizmo meshless-finite-mass hydrodynamics (FIRE-2 physics) cosmological zoom-in
- Archive collection: Flatiron Institute FlatHUB FIRE-2 public data release
- Novelty evidence: There is no Lagrangian/meshless hydro particle-field family. sim_fluid_field holds grid/mesh solvers (AhmedML CFD, PDEBench, The Well post-NS-merger GRMHD density on a grid). nbody_particle_positions is MDPL2 DM xyz f64, positions only. novelty.py --url on the release host and the terms 'gizmo fire2' return no matches in recipes, registry or ledger. A per-particle density with 12 decades of range in pseudo-random domain order should have byte statistics unlike smooth grid fields (the WMAP attractor).
- Homogeneity: One simulation (m11i, res 7100 Msun), one code (Gizmo MFM, FIRE-2 physics), one field, one unit. Restrict to late snapshots, e.g. indices 200-600 every 16 (z<~3), to avoid the near-uniform high-z initial-condition regime. Do not mix m12 (10x more particles, MW halos) or the physics variants.
- Risks: (1) Range-fetch HDF5 metadata needs a small sparse-buffer adaptation of h5v1. (2) Snapshot-to-snapshot similarity: if the bytes come out compression-equivalent to the grid density from The Well, the gate rejects. The particle ordering and 12-decade spread argue against that, but it is not measured. (3) Code units; document the conversion only, no rescaling. (4) The host is a personal Flatiron users' directory linked from FlatHUB; pin it with sizes.
- Probe evidence: FlatHUB page and README.txt fetched with the CC BY 4.0 statement. Directory listing: core/m11i_res7100/output has 601 snapshot_NNN.hdf5 files of about 911-914 MB. HEAD of snapshot_600.hdf5: 954,890,320 B, accept-ranges bytes. h5v1 parse: PartType0 has Coordinates, Density, ElectronAbundance, InternalEnergy, Masses, Metallicity, ...; Density shape (4397417,), float 4 little, no filters, contiguous at 664108944 (+17589668). A 256 KB slice decoded: q01 9.0e-12, median 1.9e-9, q99 8.3e-3, max 1.32; 65,510 of 65,536 values distinct.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_094845_706307.jsonl`).
