#!/usr/bin/env python3
"""Inspect or move complete MHGU armor ARC slots."""

import argparse
import math
import struct
import zlib
from pathlib import Path

ARC_HEADER = b"ARC\0"
RMODEL = 0x58A15856
MRL_RESOURCE = 0x2749C8A8
XFS_RESOURCE = 0x66C89ED2
HIDDEN_HAIR_FLAGS = (0xFC00, 0x81FF)
HAIRSTYLE_COUNT = 32
HAIRSTYLE_ENTRY_SIZE = 20
HAIRSTYLE_ENTRY_PREFIX = b"\x05\x00"
HAIRSTYLE_ENTRY_SUFFIX = b"\x10\x00\x00\x00\x01\x00\x00\x00"
MOD_HEADER_SIZE = 64
BONE_INFO_SIZE = 24
BONE_MATRIX_SIZE = 64
BONE_LUT_SIZE = 256
BONE_MAP_RECORD_SIZE = 32
MOD_CENTER_OFFSET = 0x40
MOD_MIN_RIG_POINTER = 0x50
NO_PARENT_BONE = 0xFF
RIG_CHANGE_TOLERANCE = 1e-3
MOD_VERTEX_POINTER_OFFSET = 0x34
MOD_VERTEX_SIZE = 28
MOD_POSITION_RANGE = 32767.0
RIG_MATRIX_TOLERANCE = 1e-3
RIG_VOTE_PRECISION = 2
# Bone ids of the base player skeleton (the 19 bones of the template body rig).
# Higher ids are model-specific extras such as capes and scarves; their ids are
# reused with different meaning by different models, so they are never aligned.
CHEST_BONE_ID = 2
CHEST_ONLY_BONE_IDS = frozenset((CHEST_BONE_ID,))
# Chest, neck, head and both arm chains (shoulder to hand).
UPPER_BODY_BONE_IDS = frozenset((2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12))
STANDARD_BONE_IDS = frozenset((
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19,
))


def parse_arc(data):
    if len(data) < 12 or data[:4] != ARC_HEADER:
        raise ValueError("invalid ARC header")
    version, count = struct.unpack_from("<HH", data, 4)
    if version != 17 or 12 + count * 80 > len(data):
        raise ValueError("unsupported ARC version or incomplete entry table")

    entries = []
    for index in range(count):
        table = 12 + index * 80
        raw_name = data[table:table + 64]
        name = raw_name.split(b"\0", 1)[0].decode("ascii", "replace")
        resource_type, size, flags, offset = struct.unpack_from("<IIII", data, table + 64)
        entries.append({
            "index": index,
            "name": name,
            "raw_name": raw_name,
            "resource_type": resource_type,
            "size": size,
            "flags": flags,
            "offset": offset,
        })
    return entries


def model_info(data, entry):
    blob = data[entry["offset"]:entry["offset"] + entry["size"]]
    if entry["flags"] & 0x40000000:
        blob = zlib.decompress(blob)
    if len(blob) < 28 or blob[:4] != b"MOD\0":
        return None
    bones = struct.unpack_from("<H", blob, 6)[0]
    vertices, indices = struct.unpack_from("<II", blob, 12)
    vertex_bytes = struct.unpack_from("<I", blob, 24)[0]
    return bones, vertices, indices, vertex_bytes


def _mod_rig_layout(mod):
    if len(mod) < MOD_HEADER_SIZE or mod[:4] != b"MOD\0":
        raise ValueError("invalid MOD model header")

    bone_count = struct.unpack_from("<H", mod, 6)[0]
    bone_map_count = struct.unpack_from("<I", mod, 32)[0]
    ptr_bone, ptr_bone_map, ptr_mat_id = struct.unpack_from("<III", mod, 36)
    if bone_count == 0:
        raise ValueError("model has no bones")

    lut_start = ptr_bone + bone_count * (
        BONE_INFO_SIZE + 2 * BONE_MATRIX_SIZE
    )
    lut_end = lut_start + BONE_LUT_SIZE
    if (
        ptr_bone < MOD_HEADER_SIZE
        or lut_end > len(mod)
        or ptr_bone_map < lut_end
        or ptr_mat_id < ptr_bone_map + bone_map_count * BONE_MAP_RECORD_SIZE
        or ptr_mat_id > len(mod)
    ):
        raise ValueError("invalid MOD bone-section pointers")

    bone_ids = tuple(
        mod[ptr_bone + index * BONE_INFO_SIZE]
        for index in range(bone_count)
    )
    return {
        "bone_count": bone_count,
        "bone_map_count": bone_map_count,
        "ptr_bone": ptr_bone,
        "ptr_bone_map": ptr_bone_map,
        "ptr_mat_id": ptr_mat_id,
        "lut_start": lut_start,
        "bone_ids": bone_ids,
        "lut": mod[lut_start:lut_end],
    }


def _normalize_mod_rig(mod, reference_mod):
    source = _mod_rig_layout(mod)
    reference = _mod_rig_layout(reference_mod)
    if source["bone_count"] != reference["bone_count"]:
        raise ValueError(
            f"model has {source['bone_count']} bones; reference rig has "
            f"{reference['bone_count']}"
        )
    if source["bone_ids"] != reference["bone_ids"]:
        raise ValueError("model bone order does not match the reference rig")
    if source["lut"] != reference["lut"]:
        raise ValueError("model bone lookup table does not match the reference rig")
    if source["bone_map_count"] != reference["bone_map_count"]:
        raise ValueError(
            f"model has {source['bone_map_count']} bone-map records; reference "
            f"rig has {reference['bone_map_count']}"
        )
    source_section_size = source["ptr_bone_map"] - source["ptr_bone"]
    reference_section_size = (
        reference["ptr_bone_map"] - reference["ptr_bone"]
    )
    if source_section_size != reference_section_size:
        raise ValueError("model bone-section layout does not match the reference rig")

    result = bytearray(mod)
    result[
        source["ptr_bone"]:source["ptr_bone_map"]
    ] = reference_mod[
        reference["ptr_bone"]:reference["ptr_bone_map"]
    ]
    map_size = source["bone_map_count"] * BONE_MAP_RECORD_SIZE
    result[
        source["ptr_bone_map"]:source["ptr_bone_map"] + map_size
    ] = reference_mod[
        reference["ptr_bone_map"]:reference["ptr_bone_map"] + map_size
    ]
    return bytes(result)


def normalize_arc_rig(data, reference_mod):
    entries = parse_arc(data)
    first_resource = min(
        (entry["offset"] for entry in entries),
        default=12 + len(entries) * 80,
    )
    resources = []
    normalized_models = 0

    for entry in entries:
        start = entry["offset"]
        end = start + entry["size"]
        if start < 0 or end > len(data):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = bytes(data[start:end])
        if entry["resource_type"] == RMODEL:
            compressed = bool(entry["flags"] & 0x40000000)
            try:
                mod = zlib.decompress(payload) if compressed else payload
            except zlib.error as exc:
                raise ValueError(
                    f"could not decompress model resource {entry['name']}"
                ) from exc
            if mod[:4] == b"MOD\0":
                if len(mod) < 16 or struct.unpack_from("<I", mod, 12)[0] == 0:
                    resources.append((
                        bytes(entry["raw_name"]),
                        entry["resource_type"],
                        entry["flags"],
                        payload,
                    ))
                    continue
                try:
                    mod = _normalize_mod_rig(mod, reference_mod)
                except ValueError as exc:
                    raise ValueError(
                        f"cannot normalize {entry['name']}: {exc}"
                    ) from exc
                payload = zlib.compress(mod) if compressed else mod
                normalized_models += 1
            elif len(payload) > 0:
                raise ValueError(
                    f"cannot normalize {entry['name']}: invalid MOD model header"
                )
        resources.append((
            bytes(entry["raw_name"]),
            entry["resource_type"],
            entry["flags"],
            payload,
        ))

    if normalized_models == 0:
        raise ValueError("ARC contains no rModel with vertices to normalize")
    return _build_arc(data, resources, first_resource)


def _rig_float_matrix(mod, offset):
    return struct.unpack_from("<16f", mod, offset)


def _mod_rig_pose(mod):
    """Read the bone hierarchy as absolute bind positions.

    A MOD stores, per bone, a 24-byte info record, a local matrix and an
    inverse-bind matrix. The inverse translation is relative to the model
    bounding-box centre, so the absolute bone position is ``centre - t``.
    Only translation-only local matrices and uniform-scale inverse matrices
    are supported.
    """
    layout = _mod_rig_layout(mod)
    base = layout["ptr_bone"]
    count = layout["bone_count"]
    if base < MOD_MIN_RIG_POINTER:
        raise ValueError("unsupported MOD header: rig overlaps the bounds block")
    has_vertices = len(mod) >= 16 and struct.unpack_from("<I", mod, 12)[0] > 0
    center = struct.unpack_from("<3f", mod, MOD_CENTER_OFFSET)

    identity_cells = (0, 1, 2, 4, 5, 6, 8, 9, 10)
    bones = []
    for index in range(count):
        info = base + index * BONE_INFO_SIZE
        bone_id, parent = mod[info], mod[info + 1]
        if parent != NO_PARENT_BONE and parent >= count:
            raise ValueError("bone hierarchy references a missing parent bone")
        local = _rig_float_matrix(
            mod, base + count * BONE_INFO_SIZE + index * BONE_MATRIX_SIZE
        )
        for cell in identity_cells:
            expected = 1.0 if cell in (0, 5, 10) else 0.0
            if abs(local[cell] - expected) > RIG_MATRIX_TOLERANCE:
                raise ValueError("bone rotations in the local matrices are not supported")
        if has_vertices:
            inverse = _rig_float_matrix(
                mod,
                base + count * (BONE_INFO_SIZE + BONE_MATRIX_SIZE)
                + index * BONE_MATRIX_SIZE,
            )
            scale = inverse[0]
            if scale <= 0 or any(
                abs(inverse[cell] - (scale if cell in (0, 5, 10) else 0.0))
                > RIG_MATRIX_TOLERANCE * scale
                for cell in identity_cells
            ):
                raise ValueError("inverse bind matrices are not uniform-scale translations")
        bones.append({
            "id": bone_id,
            "parent": None if parent == NO_PARENT_BONE else parent,
            "local": tuple(local[12:15]),
        })

    absolute = [None] * count

    def resolve(index, depth=0):
        if absolute[index] is not None:
            return absolute[index]
        if depth > count:
            raise ValueError("bone hierarchy contains a cycle")
        parent = bones[index]["parent"]
        origin = (0.0, 0.0, 0.0) if parent is None else resolve(parent, depth + 1)
        absolute[index] = tuple(
            origin[axis] + bones[index]["local"][axis] for axis in range(3)
        )
        return absolute[index]

    for index in range(count):
        bones[index]["abs"] = resolve(index)
    return {
        "ptr_bone": base,
        "center": center,
        "has_vertices": has_vertices,
        "bones": bones,
    }


def collect_reference_rig(mods, bone_ids=STANDARD_BONE_IDS):
    """Return ``{bone_id: absolute_position}`` agreed on by the given MODs.

    ``mods`` is ordered by priority. For each base-skeleton bone id the
    position most MODs agree on wins; ties go to the earliest MOD.
    """
    votes = {}
    for order, mod in enumerate(mods):
        try:
            pose = _mod_rig_pose(mod)
        except ValueError:
            continue
        for bone in pose["bones"]:
            if bone["id"] not in bone_ids:
                continue
            key = tuple(round(value, RIG_VOTE_PRECISION) for value in bone["abs"])
            options = votes.setdefault(bone["id"], {})
            seen, first, position = options.get(key, (0, order, bone["abs"]))
            options[key] = (seen + 1, first, position)
    rig = {
        bone_id: max(options.values(), key=lambda item: (item[0], -item[1]))[2]
        for bone_id, options in votes.items()
    }
    if not rig:
        raise ValueError("no usable reference rig found in the supplied models")
    return rig


def _arc_mod_payloads(data):
    for entry in parse_arc(data):
        if entry["resource_type"] != RMODEL:
            continue
        payload = bytes(data[entry["offset"]:entry["offset"] + entry["size"]])
        if entry["flags"] & 0x40000000:
            try:
                payload = zlib.decompress(payload)
            except zlib.error as exc:
                raise ValueError(
                    f"could not decompress model resource {entry['name']}"
                ) from exc
        if payload[:4] == b"MOD\0":
            yield payload


def reference_rig_from_arcs(arcs, skinned_first=False):
    """Build the reference rig from ARC files given in priority order.

    With ``skinned_first`` the rig authored with a mesh wins: models that have
    vertices decide every bone they contain, and the mesh-less parts
    (``arm``/``wst``/``leg``) only fill in the bones that no skinned model has.
    """
    mods = []
    for data in arcs:
        mods.extend(_arc_mod_payloads(data))
    if not skinned_first:
        return collect_reference_rig(mods)
    skinned = [
        mod for mod in mods
        if len(mod) >= 16 and struct.unpack_from("<I", mod, 12)[0] > 0
    ]
    plain = [mod for mod in mods if not any(mod is other for other in skinned)]
    rig = {}
    for group in (plain, skinned):
        if not group:
            continue
        try:
            rig.update(collect_reference_rig(group))
        except ValueError:
            continue
    if not rig:
        raise ValueError("no usable reference rig found in the supplied models")
    return rig


def restrict_reference_rig(reference_rig, bone_ids):
    """Keep only ``bone_ids`` of a reference rig so other bones stay as authored."""
    restricted = {
        bone_id: position
        for bone_id, position in reference_rig.items()
        if bone_id in bone_ids
    }
    if not restricted:
        raise ValueError("reference rig has none of the requested bones")
    return restricted


def align_mod_rig(
    mod,
    reference_rig,
    strength=1.0,
    chest_offset=0.0,
    chest_offset_z=0.0,
    upper_body_offset_z=0.0,
):
    """Move the bones the model shares with ``reference_rig`` to the reference.

    The game animates the reference skeleton. A model authored with a
    different bind pose (for example a chest bone at another height) is
    displaced by the difference, which shows up as a shifted torso. Aligning
    the bone positions and the matching inverse-bind translations makes the
    mesh render where it was authored. Bones that the reference does not know
    (capes, scarves) keep their absolute position and are re-anchored to
    their moved parent. Vertices, skin weights, the bone-map records and the
    inverse-bind scale are left untouched.

    ``strength`` blends between keeping the model's own bone positions (0.0)
    and moving them fully onto the reference (1.0). With a value below 1 the
    mesh keeps ``(1 - strength)`` of the original offset, which lifts a torso
    that ends up slightly too low after a full alignment.

    ``chest_offset`` adds a fixed height (model units) to the aligned chest
    bone. Because the game places the mesh at ``game_bone - bind_bone``, a
    positive value lowers the torso and a negative value raises it. The neck,
    shoulders and other bones keep their own target positions.
    ``chest_offset_z`` does the same along the depth axis: the character faces
    +Z, so a positive value moves the torso back and a negative one forward.
    ``upper_body_offset_z`` shifts the chest, neck, head and both arms
    together along Z (same sign convention), keeping their relative layout.
    """
    if not 0.0 <= strength <= 1.0:
        raise ValueError("alignment strength must be between 0 and 1")
    pose = _mod_rig_pose(mod)
    bones = pose["bones"]
    if not any(bone["id"] in reference_rig for bone in bones):
        raise ValueError("model shares no bones with the reference rig")

    count = len(bones)
    base = pose["ptr_bone"]
    center = pose["center"]
    reference_rig = dict(reference_rig)
    if (chest_offset or chest_offset_z) and CHEST_BONE_ID in reference_rig:
        x, y, z = reference_rig[CHEST_BONE_ID]
        reference_rig[CHEST_BONE_ID] = (x, y + chest_offset, z + chest_offset_z)
    target = [
        tuple(
            bone["abs"][axis]
            + strength * (reference_rig[bone["id"]][axis] - bone["abs"][axis])
            for axis in range(3)
        )
        if bone["id"] in reference_rig
        else bone["abs"]
        for bone in bones
    ]
    if upper_body_offset_z:
        for index, bone in enumerate(bones):
            if bone["id"] in UPPER_BODY_BONE_IDS:
                x, y, z = target[index]
                target[index] = (x, y, z + upper_body_offset_z)
    result = bytearray(mod)
    for index, bone in enumerate(bones):
        parent = bone["parent"]
        origin = (0.0, 0.0, 0.0) if parent is None else target[parent]
        local = tuple(target[index][axis] - origin[axis] for axis in range(3))
        if any(
            abs(local[axis] - bone["local"][axis]) > RIG_CHANGE_TOLERANCE
            for axis in range(3)
        ):
            struct.pack_into(
                "<3f",
                result,
                base + count * BONE_INFO_SIZE + index * BONE_MATRIX_SIZE + 48,
                *local,
            )
            struct.pack_into(
                "<4f",
                result,
                base + index * BONE_INFO_SIZE + 8,
                math.sqrt(sum(value * value for value in local)),
                *local,
            )
        if pose["has_vertices"] and any(
            abs(target[index][axis] - bone["abs"][axis]) > RIG_CHANGE_TOLERANCE
            for axis in range(3)
        ):
            struct.pack_into(
                "<3f",
                result,
                base
                + count * (BONE_INFO_SIZE + BONE_MATRIX_SIZE)
                + index * BONE_MATRIX_SIZE
                + 48,
                *(center[axis] - target[index][axis] for axis in range(3)),
            )
    return bytes(result)


def align_arc_rig(
    data,
    reference_rig,
    strength=1.0,
    chest_offset=0.0,
    chest_offset_z=0.0,
    upper_body_offset_z=0.0,
):
    """Apply :func:`align_mod_rig` to every rModel in an ARC.

    ARCs without a rigged model are returned unchanged.
    """
    entries = parse_arc(data)
    first_resource = min(
        (entry["offset"] for entry in entries),
        default=12 + len(entries) * 80,
    )
    resources = []
    changed = False
    for entry in entries:
        start = entry["offset"]
        end = start + entry["size"]
        if start < 0 or end > len(data):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = bytes(data[start:end])
        if entry["resource_type"] == RMODEL:
            compressed = bool(entry["flags"] & 0x40000000)
            try:
                mod = zlib.decompress(payload) if compressed else payload
            except zlib.error as exc:
                raise ValueError(
                    f"could not decompress model resource {entry['name']}"
                ) from exc
            if mod[:4] == b"MOD\0" and len(mod) >= 16:
                has_vertices = struct.unpack_from("<I", mod, 12)[0] > 0
                try:
                    aligned = align_mod_rig(
                        mod,
                        reference_rig,
                        strength,
                        chest_offset,
                        chest_offset_z,
                        upper_body_offset_z,
                    )
                except ValueError as exc:
                    if not has_vertices and "shares no bones" in str(exc):
                        aligned = mod
                    else:
                        raise ValueError(
                            f"cannot align rig of {entry['name']}: {exc}"
                        ) from exc
                if aligned != mod:
                    payload = zlib.compress(aligned) if compressed else aligned
                    changed = True
        resources.append((
            bytes(entry["raw_name"]),
            entry["resource_type"],
            entry["flags"],
            payload,
        ))
    if not changed:
        return bytes(data)
    return _build_arc(data, resources, first_resource)


def _mod_inverse_scale(mod, pose):
    count = len(pose["bones"])
    return struct.unpack_from("<f", mod, pose["ptr_bone"] + count * 88)[0]


def _mod_vertex_block(mod):
    count = struct.unpack_from("<I", mod, 12)[0]
    start = struct.unpack_from("<I", mod, MOD_VERTEX_POINTER_OFFSET)[0]
    if (
        count == 0
        or start < MOD_HEADER_SIZE
        or start + count * MOD_VERTEX_SIZE > len(mod)
    ):
        raise ValueError("invalid MOD vertex block")
    return start, count


def rebase_mod_to_reference(mod, reference_mod):
    """Give a model the reference rig's bone section without moving its mesh.

    The reference (for example the Kabuto template body) supplies the bone
    info, local matrices and inverse-bind matrices of every bone id the two
    models share, byte for byte. Because those inverse matrices also carry the
    reference's quantisation scale and bounds centre, the vertex positions are
    re-encoded to that scale and centre, so every vertex keeps its position.
    Bones the reference does not know (capes, scarves) keep their absolute
    position, are re-anchored to their parent, and get inverse matrices in the
    reference's scale. The bone count may therefore differ from the reference.
    """
    pose = _mod_rig_pose(mod)
    reference = _mod_rig_pose(reference_mod)
    if not pose["has_vertices"] or not reference["has_vertices"]:
        raise ValueError("both models need a vertex block to rebase a rig")
    layout = _mod_rig_layout(mod)
    bones = pose["bones"]
    ref_bones = reference["bones"]
    count = len(bones)
    ref_count = len(ref_bones)
    base = pose["ptr_bone"]
    ref_base = reference["ptr_bone"]

    src_index = {bone["id"]: index for index, bone in enumerate(bones)}
    ref_index = {bone["id"]: index for index, bone in enumerate(ref_bones)}
    if not any(bone_id in src_index for bone_id in ref_index):
        raise ValueError("model shares no bones with the reference rig")
    for bone_id, index in ref_index.items():
        if bone_id not in src_index:
            continue
        parent = ref_bones[index]["parent"]
        ref_parent_id = None if parent is None else ref_bones[parent]["id"]
        own_parent = bones[src_index[bone_id]]["parent"]
        own_parent_id = None if own_parent is None else bones[own_parent]["id"]
        if ref_parent_id != own_parent_id:
            raise ValueError(
                f"bone id {bone_id} has a different parent than the reference"
            )

    scale = _mod_inverse_scale(reference_mod, reference)
    old_scale = _mod_inverse_scale(mod, pose)
    old_center = pose["center"]
    new_center = reference["center"]

    new_abs = [
        ref_bones[ref_index[bone["id"]]]["abs"]
        if bone["id"] in ref_index
        else bone["abs"]
        for bone in bones
    ]
    matrix_pair = BONE_INFO_SIZE + BONE_MATRIX_SIZE
    result = bytearray(mod)
    for index, bone in enumerate(bones):
        info = base + index * BONE_INFO_SIZE
        local_at = base + count * BONE_INFO_SIZE + index * BONE_MATRIX_SIZE
        inverse_at = base + count * matrix_pair + index * BONE_MATRIX_SIZE
        if bone["id"] in ref_index:
            source = ref_index[bone["id"]]
            record = bytearray(
                reference_mod[
                    ref_base + source * BONE_INFO_SIZE:
                    ref_base + (source + 1) * BONE_INFO_SIZE
                ]
            )
            for field in (1, 2):
                value = record[field]
                if value < ref_count and ref_bones[value]["id"] in src_index:
                    record[field] = src_index[ref_bones[value]["id"]]
                else:
                    record[field] = mod[info + field]
            result[info:info + BONE_INFO_SIZE] = record
            ref_local = ref_base + ref_count * BONE_INFO_SIZE + source * BONE_MATRIX_SIZE
            ref_inverse = ref_base + ref_count * matrix_pair + source * BONE_MATRIX_SIZE
            result[local_at:local_at + BONE_MATRIX_SIZE] = reference_mod[
                ref_local:ref_local + BONE_MATRIX_SIZE
            ]
            result[inverse_at:inverse_at + BONE_MATRIX_SIZE] = reference_mod[
                ref_inverse:ref_inverse + BONE_MATRIX_SIZE
            ]
            continue

        parent = bone["parent"]
        origin = (0.0, 0.0, 0.0) if parent is None else new_abs[parent]
        local = tuple(new_abs[index][axis] - origin[axis] for axis in range(3))
        if any(
            abs(local[axis] - bone["local"][axis]) > RIG_CHANGE_TOLERANCE
            for axis in range(3)
        ):
            struct.pack_into("<3f", result, local_at + 48, *local)
            struct.pack_into(
                "<4f",
                result,
                info + 8,
                math.sqrt(sum(value * value for value in local)),
                *local,
            )
        inverse = list(struct.unpack_from("<16f", mod, inverse_at))
        inverse[0] = inverse[5] = inverse[10] = scale
        for axis in range(3):
            inverse[12 + axis] = new_center[axis] - new_abs[index][axis]
        struct.pack_into("<16f", result, inverse_at, *inverse)

    start, vertex_count = _mod_vertex_block(mod)
    factor = old_scale / MOD_POSITION_RANGE
    inverse_factor = MOD_POSITION_RANGE / scale
    radius = 0.0
    for vertex in range(vertex_count):
        offset = start + vertex * MOD_VERTEX_SIZE
        x, y, z = struct.unpack_from("<3h", mod, offset)
        world = (
            old_center[0] + x * factor,
            old_center[1] + y * factor,
            old_center[2] + z * factor,
        )
        encoded = tuple(
            round((world[axis] - new_center[axis]) * inverse_factor)
            for axis in range(3)
        )
        if any(abs(value) > 32767 for value in encoded):
            raise ValueError(
                "mesh does not fit the reference model's position range"
            )
        struct.pack_into("<3h", result, offset, *encoded)
        radius = max(
            radius,
            math.sqrt(
                sum((world[axis] - new_center[axis]) ** 2 for axis in range(3))
            ),
        )
    struct.pack_into("<3f", result, MOD_CENTER_OFFSET, *new_center)
    struct.pack_into("<f", result, MOD_CENTER_OFFSET + 12, radius)
    for record in range(layout["bone_map_count"]):
        struct.pack_into(
            "<4f",
            result,
            layout["ptr_bone_map"] + record * BONE_MAP_RECORD_SIZE + 16,
            *new_center,
            radius,
        )
    return bytes(result)


def rebase_arc_to_reference(data, reference_arc):
    """Apply :func:`rebase_mod_to_reference` to every skinned model in an ARC."""
    reference_mod = None
    for payload in _arc_mod_payloads(reference_arc):
        if len(payload) >= 16 and struct.unpack_from("<I", payload, 12)[0] > 0:
            reference_mod = payload
            break
    if reference_mod is None:
        raise ValueError("reference ARC contains no skinned model")
    entries = parse_arc(data)
    first_resource = min(
        (entry["offset"] for entry in entries),
        default=12 + len(entries) * 80,
    )
    resources = []
    changed = False
    for entry in entries:
        start = entry["offset"]
        end = start + entry["size"]
        if start < 0 or end > len(data):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = bytes(data[start:end])
        if entry["resource_type"] == RMODEL:
            compressed = bool(entry["flags"] & 0x40000000)
            try:
                mod = zlib.decompress(payload) if compressed else payload
            except zlib.error as exc:
                raise ValueError(
                    f"could not decompress model resource {entry['name']}"
                ) from exc
            if (
                mod[:4] == b"MOD\0"
                and len(mod) >= 16
                and struct.unpack_from("<I", mod, 12)[0] > 0
            ):
                try:
                    rebased = rebase_mod_to_reference(mod, reference_mod)
                except ValueError as exc:
                    raise ValueError(
                        f"cannot rebase rig of {entry['name']}: {exc}"
                    ) from exc
                payload = zlib.compress(rebased) if compressed else rebased
                changed = True
        resources.append((
            bytes(entry["raw_name"]),
            entry["resource_type"],
            entry["flags"],
            payload,
        ))
    if not changed:
        return bytes(data)
    return _build_arc(data, resources, first_resource)


def _hide_hunter_hair(xfs):
    if (
        len(xfs) < 8
        or xfs[:4] != b"XFS\0"
        or struct.unpack_from("<H", xfs, 4)[0] != 16
        or b"mDispFlag0\0" not in xfs
        or b"mDispFlag1\0" not in xfs
    ):
        raise ValueError("unsupported XFS hairstyle display-flag resource")

    first_entry = HAIRSTYLE_ENTRY_PREFIX + b"\x02\x00" + HAIRSTYLE_ENTRY_SUFFIX
    start = xfs.find(first_entry)
    if start < 0 or xfs.find(first_entry, start + 1) >= 0:
        raise ValueError("could not locate the XFS hairstyle display-flag table")

    result = bytearray(xfs)
    for hairstyle in range(HAIRSTYLE_COUNT):
        entry = start + hairstyle * HAIRSTYLE_ENTRY_SIZE
        entry_prefix = (
            HAIRSTYLE_ENTRY_PREFIX
            + struct.pack("<H", hairstyle + 2)
            + HAIRSTYLE_ENTRY_SUFFIX
        )
        if result[entry:entry + len(entry_prefix)] != entry_prefix:
            raise ValueError("incomplete or unsupported XFS hairstyle flag table")
        struct.pack_into("<H", result, entry + 12, HIDDEN_HAIR_FLAGS[0])
        struct.pack_into("<H", result, entry + 18, HIDDEN_HAIR_FLAGS[1])
    return bytes(result)


def _build_arc(data, resources, first_resource):
    table_end = 12 + len(resources) * 80
    data_start = max(first_resource, table_end)
    output = bytearray(data[:12])
    struct.pack_into("<H", output, 6, len(resources))
    output.extend(b"\0" * (len(resources) * 80))
    output.extend(b"\0" * (data_start - len(output)))
    for index, (name, resource_type, flags, payload) in enumerate(resources):
        table = 12 + index * 80
        offset = len(output)
        output[table:table + 64] = name
        struct.pack_into(
            "<IIII",
            output,
            table + 64,
            resource_type,
            len(payload),
            flags,
            offset,
        )
        output.extend(payload)
    return bytes(output)


def ensure_helm_xfs(data, *reference_helms):
    entries = parse_arc(data)
    if any(entry["resource_type"] == XFS_RESOURCE for entry in entries):
        return bytes(data)

    reference_xfs = None
    for reference_helm in reference_helms:
        reference_entries = parse_arc(reference_helm)
        xfs_entries = [
            entry for entry in reference_entries
            if entry["resource_type"] == XFS_RESOURCE
        ]
        if not xfs_entries:
            continue
        if len(xfs_entries) != 1:
            raise ValueError("reference helm ARC must contain exactly one XFS resource")
        reference_xfs = (reference_helm, xfs_entries[0])
        break
    if reference_xfs is None:
        raise ValueError("neither input helm ARC contains an XFS resource")

    reference_helm, entry = reference_xfs
    payload = reference_helm[entry["offset"]:entry["offset"] + entry["size"]]
    if len(payload) != entry["size"]:
        raise ValueError("incomplete XFS resource in reference helm ARC")

    model_entry = next(
        (
            current for current in entries
            if current["resource_type"] == RMODEL
        ),
        None,
    )
    xfs_name = (
        bytes(model_entry["raw_name"])
        if model_entry
        else bytes(entry["raw_name"])
    )
    resources = []
    for current in entries:
        start = current["offset"]
        end = start + current["size"]
        if end > len(data):
            raise ValueError(f"incomplete ARC resource: {current['name']}")
        resources.append((
            bytes(current["raw_name"]),
            current["resource_type"],
            current["flags"],
            bytes(data[start:end]),
        ))
    resources.append((
        xfs_name,
        entry["resource_type"],
        entry["flags"],
        bytes(payload),
    ))
    first_resource = min(
        (current["offset"] for current in entries),
        default=12 + len(entries) * 80,
    )
    return _build_arc(data, resources, first_resource)


def _replace_padded_path(data, source, target):
    if len(source) == len(target):
        return data.replace(source, target)

    result = bytearray(data)
    position = 0
    while True:
        position = data.find(source, position)
        if position < 0:
            break
        string_end = data.find(b"\0", position + len(source))
        if string_end < 0:
            raise ValueError(
                "cannot resize an internal path without a null-terminated padded field"
            )

        suffix = data[position + len(source):string_end]
        if suffix and (
            suffix[0] not in (ord("_"), ord("+"))
            or any(
                not (
                    48 <= character <= 57
                    or 65 <= character <= 90
                    or 97 <= character <= 122
                    or character in b"_+-."
                )
                for character in suffix
            )
        ):
            raise ValueError("unsupported data follows the internal path in its field")

        field_end = string_end + 1
        while field_end < len(data) and data[field_end] == 0:
            field_end += 1
        field_size = field_end - position
        replacement = target + suffix + b"\0"
        if len(replacement) > field_size:
            raise ValueError(
                "target internal path does not fit the padded source path field"
            )

        result[position:field_end] = (
            replacement + b"\0" * (field_size - len(replacement))
        )
        position = field_end
    return bytes(result)


def rewrite_arc(
    data,
    source_path=None,
    target_path=None,
    hide_hunter_head_hair=False,
):
    if bool(source_path) != bool(target_path):
        raise ValueError("provide both source_path and target_path")
    if source_path and source_path != target_path:
        source = source_path.encode("ascii")
        target = target_path.encode("ascii")
    else:
        source = target = None

    if source is None and not hide_hunter_head_hair:
        return bytes(data)

    entries = parse_arc(data)
    first_resource = min(
        (entry["offset"] for entry in entries),
        default=12 + len(entries) * 80,
    )
    rewritten = []

    for entry in entries:
        offset = entry["offset"]
        end = offset + entry["size"]
        if offset < 0 or end > len(data):
            raise ValueError(f"incomplete ARC resource: {entry['name']}")
        payload = bytes(data[offset:end])
        name = bytes(entry["raw_name"])
        if source and source in name:
            name = _replace_padded_path(name, source, target)

        rewrite_xfs = (
            entry["resource_type"] == XFS_RESOURCE
            and hide_hunter_head_hair
        )
        if entry["resource_type"] == MRL_RESOURCE or rewrite_xfs:
            material = payload
            compressed = bool(entry["flags"] & 0x40000000)
            if compressed:
                try:
                    material = zlib.decompress(payload)
                except zlib.error as exc:
                    raise ValueError(
                        f"could not decompress resource {entry['name']}"
                    ) from exc

            if (
                entry["resource_type"] == MRL_RESOURCE
                and source
                and source in material
            ):
                material = _replace_padded_path(material, source, target)
                payload = zlib.compress(material) if compressed else material
            elif rewrite_xfs:
                material = _hide_hunter_hair(material)
                payload = zlib.compress(material) if compressed else material

        rewritten.append((name, entry["resource_type"], entry["flags"], payload))

    return _build_arc(data, rewritten, first_resource)


def list_arc(path):
    data = path.read_bytes()
    print(f"{path}")
    for entry in parse_arc(data):
        kind = "rModel" if entry["resource_type"] == RMODEL else f"0x{entry['resource_type']:08X}"
        extra = ""
        if entry["resource_type"] == RMODEL:
            info = model_info(data, entry)
            if info:
                bones, vertices, indices, vertex_bytes = info
                extra = (
                    f" bones={bones} vertices={vertices} "
                    f"indices={indices} vertex_bytes={vertex_bytes}"
                )
        print(f"[{entry['index']:02d}] {kind} {entry['name']}{extra}")


def copy_slot(source, out, rewrite_from=None, rewrite_to=None):
    data = source.read_bytes()
    entries = parse_arc(data)
    models = [entry for entry in entries if entry["resource_type"] == RMODEL]
    if not models:
        raise ValueError(f"{source}: no rModel resource found")

    if rewrite_from or rewrite_to:
        if not rewrite_from or not rewrite_to:
            raise ValueError("provide both --rewrite-from and --rewrite-to")
        data = rewrite_arc(data, rewrite_from, rewrite_to)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"copied slot resource: {source} -> {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("list", help="list ARC resources")
    inspect.add_argument("arc", type=Path)

    copy = sub.add_parser("copy-slot", help="copy a complete ARC to another slot")
    copy.add_argument("source", type=Path)
    copy.add_argument("output", type=Path)
    copy.add_argument("--rewrite-from")
    copy.add_argument("--rewrite-to")

    args = parser.parse_args()
    if args.command == "list":
        list_arc(args.arc)
    else:
        copy_slot(
            args.source,
            args.output,
            args.rewrite_from,
            args.rewrite_to,
        )


if __name__ == "__main__":
    main()
