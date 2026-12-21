"""Empirical Geiger-mode intensity lattice check, shared by probe, build and verify.

The rule observed on 2026-12-21 (full decode of an I70E tile and 5-chunk
probes of all 68 pinned tiles):
  * every value is >= 47. The lowest level is 47, then 94, 140, 186, 233, ...
  * the distinct values form "sites". A site is one value or two consecutive
    integers: 325/326, 464/465, 974/975, ... The pairs recur at the same
    places in every tile;
  * the step between the lowest values of consecutive occupied sites is a
    whole number m >= 1 of levels: |gap - m * 46.37| <= 2.5. Neighbouring
    levels are 46 or 47 apart (pattern 47,46,46,...; mean step about 46.37).
    m > 1 only where a level is not occupied in that tile.
The closed form round(k * 65535 / 1412) does NOT hold (most levels fail it).
The rule is checked, not used to transform values: samples are the stored
uint16 values, unchanged.
"""

STEP = 46.37
TOL = 2.5
MIN_VALUE = 47


def check_lattice(distinct_values):
    """Return (ok, message, n_sites, n_pair_sites, max_level_index)."""
    ks = sorted(distinct_values)
    if not ks:
        return False, "empty", 0, 0, 0
    if ks[0] < MIN_VALUE:
        return False, f"value {ks[0]} below lattice minimum {MIN_VALUE}", 0, 0, 0
    sites = []
    for v in ks:
        if sites and v - sites[-1][-1] == 1 and len(sites[-1]) == 1:
            sites[-1].append(v)
        else:
            sites.append([v])
    level = round(sites[0][0] / STEP)
    if level < 1 or abs(sites[0][0] - level * STEP) > TOL:
        return False, f"first site {sites[0]} is off the lattice", len(sites), 0, 0
    for a, b in zip(sites, sites[1:]):
        gap = b[0] - a[0]
        m = round(gap / STEP)
        if m < 1 or abs(gap - m * STEP) > TOL:
            return False, f"gap {gap} between sites {a} and {b} is not a whole number of levels", \
                len(sites), 0, 0
        level += m
    pairs = sum(1 for s in sites if len(s) == 2)
    return True, "ok", len(sites), pairs, level
