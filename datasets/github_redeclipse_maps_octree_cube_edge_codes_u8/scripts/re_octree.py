#!/usr/bin/env python3
"""Pure-stdlib reader for Red Eclipse 2 MAPZ world files (map format v50-61).

A port of the byte-consuming logic of redeclipse/base src/engine/worldio.cpp
load_world() at commit c5042ab407cc277dc47cda05658cb17733065272 (MAPVERSION 61):

  header (binary + mapz, headersize 44)
  map variables            (int / float / string, by the stored type id)
  texmru                   (ushort count + ushorts)
  entities                 (entbase 16 B, numattr ints, links when
                            game::entities::maylink(type, gamever); readent()
                            is empty in Red Eclipse, so no extras)
  vslots                   (loadvslots/loadvslot, version-dependent changed bits)
  octree                   (loadchildren/loadc, every OCTSAV flag)
  PVS                      (loadpvs, when numpvs > 0)
  blendmap                 (loadblendmap, legacy 1 or sliced 2)

and the file must end exactly after the last section.  Nothing is computed
from geometry: surface vertex payloads are skipped using only the stored
vertmask/numverts flags, exactly as loadc() reads them for version > 43 (the
LAYER_DUP and uv payloads only exist for version <= 43, which is rejected).

Collected: the 12 uchar edges of every OCTSAV_NORMAL cube, in stored
depth-first order.  Each edge byte packs two corner offsets along the edge,
low nibble = start, high nibble = end, 0..8 in 1/8-cube steps.  edges[0..3]
run along x, edges[4..7] along y, edges[8..11] along z (z is up).
"""
import gzip
import struct
import sys

sys.setrecursionlimit(10000)

MAPVERSION_MIN = 50
MAPVERSION_MAX = 61
HEADERSIZE = 44
MAXENTS = 30000
MAXSTRLEN = 512
MAPSTRING_MAXLEN = 1 << 20
MAXWATERPVS = 32
BLENDSLICE_SIZE = 4
VERSION_GAME = 299
ID_VAR, ID_FVAR, ID_SVAR = 0, 1, 2

# texture.cpp grassmapvars[]: map variables that maps before v60 had and that
# load_world imports by reading a type and a 4-byte value (v<58 adds three more)
GRASS_MAP_VARS = frozenset((
    "grassheight", "grassdensity", "grasswidth", "grassblend", "grassspec", "grassnormalblend",
    "grassstiffness", "grassvariation", "grassmottle", "grassmottlesize", "grasstramplerecover",
    "grasstramplehold", "grasscastshadow"))
OLD_GRASS_VARS = frozenset(("grasstest", "grasscolour", "grassscale"))

# game.h enttype[].links: the game version from which a type stores links (0 = never)
# NOTUSED LIGHT MAPMODEL PLAYERSTART ENVMAP PARTICLES MAPSOUND LIGHTFX DECAL WIND MAPUI
# SOUNDENV PHYSICS WORLDCOL WEAPON TELEPORT ACTOR TRIGGER PUSHER AFFINITY CHECKPOINT ROUTE RAIL CAMERA
ENT_LINKS = (0, 59, 58, 59, 260, 59, 58, 1, 0, 239, 241,
             0, 0, 282, 59, 50, 59, 58, 58, 48, 48, 224, 228, 252)

# texture.h VSLOT_* (VSLOT_NUM = 78): number of 4-byte words each changed bit stores.
# Bit 0 (VSLOT_SHPARAM) is variable-length and handled separately.  Bit 14
# (VSLOT_GRASSBLADESHAPE) is one int both before v59 (read early, as a tint) and from v59.
VSLOT_NUM = 78
VSLOT_WORDS = [0] * VSLOT_NUM
for _b, _w in {1: 1, 2: 1, 3: 2, 4: 2, 5: 1, 6: 2, 7: 3, 8: 2, 9: 1, 10: 4,
               11: 1, 12: 3, 13: 1}.items():
    VSLOT_WORDS[_b] = _w
for _b in range(14, VSLOT_NUM):
    VSLOT_WORDS[_b] = 1

OCT_CHILDREN, OCT_EMPTY, OCT_SOLID, OCT_NORMAL = 0, 1, 2, 3


class MapError(Exception):
    pass


def maylink(etype, gamever):
    if not (0 <= etype < len(ENT_LINKS)):
        return False
    lv = ENT_LINKS[etype]
    return bool(lv) and lv <= (gamever if gamever else VERSION_GAME)


class Reader:
    __slots__ = ("d", "n", "pos")

    def __init__(self, data):
        self.d = data
        self.n = len(data)
        self.pos = 0

    def need(self, k):
        if self.pos + k > self.n:
            raise MapError(f"truncated: need {k} bytes at {self.pos} of {self.n}")

    def i32(self):
        self.need(4)
        v = struct.unpack_from("<i", self.d, self.pos)[0]
        self.pos += 4
        return v

    def u32(self):
        self.need(4)
        v = struct.unpack_from("<I", self.d, self.pos)[0]
        self.pos += 4
        return v

    def u16(self):
        self.need(2)
        v = struct.unpack_from("<H", self.d, self.pos)[0]
        self.pos += 2
        return v

    def u64(self):
        self.need(8)
        v = struct.unpack_from("<Q", self.d, self.pos)[0]
        self.pos += 8
        return v

    def u8(self):
        self.need(1)
        v = self.d[self.pos]
        self.pos += 1
        return v

    def take(self, k):
        if k < 0:
            raise MapError("negative length")
        self.need(k)
        b = self.d[self.pos:self.pos + k]
        self.pos += k
        return b

    def skip(self, k):
        if k < 0:
            raise MapError("negative skip")
        self.need(k)
        self.pos += k


def decompress(raw):
    if raw[:2] != b"\x1f\x8b":
        raise MapError("not a gzip stream")
    return gzip.decompress(raw)


def parse_header(data):
    if len(data) < HEADERSIZE or data[:4] != b"MAPZ":
        raise MapError("missing MAPZ magic")
    version, headersize = struct.unpack_from("<ii", data, 4)
    if not (MAPVERSION_MIN <= version <= MAPVERSION_MAX):
        raise MapError(f"map version {version} outside {MAPVERSION_MIN}-{MAPVERSION_MAX}")
    if headersize != HEADERSIZE:
        raise MapError(f"headersize {headersize} != {HEADERSIZE}")
    worldsize, numents, numpvs, blendmap, numvslots, gamever, revision = struct.unpack_from("<7i", data, 12)
    gameid = data[40:43].split(b"\0")[0].decode("latin-1")
    if worldsize < 1 << 10 or worldsize > 1 << 16 or worldsize & (worldsize - 1):
        raise MapError(f"bad worldsize {worldsize}")
    if not (0 <= numents <= MAXENTS) or not (0 <= numvslots <= 0x10000) or numpvs < 0:
        raise MapError("header counts out of range")
    if blendmap not in (0, 1, 2):
        raise MapError(f"unknown blendmap kind {blendmap}")
    return dict(version=version, headersize=headersize, worldsize=worldsize, numents=numents,
                numpvs=numpvs, blendmap=blendmap, numvslots=numvslots, gamever=gamever,
                revision=revision, gameid=gameid)


def read_vars(r, h):
    numvars = r.i32()
    if numvars < 0:
        raise MapError("negative numvars")
    svars = {}
    counts = {"var": 0, "fvar": 0, "svar": 0, "other": 0, "empty_name": 0}
    for _ in range(numvars):
        if r.pos >= r.n:
            raise MapError("file ends inside variables")
        ln = r.i32()
        if not ln:
            counts["empty_name"] += 1
            continue
        if ln < 0 or ln >= MAXSTRLEN:
            raise MapError(f"bad variable name length {ln}")
        name = r.take(ln + 1)
        if name[-1] != 0:
            raise MapError("variable name not NUL-terminated")
        name = name[:-1].decode("latin-1")
        vtype = r.i32()
        if (h["version"] < 60 and name in GRASS_MAP_VARS) or (h["version"] < 58 and name in OLD_GRASS_VARS):
            # load_world imports these (when the current engine has no such ident) by
            # reading 4 bytes whatever the type; the generic path agrees for int/float
            if vtype not in (ID_VAR, ID_FVAR):
                raise MapError(f"imported grass variable {name} has type {vtype}")
        if vtype == ID_VAR:
            r.skip(4)
            counts["var"] += 1
        elif vtype == ID_FVAR:
            r.skip(4)
            counts["fvar"] += 1
        elif vtype == ID_SVAR:
            sl = r.i32()
            if sl < 0 or sl > MAPSTRING_MAXLEN:
                raise MapError("bad string variable length")
            s = r.take(sl + 1)
            if s[-1] != 0:
                raise MapError("string variable not NUL-terminated")
            svars[name] = s[:-1].decode("utf-8", "replace")
            counts["svar"] += 1
        else:
            # load_world: unknown type -> nothing more is read
            counts["other"] += 1
    return svars, counts


def read_texmru(r):
    n = r.u16()
    r.skip(2 * n)
    return n


def read_ents(r, h):
    links_total = 0
    types = {}
    for _ in range(h["numents"]):
        r.need(16)
        etype = r.d[r.pos + 12]
        r.pos += 16
        # load_world "version increments": entity types inserted since
        v = h["version"]
        if v < 47 and etype >= 9:   # ET_WIND
            etype += 1
        if v < 48 and etype >= 10:  # ET_MAPUI
            etype += 1
        if v < 52 and etype >= 11:  # ET_SOUNDENV
            etype += 1
        if v < 55 and etype >= 12:  # ET_PHYSICS
            etype += 1
        if v < 56 and etype >= 13:  # ET_WORLDCOL
            etype += 1
        numattr = r.i32()
        if numattr < 0:
            raise MapError("negative numattr")
        r.skip(4 * numattr)
        types[etype] = types.get(etype, 0) + 1
        if maylink(etype, h["gamever"]):
            links = min(r.i32(), MAXENTS)
            if links > 0:
                r.skip(4 * links)
                links_total += links
        # entities::readent() is empty in Red Eclipse: no game-specific extras
    return types, links_total


def read_vslots(r, h):
    numvslots = h["numvslots"]
    changed_slots = 0
    version = h["version"]
    while numvslots > 0 and r.pos < r.n:
        changed = r.i32()
        if changed < 0:
            numvslots -= numvslots if changed < -numvslots else -changed
            continue
        bits0, bits1 = changed, 0
        if version >= 58:
            bits0 = r.u64()
        if version >= 59:
            bits1 = r.u64()
        r.skip(4)  # prev
        if bits0 & 1:
            flags = r.u16()
            for _ in range(flags & 0x7FFF):
                nlen = r.u16()
                r.skip(nlen)
                r.skip(16)
                if flags & 0x8000:
                    r.skip(8)
        words = 0
        for b in range(1, VSLOT_NUM):
            if (bits0 >> b if b < 64 else bits1 >> (b - 64)) & 1:
                words += VSLOT_WORDS[b]
        r.skip(4 * words)
        changed_slots += 1
        numvslots -= 1
    if numvslots > 0:
        raise MapError("file ends inside vslots")
    return changed_slots


def read_octree(r, worldsize, edges, stats):
    d = r.d
    n = r.n
    ext = edges.extend
    cnt = stats  # list: [children, empty, solid, normal, material, merged, surfaces, faces]

    def loadchildren(pos, size):
        for _ in range(8):
            o = d[pos]
            pos += 1
            t = o & 7
            if o & 0x18:
                raise MapError(f"unused octsav bits set: 0x{o:02x} at {pos - 1}")
            if t == OCT_CHILDREN:
                if o:
                    raise MapError(f"flags on a children octsav: 0x{o:02x}")
                if size <= 1:
                    raise MapError("children below the smallest cube size")
                cnt[0] += 1
                pos = loadchildren(pos, size >> 1)
                continue
            if t == OCT_NORMAL:
                ext(d[pos:pos + 12])
                pos += 12
                cnt[3] += 1
            elif t == OCT_EMPTY:
                cnt[1] += 1
            elif t == OCT_SOLID:
                cnt[2] += 1
            else:
                raise MapError(f"bad octsav type {t} at {pos - 1}")
            pos += 12  # 6 x ushort texture
            if o & 0x40:
                pos += 2
                cnt[4] += 1
            if o & 0x80:
                pos += 1
                cnt[5] += 1
            if o & 0x20:
                cnt[6] += 1
                surfmask = d[pos]
                totalverts = d[pos + 1]
                pos += 2
                offset = 0
                for j in range(6):
                    if not (surfmask >> j) & 1:
                        continue
                    vm = d[pos]
                    nv = d[pos + 1]
                    pos += 2
                    cnt[7] += 1
                    numverts = nv & 15
                    if not numverts:
                        continue
                    if offset + numverts > totalverts or (not (vm & 0x04) and numverts < 3):
                        raise MapError("surface vertex count exceeds the cube's total")
                    offset += numverts
                    layerverts = numverts
                    hasxyz = vm & 0x04
                    hasnorm = vm & 0x80
                    if layerverts == 4 and hasxyz and vm & 0x01:
                        pos += 8
                        hasxyz = 0
                    if hasnorm and vm & 0x08:
                        pos += 2
                        hasnorm = 0
                    if hasxyz or hasnorm:
                        pos += layerverts * ((4 if hasxyz else 0) + (2 if hasnorm else 0))
            if pos > n:
                raise MapError("octree runs past the end of the file")
        return pos

    try:
        r.pos = loadchildren(r.pos, worldsize >> 1)
    except IndexError:
        raise MapError("octree runs past the end of the file")
    if r.pos > n:
        raise MapError("octree runs past the end of the file")


def read_pvs(r, h):
    numpvs = h["numpvs"]
    totallen = r.u32()
    waterplanes = 0
    if totallen & 0x80000000:
        totallen &= 0x7FFFFFFF
        waterplanes = r.u32()
        if waterplanes > MAXWATERPVS:
            raise MapError("too many water planes")
        r.skip(4 * waterplanes)
    offset = 0
    for _ in range(numpvs):
        if offset > totallen or r.pos >= r.n:
            raise MapError("bad pvs lengths")
        offset += r.u16()
    if offset != totallen:
        raise MapError("pvs lengths do not sum to the total")
    r.skip(totallen)
    worldscale = h["worldsize"].bit_length() - 1

    def viewcells(depth):
        leafmask = r.u8()
        for i in range(8):
            if not (leafmask >> i) & 1:
                if depth > 0:
                    viewcells(depth - 1)
                    continue
                raise MapError("pvs view cell tree too deep")
            v = r.i32()
            if v < -1 or v >= numpvs:
                raise MapError("pvs view cell index out of range")

    viewcells(worldscale - 1)
    return waterplanes


def read_blendtree(r, legacy):
    t = r.u8()
    if t == 1:  # BM_SOLID
        r.skip(1)
        return 1
    if t == 2:  # BM_IMAGE
        r.skip(64 * 64 if legacy else 16 * 16)
        return 1
    if t == 0:  # BM_BRANCH
        return 1 + sum(read_blendtree(r, legacy) for _ in range(4))
    raise MapError(f"bad blendmap node type {t}")


def read_blendmap(r, h):
    if h["blendmap"] == 1:
        return read_blendtree(r, True)
    nodes = 0
    maxslices = h["worldsize"] // BLENDSLICE_SIZE + 2
    for _ in range(3):
        numslices = r.i32()
        if numslices < 0 or numslices > maxslices:
            raise MapError("bad blendmap slice count")
        seen = set()
        for _ in range(numslices):
            s = r.i32()
            if s in seen:
                raise MapError("blendmap slice given twice")
            seen.add(s)
            nodes += read_blendtree(r, False)
    return nodes


def parse_map(raw):
    """Parse one compressed .mpz; return (info dict, edges bytearray)."""
    data = decompress(raw)
    h = parse_header(data)
    r = Reader(data)
    r.pos = HEADERSIZE
    svars, var_counts = read_vars(r, h)
    nummru = read_texmru(r)
    ent_types, links_total = read_ents(r, h)
    changed_vslots = read_vslots(r, h)
    octree_start = r.pos
    edges = bytearray()
    stats = [0] * 8
    read_octree(r, h["worldsize"], edges, stats)
    octree_end = r.pos
    waterplanes = None
    blend_nodes = None
    if h["numpvs"] > 0:
        waterplanes = read_pvs(r, h)
    if h["blendmap"]:
        blend_nodes = read_blendmap(r, h)
    if r.pos != r.n:
        raise MapError(f"{r.n - r.pos} trailing bytes after the last section")
    info = dict(h)
    info.update(
        uncompressed_bytes=len(data), num_vars=sum(var_counts.values()), var_counts=var_counts,
        maptitle=svars.get("maptitle", ""), mapauthor=svars.get("mapauthor", ""),
        mapdesc=svars.get("mapdesc", ""), nummru=nummru,
        ent_types={str(k): v for k, v in sorted(ent_types.items())}, links_total=links_total,
        changed_vslots=changed_vslots, octree_offset=octree_start, octree_bytes=octree_end - octree_start,
        cubes_children=stats[0], cubes_empty=stats[1], cubes_solid=stats[2], cubes_normal=stats[3],
        cubes_material=stats[4], cubes_merged=stats[5], cubes_with_surfaces=stats[6], surfaces=stats[7],
        pvs_waterplanes=waterplanes, blendmap_nodes=blend_nodes)
    if len(edges) != 12 * stats[3]:
        raise MapError("edge byte count mismatch")
    return info, edges


def invalid_edge_count(edges):
    """Count edge bytes breaking low nibble <= high nibble <= 8."""
    bad = 0
    hist = histogram(edges)
    for v, c in enumerate(hist):
        if c and not ((v & 15) <= (v >> 4) <= 8):
            bad += c
    return bad


def histogram(buf):
    h = [0] * 256
    b = bytes(buf)
    for v in set(b):
        h[v] = b.count(v)
    return h


def axis_group(edges, axis):
    """Edges along one axis (0=x, 1=y, 2=z): 4 bytes per cube, stored cube order."""
    m = len(edges) // 12
    out = bytearray(4 * m)
    base = 4 * axis
    for k in range(4):
        out[k::4] = edges[base + k::12]
    return out
