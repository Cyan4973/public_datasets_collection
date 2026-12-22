"""Semantic validation of one downloaded Unvanquished map dpk (called by download.sh).

usage: python3 -I validate_dpk.py <files.tsv> <dpk_path>
Checks: pinned central-directory sha256, BSP member CRC/size, IBSP magic + version 46,
drawverts lump length % 44 == 0, about/map-<name>.txt and README.md present, README
licence phrase matching the pinned licence. Exit status 0 = valid.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unv_common as U  # noqa: E402


def main():
    tsv, path = sys.argv[1], sys.argv[2]
    name = os.path.basename(path)
    rows = {r["dpk_file"]: r for r in U.read_files_tsv(tsv)}
    r = rows[name]
    cd = U.central_directory_sha256(path)
    if cd != r["cd_sha256"]:
        raise SystemExit(f"FATAL {name}: central-directory sha256 {cd} != pinned {r['cd_sha256']}")
    with U.open_dpk(path) as zf:
        bsp = U.read_member(zf, r["bsp_member"], r["bsp_crc32"], r["bsp_size"])
        lumps = U.parse_ibsp_header(bsp)
        about = f"about/map-{r['map']}.txt"
        names = set(zf.namelist())
        for need in (about, "README.md"):
            if need not in names:
                raise SystemExit(f"FATAL {name}: missing {need}")
        readme = zf.read("README.md").decode("utf-8")
        phrase = U.LICENSE_PHRASE[r["license_spdx"]]
        if phrase not in readme:
            raise SystemExit(f"FATAL {name}: README.md lacks licence phrase {phrase!r}")
    nverts = lumps[U.LUMP_DRAWVERTS][1] // U.DRAWVERT_STRIDE
    print(f"valid {name} bsp={r['bsp_member']} bytes={len(bsp)} drawverts={nverts} license={r['license_spdx']}")


if __name__ == "__main__":
    main()
