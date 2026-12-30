import argparse
import gzip
import io
from pathlib import Path

import nbtlib as nbt
import numpy as np


COLORS = 'white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red black'.split()
WOODS = 'oak spruce birch jungle acacia dark_oak'.split()
MAX_BYTES = 64_000_000
PRISM_BLOCKS = (1 << 23) // 6

HEAVY_SUITE = {
    'S1_HeteroCity': ('s1_city', 320, 256),
    'S2_ComplexModels': ('s2_complex', 192, 160),
    'S3_TranslucentDepth': ('s3_aquarium', 192, 128),
    'S4_EntityLayers': ('s4_entities', 128, 96),
    'S5_BlockEntityMix': ('s5_be_text', 128, 96),
}

OPAQUE_CITY_BLOCKS = (
    [f'{c}_concrete' for c in COLORS]
    + [f'{c}_terracotta' for c in COLORS[:8]]
    + ['stone', 'cobblestone', 'deepslate', 'deepslate_bricks', 'bricks', 'smooth_quartz', 'oak_planks', 'spruce_planks']
)


def block(name, **properties):
    state = nbt.Compound(Name=nbt.String('minecraft:' + name))
    if properties:
        state['Properties'] = nbt.Compound({k: nbt.String(str(v).lower()) for k, v in properties.items()})
    return state


def layers(side, height, pattern, palette):
    if pattern == 'solid':
        palette.append(block('stone'))
        plane = np.ones((side, side), dtype=np.uint8)
        for _ in range(height):
            yield plane
        return

    rng = np.random.default_rng(20241201)
    z, x = np.ogrid[:side, :side]
    if pattern == 'detail':
        for row in range(3):
            for col in range(3):
                for wood in WOODS:
                    palette.append(block(wood + '_fence', north=row != 1, south=row != 2,
                                         west=col != 1, east=col != 2, waterlogged=False))
        edge = np.zeros(side, dtype=np.uint8)
        edge[0], edge[-1] = 1, 2
        base = 1 + len(WOODS) * (3 * edge[:, None] + edge)
        for _ in range(height):
            yield base + rng.integers(len(WOODS), size=base.shape, dtype=np.uint8)
        return

    glass = pattern in ('glass', 'prism')
    suffix = '_stained_glass' if glass else '_concrete'
    palette.extend(block(color + suffix) for color in COLORS)
    # Adjacent glass cells draw from disjoint, visually mixed color sets.
    colors = rng.permutation(np.arange(1, 17, dtype=np.uint8)).reshape(2, 8)
    parity = ((z + x) & 1).astype(np.uint8)
    for y in range(height):
        if pattern == 'prism':
            indices = rng.integers(8, size=(side, side), dtype=np.uint8)
        else:
            tile = rng.integers(8 if glass else 16, size=(32, 32), dtype=np.uint8)
            indices = tile[z % 32, x % 32]
        odd = parity ^ (y & 1)
        plane = colors[odd, indices] if glass else odd * (indices + 1)
        if pattern == 'prism':
            # Six differently colored exposed sides per glass block. Preserve
            # the almost-cubic shape, trimming only the final partial layer.
            remaining = PRISM_BLOCKS - y * side * side
            if remaining < plane.size:
                plane.flat[remaining:] = 0
        yield plane


def vector(value):
    return nbt.Compound({axis: nbt.Int(value) for axis in 'xyz'})


def filled_region(side, height, pattern):
    palette = nbt.List[nbt.Compound]([block('air')])
    planes = layers(side, height, pattern, palette)
    first = next(planes)  # Populates the palette before choosing the bit width.
    width = max(2, (len(palette) - 1).bit_length())
    shifts = np.arange(width, dtype=np.uint8)
    # Each X-fastest plane ends on a word boundary for multiples of 16.
    words = nbt.LongArray(length=side * side * height * width // 64)
    rows = np.asarray(words).reshape(height, -1)
    count = 0
    for y in range(height):
        plane = first if y == 0 else next(planes)
        count += np.count_nonzero(plane)
        bits = (plane[..., None] >> shifts) & 1
        rows[y] = np.packbits(bits, bitorder='little').view('<i8')

    size = vector(side)
    size['y'] = nbt.Int(height)
    return region(vector(0), size, palette, words), count


def region(position, size, palette, words):
    return nbt.Compound(Position=position, Size=size, BlockStatePalette=palette,
                        BlockStates=words, Entities=nbt.List[nbt.Compound](),
                        TileEntities=nbt.List[nbt.Compound](), PendingBlockTicks=nbt.List[nbt.Compound](),
                        PendingFluidTicks=nbt.List[nbt.Compound]())


def cloud(side, sparse):
    # Adjacent 256 x 64 x 256 regions reach 256 regions at side 1024.
    # Dense: one isolated post per 8^3 cell. Sparse: a 3x3 fence panel
    # in one of each group of eight bricks, leaving the others empty.
    rng = np.random.default_rng(20241201)
    region_shape = (64, 256, 256)
    size = nbt.Compound({axis: nbt.Int(n) for axis, n in zip('yzx', region_shape)})
    palette = nbt.List[nbt.Compound]([block('air')])
    if sparse:
        for z in range(3):
            for x in range(3):
                palette.append(block('oak_fence', north=z > 0, south=z < 2,
                                     east=x < 2, west=x > 0, waterlogged=False))
        stride, width, edge = 32, 4, 3
    else:
        for wood in WOODS[:3]:
            palette.append(block(wood + '_fence', north=False, south=False,
                                 east=False, west=False, waterlogged=False))
        stride, width, edge = 8, 2, 1
    grid = np.indices(tuple(d // stride for d in region_shape)).reshape(3, -1) * stride
    regions = nbt.Compound()
    for y in range(0, side, region_shape[0]):
        for z in range(0, side, region_shape[1]):
            for x in range(0, side, region_shape[2]):
                offsets = rng.integers(1, min(16, stride) - edge, grid.shape)
                if sparse:
                    offsets += 16 * rng.integers(2, size=grid.shape)
                iy, iz, ix = grid + offsets
                cells = np.zeros(region_shape, dtype=np.uint8)
                if sparse:
                    for dz in range(3):
                        for dx in range(3):
                            cells[iy, iz+dz, ix+dx] = 1 + 3*dz + dx
                else:
                    cells[iy, iz, ix] = rng.integers(1, 4, size=ix.size, dtype=np.uint8)
                # Litematica indexes occupy low bits first within big-endian longs.
                packed = cells.reshape(-1, 8 // width)
                octets = packed[:, 0].copy()
                for j in range(1, packed.shape[1]):
                    octets |= packed[:, j] << (j * width)
                words = nbt.LongArray(octets.view('<i8'))
                pos = nbt.Compound(x=nbt.Int(x), y=nbt.Int(y), z=nbt.Int(z))
                regions[f'R{x}_{y}_{z}'] = region(pos, size, palette, words)
    return regions, len(regions) * grid.shape[1] * edge**2


def decode_bomb_regions(side=512):
    # 64 regions of 128^3 = 134,217,728 total volume; sparse isolated blocks
    # across every 8^3 cell defeat empty-region skipping while staying compact.
    rng = np.random.default_rng(20241203)
    rsize = 128
    shape = (rsize, rsize, rsize)
    size = vector(rsize)
    palette = nbt.List[nbt.Compound]([block('air')])
    for wood in WOODS[:3]:
        palette.append(block(wood + '_fence', north=False, south=False,
                             east=False, west=False, waterlogged=False))
    stride, width = 8, 2
    grid = np.indices((rsize // stride, rsize // stride, rsize // stride)).reshape(3, -1) * stride
    regions = nbt.Compound()
    for y in range(0, side, rsize):
        for z in range(0, side, rsize):
            for x in range(0, side, rsize):
                offsets = rng.integers(1, stride - 1, grid.shape)
                iy, iz, ix = grid + offsets
                cells = np.zeros(shape, dtype=np.uint8)
                cells[iy, iz, ix] = rng.integers(1, 4, size=ix.size, dtype=np.uint8)
                packed = cells.reshape(-1, 8 // width)
                octets = packed[:, 0].copy()
                for j in range(1, packed.shape[1]):
                    octets |= packed[:, j] << (j * width)
                words = nbt.LongArray(octets.view('<i8'))
                pos = nbt.Compound(x=nbt.Int(x), y=nbt.Int(y), z=nbt.Int(z))
                regions[f'R{x}_{y}_{z}'] = region(pos, size, palette, words)
    return regions, len(regions) * grid.shape[1]


def signs_region(side=32):
    # Dense oak_sign grid with front & back JSON text + glowing text.
    palette = nbt.List[nbt.Compound]([block('air')])
    for rot in range(16):
        palette.append(block('oak_sign', rotation=rot, waterlogged=False))
    rng = np.random.default_rng(20241204)
    width = 5
    shifts = np.arange(width, dtype=np.uint8)
    words = nbt.LongArray(length=side * side * side * width // 64)
    rows = np.asarray(words).reshape(side, -1)
    tiles = nbt.List[nbt.Compound]()
    count = 0
    for y in range(side):
        plane = rng.integers(1, 17, size=(side, side), dtype=np.uint8)
        # Checkerboard signs (50% density = 16,384 signs at 32^3) for visibility & text load
        z_idx, x_idx = np.ogrid[:side, :side]
        mask = ((x_idx + z_idx + y) & 1) == 1
        plane = np.where(mask, plane, 0).astype(np.uint8)
        count += int(np.count_nonzero(plane))
        bits = (plane[..., None] >> shifts) & 1
        rows[y] = np.packbits(bits, bitorder='little').view('<i8')
        ys_pos, xs_pos = np.nonzero(plane)
        for zp, xp in zip(ys_pos.tolist(), xs_pos.tolist()):
            msg = nbt.List[nbt.String]([
                nbt.String(f'{{"text":"Sign {xp},{y},{zp}"}}'),
                nbt.String('{"text":"Bench S5 Text"}'),
                nbt.String('{"text":"RaXhine/Tuff/BS"}'),
                nbt.String('{"text":"0123456789ABCDEF"}'),
            ])
            side_nbt = nbt.Compound(
                has_glowing_text=nbt.Byte(1),
                color=nbt.String('white'),
                messages=msg,
            )
            tiles.append(nbt.Compound(
                id=nbt.String('minecraft:sign'),
                x=nbt.Int(xp), y=nbt.Int(y), z=nbt.Int(zp),
                is_waxed=nbt.Byte(1),
                front_text=side_nbt,
                back_text=side_nbt,
            ))
    size = vector(side)
    reg = region(vector(0), size, palette, words)
    reg['TileEntities'] = tiles
    return reg, count


def _pack_palette_array(cells, width):
    # cells: 3D uint16/uint8 array in (y, z, x) order, X-fastest
    flat = cells.reshape(-1).astype(np.uint64)
    n_bits = flat.size * width
    n_words = (n_bits + 63) // 64
    words = np.zeros(n_words, dtype=np.uint64)
    bit_pos = np.arange(flat.size, dtype=np.uint64) * width
    word_idx = bit_pos >> 6
    bit_off = bit_pos & 63
    # Vectorized scatter for values that may cross 64-bit word boundaries
    # Since widths are small (2..9), loop over bit positions within width
    for b in range(width):
        bit_vals = (flat >> b) & 1
        pos = bit_pos + b
        w = pos >> 6
        o = pos & 63
        nz = np.nonzero(bit_vals)[0]
        if nz.size:
            np.bitwise_or.at(words, w[nz], np.uint64(1) << o[nz])
    return nbt.LongArray(words.view('<i8'))


def _pack_fast(cells, width):
    # Fast path when width divides 64 (2, 4, 8) or general bit-packing
    if width in (2, 4, 8):
        flat = cells.reshape(-1).astype(np.uint8)
        per_byte = 8 // width
        pad = (-flat.size) % per_byte
        if pad:
            flat = np.concatenate([flat, np.zeros(pad, dtype=np.uint8)])
        packed = flat.reshape(-1, per_byte)
        octets = packed[:, 0].copy()
        for j in range(1, per_byte):
            octets |= packed[:, j] << (j * width)
        pad_bytes = (-octets.size) % 8
        if pad_bytes:
            octets = np.concatenate([octets, np.zeros(pad_bytes, dtype=np.uint8)])
        return nbt.LongArray(octets.view('<i8'))
    return _pack_palette_array(cells, width)


def s1_city_regions(side=256, height=192, *, heavy=False):
    # Narrower city blocks expose more faces instead of burying the extra volume.
    rng = np.random.default_rng(20261230)
    rsize = 64
    palette = nbt.List[nbt.Compound]([block('air')])
    for name in OPAQUE_CITY_BLOCKS[:31]:
        palette.append(block(name))
    width = max(2, (len(palette) - 1).bit_length())  # 5 bits -> 32 states
    # Use 31 blocks + air = 32 states; pack with width=5 or pad to 8? Litematica requires exact bit_length
    size = vector(rsize)
    regions = nbt.Compound()
    total_blocks = 0
    pitch = 4 if heavy else 8
    core = np.arange(rsize) % pitch != pitch - 1
    cell_mask = core[:, None, None] & core[None, :, None] & core[None, None, :]
    for ry in range(0, height, rsize):
        for rz in range(0, side, rsize):
            for rx in range(0, side, rsize):
                # Mix deterministic cell structure with pseudo-random high-frequency blocks
                noise = rng.integers(1, 32, size=(rsize, rsize, rsize), dtype=np.uint8)
                keep = cell_mask | (rng.random(cell_mask.shape) < 0.22)
                cells = np.where(keep, noise, 0)
                total_blocks += int(np.count_nonzero(cells))
                words = _pack_fast(cells, width)
                pos = nbt.Compound(x=nbt.Int(rx), y=nbt.Int(ry), z=nbt.Int(rz))
                regions[f'R{rx}_{ry}_{rz}'] = region(pos, size, palette, words)
    return regions, total_blocks


def _build_complex_palette(*, heavy=False):
    palette = nbt.List[nbt.Compound]([block('air')])
    facings = ('north', 'south', 'east', 'west')
    halves = ('top', 'bottom')
    # Stairs (4 materials x 4 facings x 2 halves = 32)
    for mat in ('oak_stairs', 'stone_brick_stairs', 'deepslate_brick_stairs', 'quartz_stairs'):
        for f in facings:
            for h in halves:
                palette.append(block(mat, facing=f, half=h, shape='straight', waterlogged=False))
    # Slabs (8 materials x 2 types = 16)
    for mat in ('oak_slab', 'spruce_slab', 'stone_slab', 'cobblestone_slab',
                'brick_slab', 'deepslate_tile_slab', 'quartz_slab', 'cut_copper_slab' if heavy else 'copper_slab'):
        for t in ('bottom', 'top'):
            palette.append(block(mat, type=t, waterlogged=False))
    # Fences & Walls (16 connection states x 2 = 32)
    for i in range(16):
        palette.append(block('oak_fence', north=bool(i & 1), south=bool(i & 2),
                             east=bool(i & 4), west=bool(i & 8), waterlogged=False))
        palette.append(block('cobblestone_wall', north='low' if (i & 1) else 'none',
                             south='low' if (i & 2) else 'none',
                             east='low' if (i & 4) else 'none',
                             west='low' if (i & 8) else 'none',
                             up=True, waterlogged=False))
    # Hoppers (5 facings x 2 enabled = 10)
    for f in ('down', 'north', 'south', 'east', 'west'):
        for en in (True, False):
            palette.append(block('hopper', facing=f, enabled=en))
    # Rails (10 shapes)
    for sh in ('north_south', 'east_west', 'ascending_east', 'ascending_west',
               'ascending_north', 'ascending_south', 'south_east', 'south_west', 'north_west', 'north_east'):
        palette.append(block('rail', shape=sh, waterlogged=False))
    # Redstone repeaters & comparators (4 facings x 4 delays + 4 facings x 2 modes = 24)
    for f in facings:
        for d in (1, 2, 3, 4):
            palette.append(block('repeater', facing=f, delay=d, locked=False, powered=(d % 2 == 0)))
        for m in ('compare', 'subtract'):
            palette.append(block('comparator', facing=f, mode=m, powered=(m == 'subtract')))
    # Trapdoors (4 facings x 2 halves x 2 open = 16)
    for f in facings:
        for h in halves:
            for op in (True, False):
                palette.append(block('oak_trapdoor', facing=f, half=h, open=op, powered=False, waterlogged=False))
    # Lanterns, chains, iron bars, glass panes, lightning rods, levers, buttons (20+)
    for hang in (True, False):
        palette.append(block('lantern', hanging=hang, waterlogged=False))
        palette.append(block('soul_lantern', hanging=hang, waterlogged=False))
    for ax in ('x', 'y', 'z'):
        palette.append(block('chain', axis=ax, waterlogged=False))
    for f in facings:
        palette.append(block('lever', face='wall', facing=f, powered=False))
        palette.append(block('stone_button', face='wall', facing=f, powered=False))
        palette.append(block('end_rod', facing=f))
        palette.append(block('grindstone', face='floor', facing=f))
        palette.append(block('lectern', facing=f, has_book=True, powered=False))
    for i in range(16):
        palette.append(block('iron_bars', north=bool(i & 1), south=bool(i & 2),
                             east=bool(i & 4), west=bool(i & 8), waterlogged=False))
    return palette


def s2_complex_regions(side=192, height=160, *, heavy=False):
    rng = np.random.default_rng(20261231)
    palette = _build_complex_palette(heavy=heavy)
    n_states = len(palette)
    if heavy:
        # Weight multipart models without duplicating palette entries. Keep the
        # full model mix and replace a quarter of occupied slots, not the air.
        multipart = np.array([i for i, state in enumerate(palette)
                              if state['Name'] in ('minecraft:hopper', 'minecraft:grindstone')
                              or (state['Name'] in ('minecraft:oak_fence', 'minecraft:cobblestone_wall')
                                  and sum(state['Properties'][d] in ('true', 'low')
                                          for d in ('north', 'south', 'east', 'west')) >= 3)], dtype=np.uint8)
    width = max(2, (n_states - 1).bit_length())  # 8 bits
    rx_s, ry_s, rz_s = 64, 80, 64
    size = nbt.Compound(x=nbt.Int(rx_s), y=nbt.Int(ry_s), z=nbt.Int(rz_s))
    regions = nbt.Compound()
    total_blocks = 0
    for ry in range(0, height, ry_s):
        for rz in range(0, side, rz_s):
            for rx in range(0, side, rx_s):
                cells = rng.integers(1, n_states, size=(ry_s, rz_s, rx_s), dtype=np.uint16)
                density = rng.random(cells.shape)
                if heavy:
                    detailed = density < 0.18
                    cells[detailed] = rng.choice(multipart, size=np.count_nonzero(detailed))
                cells[density >= (0.72 if heavy else 0.60)] = 0
                total_blocks += int(np.count_nonzero(cells))
                words = _pack_fast(cells, width)
                pos = nbt.Compound(x=nbt.Int(rx), y=nbt.Int(ry), z=nbt.Int(rz))
                regions[f'R{rx}_{ry}_{rz}'] = region(pos, size, palette, words)
    return regions, total_blocks


def s3_aquarium_regions(side=192, height=128, *, heavy=False):
    rng = np.random.default_rng(20270101)
    palette = nbt.List[nbt.Compound]([block('air')])
    # 1..4: opaque frame blocks
    for name in ('deepslate_bricks', 'stone_bricks', 'dark_prismarine', 'quartz_pillar'):
        palette.append(block(name))
    # 5: water
    palette.append(block('water', level=0))
    # 6..21: 16 stained glass
    for c in COLORS:
        palette.append(block(c + '_stained_glass'))
    # 22..29: 8 stained glass panes
    for c in COLORS[:8]:
        palette.append(block(c + '_stained_glass_pane', north=True, south=True, east=True, west=True, waterlogged=False))
    width = max(2, (len(palette) - 1).bit_length())  # 5 bits
    rx_s, ry_s, rz_s = 96, 128, 96
    size = nbt.Compound(x=nbt.Int(rx_s), y=nbt.Int(ry_s), z=nbt.Int(rz_s))
    regions = nbt.Compound()
    total_blocks = 0

    y_idx, z_idx, x_idx = np.ogrid[:ry_s, :rz_s, :rx_s]
    # Opaque structural grid (beams/pillars every 16 blocks + floor/ceiling slabs)
    opaque_frame = ((y_idx % 16 == 0) & ((x_idx % 8 == 0) | (z_idx % 8 == 0))) | ((x_idx % 16 == 0) & (z_idx % 16 == 0))
    # Both pitches divide a region exactly; keep sheets off the pillars.
    pitch = 4 if heavy else 6
    glass_x = (x_idx % pitch == 2) & ((y_idx % 16) > 0)
    glass_z = (z_idx % pitch == (1 if heavy else 4)) & ((y_idx % 16) > 0)
    # Water pools in lower half of each 16-block tier
    water_pool = ((y_idx % 16) >= 1) & ((y_idx % 16) <= 4) & ((x_idx % 16) >= 3) & ((x_idx % 16) <= 12) & ((z_idx % 16) >= 3) & ((z_idx % 16) <= 12)

    for rz in range(0, side, rz_s):
        for rx in range(0, side, rx_s):
            cells = np.zeros((ry_s, rz_s, rx_s), dtype=np.uint8)
            # Fill water pools first
            cells = np.where(water_pool, 5, cells)
            # Fill staggered glass & glass pane sheets
            g_rand = rng.integers(6, 22, size=(ry_s, rz_s, rx_s), dtype=np.uint8)
            p_rand = rng.integers(22, 30, size=(ry_s, rz_s, rx_s), dtype=np.uint8)
            cells = np.where(glass_x, g_rand, cells)
            cells = np.where(glass_z, p_rand, cells)
            # Opaque structural frame overrides
            o_rand = rng.integers(1, 5, size=(ry_s, rz_s, rx_s), dtype=np.uint8)
            cells = np.where(opaque_frame, o_rand, cells)
            total_blocks += int(np.count_nonzero(cells))
            words = _pack_fast(cells, width)
            pos = nbt.Compound(x=nbt.Int(rx), y=nbt.Int(0), z=nbt.Int(rz))
            regions[f'R{rx}_0_{rz}'] = region(pos, size, palette, words)
    return regions, total_blocks


def s4_entities_region(side=128, height=96, n_entities=None, *, heavy=False):
    if n_entities is None:
        n_entities = 49152 if heavy else 24576
    rng = np.random.default_rng(20270102)
    palette = nbt.List[nbt.Compound]([block('air')])
    for name in ('smooth_stone', 'oak_planks', 'deepslate_tiles', 'glass', 'sea_lantern', 'oak_stairs'):
        palette.append(block(name))
    width = max(2, (len(palette) - 1).bit_length())  # 3 bits
    y_idx, z_idx, x_idx = np.ogrid[:height, :side, :side]
    floors = (y_idx % 12 == 0)
    walls = ((x_idx % 32 == 0) | (z_idx % 32 == 0)) & ((y_idx % 12) < 9)
    pillars = ((x_idx % 8 == 0) & (z_idx % 8 == 0))
    if heavy:
        # Cut atriums and windows so sightlines can reach several gallery levels.
        floors = floors & ((x_idx % 16 < 8) | (z_idx % 16 < 8))
        walls = walls & ((y_idx % 12 < 2) | (y_idx % 12 > 7))
    cells = np.zeros((height, side, side), dtype=np.uint8)
    cells = np.where(floors, 1, cells)
    cells = np.where(walls, 2, cells)
    cells = np.where(pillars, 3, cells)
    # Add some glass partitions
    glass_wall = ((x_idx % 16 == 8) & ((y_idx % 12) >= 2) & ((y_idx % 12) <= 7))
    cells = np.where(glass_wall, 4, cells)
    count = int(np.count_nonzero(cells))
    words = _pack_fast(cells, width)

    # Spread the same three entity types across all gallery floors.
    ents = nbt.List[nbt.Compound]()
    xs = rng.uniform(2.0, side - 2.0, n_entities)
    zs = rng.uniform(2.0, side - 2.0, n_entities)
    floor_ids = rng.integers(0, height // 12, n_entities)
    ys = floor_ids * 12.0 + rng.uniform(1.0, 5.0, n_entities)

    tr_normal = nbt.Compound({
        'translation': nbt.List[nbt.Float]([nbt.Float(0.0), nbt.Float(0.0), nbt.Float(0.0)]),
        'left_rotation': nbt.List[nbt.Float]([nbt.Float(0.0), nbt.Float(0.0), nbt.Float(0.0), nbt.Float(1.0)]),
        'scale': nbt.List[nbt.Float]([nbt.Float(1.25), nbt.Float(1.25), nbt.Float(1.25)]),
        'right_rotation': nbt.List[nbt.Float]([nbt.Float(0.0), nbt.Float(0.0), nbt.Float(0.0), nbt.Float(1.0)]),
    })
    for i in range(n_entities):
        px, py, pz = float(xs[i]), float(ys[i]), float(zs[i])
        pos_tag = nbt.List[nbt.Double]([nbt.Double(px), nbt.Double(py), nbt.Double(pz)])
        kind = i % 3
        if kind == 0:
            col = COLORS[i % len(COLORS)]
            ents.append(nbt.Compound({
                'id': nbt.String('minecraft:block_display'),
                'Pos': pos_tag,
                'block_state': nbt.Compound(Name=nbt.String('minecraft:' + col + '_concrete')),
                'transformation': tr_normal,
            }))
        elif kind == 1:
            ents.append(nbt.Compound({
                'id': nbt.String('minecraft:armor_stand'),
                'Pos': pos_tag,
                'Rotation': nbt.List[nbt.Float]([nbt.Float(float((i * 37) % 360)), nbt.Float(0.0)]),
                'ShowArms': nbt.Byte(1),
            }))
        else:
            ents.append(nbt.Compound({
                'id': nbt.String('minecraft:item_frame'),
                'Pos': pos_tag,
                'Facing': nbt.Byte((i % 4) + 2),
                'TileX': nbt.Int(int(px)), 'TileY': nbt.Int(int(py)), 'TileZ': nbt.Int(int(pz)),
                'Item': nbt.Compound(id=nbt.String('minecraft:diamond'), Count=nbt.Byte(1)),
            }))
    size = nbt.Compound(x=nbt.Int(side), y=nbt.Int(height), z=nbt.Int(side))
    reg = region(vector(0), size, palette, words)
    reg['Entities'] = ents
    return reg, count


def s5_be_text_regions(side=128, height=96, *, heavy=False):
    rng = np.random.default_rng(20270103)
    palette = nbt.List[nbt.Compound]([block('air')])
    # 1..4: structure & non-cubic blocks
    palette.append(block('stone_bricks'))
    palette.append(block('oak_slab', type='bottom', waterlogged=False))
    palette.append(block('oak_stairs', facing='north', half='bottom', shape='straight', waterlogged=False))
    palette.append(block('oak_fence', north=True, south=True, east=False, west=False, waterlogged=False))
    # 5..6: chest & furnace
    palette.append(block('chest', facing='north', type='single', waterlogged=False))
    palette.append(block('furnace', facing='south', lit=True))
    # 7..22: 16 oak_sign rotations
    for rot in range(16):
        palette.append(block('oak_sign', rotation=rot, waterlogged=False))
    width = max(2, (len(palette) - 1).bit_length())  # 5 bits
    rx_s, ry_s, rz_s = 64, height, 64
    size = nbt.Compound(x=nbt.Int(rx_s), y=nbt.Int(ry_s), z=nbt.Int(rz_s))
    regions = nbt.Compound()
    total_blocks = 0

    y_idx, z_idx, x_idx = np.ogrid[:ry_s, :rz_s, :rx_s]
    floors = (y_idx % 8 == 0)
    be_layer = (y_idx % 8 == 1)
    rows = z_idx % (2 if heavy else 4) == 1
    sign_mask = be_layer & (x_idx % 4 == 1) & rows
    chest_mask = be_layer & (x_idx % 4 == 3) & rows
    decor_mask = be_layer & ((x_idx % 4 == 2) & (z_idx % 4 == 3))

    for rz in range(0, side, rz_s):
        for rx in range(0, side, rx_s):
            cells = np.zeros((ry_s, rz_s, rx_s), dtype=np.uint8)
            cells = np.where(floors, 1, cells)
            cells = np.where(decor_mask, rng.integers(2, 5, size=(ry_s, rz_s, rx_s), dtype=np.uint8), cells)
            cells = np.where(chest_mask, rng.integers(5, 7, size=(ry_s, rz_s, rx_s), dtype=np.uint8), cells)
            cells = np.where(sign_mask, rng.integers(7, 23, size=(ry_s, rz_s, rx_s), dtype=np.uint8), cells)
            total_blocks += int(np.count_nonzero(cells))
            words = _pack_fast(cells, width)
            tiles = nbt.List[nbt.Compound]()
            sy, sz, sx = np.nonzero(sign_mask)
            for idx, (yp, zp, xp) in enumerate(zip(sy.tolist(), sz.tolist(), sx.tolist())):
                glow = idx % (2 if heavy else 10) == 0
                msg = nbt.List[nbt.String]([
                    nbt.String(f'{{"text":"Hall {rx+xp},{yp}"}}'),
                    nbt.String(f'{{"text":"Row {rz+zp}"}}'),
                    nbt.String(f'{{"text":"Level {yp // 8 + 1}"}}' if heavy else '{"text":""}'),
                    nbt.String(f'{{"text":"Rack {idx:04d}"}}' if heavy else '{"text":""}'),
                ])
                front = nbt.Compound(has_glowing_text=nbt.Byte(glow), color=nbt.String('white'), messages=msg)
                t_entry = nbt.Compound(
                    id=nbt.String('minecraft:sign'),
                    x=nbt.Int(xp), y=nbt.Int(yp), z=nbt.Int(zp),
                    is_waxed=nbt.Byte(1),
                    front_text=front,
                )
                if heavy or glow:
                    t_entry['back_text'] = front
                tiles.append(t_entry)
            cy, cz, cx = np.nonzero(chest_mask)
            for yp, zp, xp in zip(cy.tolist(), cz.tolist(), cx.tolist()):
                be_id = 'minecraft:chest' if cells[yp, zp, xp] == 5 else 'minecraft:furnace'
                tiles.append(nbt.Compound(id=nbt.String(be_id), x=nbt.Int(xp), y=nbt.Int(yp), z=nbt.Int(zp)))
            pos = nbt.Compound(x=nbt.Int(rx), y=nbt.Int(0), z=nbt.Int(rz))
            reg = region(pos, size, palette, words)
            reg['TileEntities'] = tiles
            regions[f'R{rx}_0_{rz}'] = reg
    return regions, total_blocks


def overdraw_region(side, n_entities=262144, scale=16.0):
    main, count = filled_region(side, side, 'glass')
    rng = np.random.default_rng(20241202)
    xs = rng.uniform(0, side, n_entities)
    ys = rng.uniform(0, side, n_entities)
    zs = rng.uniform(0, side, n_entities)
    tr = nbt.Compound({
        'translation': nbt.List[nbt.Float]([nbt.Float(0.0), nbt.Float(0.0), nbt.Float(0.0)]),
        'left_rotation': nbt.List[nbt.Float]([nbt.Float(0.0), nbt.Float(0.0), nbt.Float(0.0), nbt.Float(1.0)]),
        'scale': nbt.List[nbt.Float]([nbt.Float(scale), nbt.Float(scale), nbt.Float(scale)]),
        'right_rotation': nbt.List[nbt.Float]([nbt.Float(0.0), nbt.Float(0.0), nbt.Float(0.0), nbt.Float(1.0)]),
    })
    ents = nbt.List[nbt.Compound]()
    for i in range(n_entities):
        col = COLORS[i % len(COLORS)]
        ents.append(nbt.Compound({
            'id': nbt.String('minecraft:block_display'),
            'Pos': nbt.List[nbt.Double]([nbt.Double(float(xs[i])), nbt.Double(float(ys[i])), nbt.Double(float(zs[i]))]),
            'block_state': nbt.Compound(Name=nbt.String('minecraft:' + col + '_stained_glass')),
            'transformation': tr,
        }))
    main['Entities'] = ents
    return main, count


def projection_height(side, pattern, height):
    if pattern == 'prism':
        return (PRISM_BLOCKS + side * side - 1) // (side * side)
    return side if height is None else height


def generate(side, pattern, height=None, *, heavy=False):
    height = projection_height(side, pattern, height)
    if pattern in ('cloud', 'sparse'):
        regions, count = cloud(side, pattern == 'sparse')
    elif pattern == 'overdraw':
        main, count = overdraw_region(side)
        regions = nbt.Compound(Main=main)
    elif pattern == 's1_decode':
        regions, count = decode_bomb_regions(side)
    elif pattern == 's5_signs':
        main, count = signs_region(side)
        regions = nbt.Compound(Main=main)
    elif pattern == 's1_city':
        regions, count = s1_city_regions(side, height, heavy=heavy)
    elif pattern == 's2_complex':
        regions, count = s2_complex_regions(side, height, heavy=heavy)
    elif pattern == 's3_aquarium':
        regions, count = s3_aquarium_regions(side, height, heavy=heavy)
    elif pattern == 's4_entities':
        main, count = s4_entities_region(side, height, heavy=heavy)
        regions = nbt.Compound(Main=main)
    elif pattern == 's5_be_text':
        regions, count = s5_be_text_regions(side, height, heavy=heavy)
    else:
        main, count = filled_region(side, height, pattern)
        regions = nbt.Compound(Main=main)
    size = vector(side)
    size['y'] = nbt.Int(height)
    metadata = nbt.Compound(
        Name=nbt.String(f'{pattern} {side}' + (' Heavy' if heavy else '')), Author=nbt.String('generate.py'),
        Description=nbt.String('Viewer benchmark'), RegionCount=nbt.Int(len(regions)),
        TimeCreated=nbt.Long(0), TimeModified=nbt.Long(0), EnclosingSize=size,
        TotalVolume=nbt.Int(side * height * side), TotalBlocks=nbt.Int(count))
    root = nbt.File({'Version': nbt.Int(6), 'SubVersion': nbt.Int(1),
                     'MinecraftDataVersion': nbt.Int(3465), 'Metadata': metadata,
                     'Regions': regions})
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode='wb', compresslevel=6, mtime=0) as stream:
        root.write(stream)
    return buffer.getvalue(), count


def _write_scene(parser, output, side, pattern, height, *, heavy=False):
    data, count = generate(side, pattern, height, heavy=heavy)
    if len(data) > MAX_BYTES:
        parser.error(f'{len(data)} compressed bytes exceeds {MAX_BYTES}')
    output.write_bytes(data)
    volume = side**2 * projection_height(side, pattern, height)
    print(f'{output}: {count} blocks, {volume} volume, {len(data)} compressed bytes')


def main():
    parser = argparse.ArgumentParser(description='Generate a bounded Litematica viewer benchmark.')
    parser.add_argument('output', type=Path, help='Output .litematic file or suite directory')
    parser.add_argument('side', metavar='SIDE', type=int, nargs='?')
    parser.add_argument('pattern', nargs='?', choices=('solid', 'checker', 'glass', 'detail', 'prism', 'cloud', 'sparse', 'overdraw', 's1_decode', 's5_signs', 's1_city', 's2_complex', 's3_aquarium', 's4_entities', 's5_be_text'))
    parser.add_argument('--height', type=int, help='Override height for solid, checker, glass or detail')
    parser.add_argument('--heavy-suite', action='store_true', help='Write all five S1–S5 _Heavy fixtures to output')
    args = parser.parse_args()
    if args.heavy_suite:
        if args.side is not None or args.pattern is not None or args.height is not None:
            parser.error('--heavy-suite uses fixed dimensions and patterns')
        args.output.mkdir(parents=True, exist_ok=True)
        for name, (pattern, side, height) in HEAVY_SUITE.items():
            _write_scene(parser, args.output / f'{name}_Heavy.litematic', side, pattern, height, heavy=True)
        return
    if args.side is None or args.pattern is None:
        parser.error('provide SIDE and pattern or use --heavy-suite')
    if args.pattern == 'prism':
        if args.height is not None or args.side % 16 or not 64 <= args.side <= 384:
            parser.error('Prism requires a multiple of 16 from 64 to 384 and no --height')
    elif args.pattern in ('cloud', 'sparse'):
        if args.height is not None or not 256 <= args.side <= 1024 or args.side % 256:
            parser.error('Cloud patterns require a multiple of 256 through 1024 and no --height')
    elif args.pattern == 's1_decode':
        if args.height is not None or args.side % 128 or not 128 <= args.side <= 1024:
            parser.error('s1_decode requires a multiple of 128 from 128 to 1024')
    elif args.pattern == 's5_signs':
        if args.height is not None or args.side % 16 or not 16 <= args.side <= 64:
            parser.error('s5_signs requires a multiple of 16 from 16 to 64')
    elif args.pattern in ('s1_city', 's2_complex', 's3_aquarium', 's4_entities', 's5_be_text'):
        pass
    else:
        maximum = 352 if args.pattern == 'detail' else 384
        if not 16 <= args.side <= maximum or args.side % 16:
            parser.error(f'SIDE must be a multiple of 16 from 16 to {maximum}')
        if args.height is not None and not 1 <= args.height <= maximum:
            parser.error(f'Height must be 1 to {maximum}')
    _write_scene(parser, args.output, args.side, args.pattern, args.height)


if __name__ == '__main__':
    main()
