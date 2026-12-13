import math
import struct
import unittest
import zlib

from arc_slot_tool import (
    _mod_rig_pose,
    align_arc_rig,
    align_mod_rig,
    collect_reference_rig,
    reference_rig_from_arcs,
    ARC_HEADER,
    HAIRSTYLE_COUNT,
    HAIRSTYLE_ENTRY_PREFIX,
    HAIRSTYLE_ENTRY_SIZE,
    HAIRSTYLE_ENTRY_SUFFIX,
    HIDDEN_HAIR_FLAGS,
    MRL_RESOURCE,
    RMODEL,
    XFS_RESOURCE,
    ensure_helm_xfs,
    normalize_arc_rig,
    parse_arc,
    rewrite_arc,
)


def make_xfs(flags=(0, 0)):
    xfs = bytearray(b"XFS\0" + struct.pack("<H", 16) + b"\0\0")
    xfs.extend(b"mDispFlag0\0mDispFlag1\0")
    for hairstyle in range(HAIRSTYLE_COUNT):
        xfs.extend(
            HAIRSTYLE_ENTRY_PREFIX
            + struct.pack("<H", hairstyle + 2)
            + HAIRSTYLE_ENTRY_SUFFIX
            + struct.pack("<H", flags[0])
            + b"\x01\x00\x00\x00"
            + struct.pack("<H", flags[1])
        )
    return bytes(xfs)


def make_arc(resources):
    output = bytearray(12 + len(resources) * 80)
    output[:4] = ARC_HEADER
    struct.pack_into("<HH", output, 4, 17, len(resources))
    for index, (resource_type, flags, payload) in enumerate(resources):
        table = 12 + index * 80
        name = f"player\\mod\\m\\pl001\\entry{index}".encode("ascii")
        output[table:table + 64] = name.ljust(64, b"\0")
        offset = len(output)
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


def xfs_resource(arc):
    entry = next(
        entry for entry in parse_arc(arc)
        if entry["resource_type"] == XFS_RESOURCE
    )
    payload = arc[entry["offset"]:entry["offset"] + entry["size"]]
    return zlib.decompress(payload) if entry["flags"] & 0x40000000 else payload


def make_mod(
    bone_ids,
    lut,
    bone_map_count=2,
    vertices=1,
    section_fill=0x11,
    map_fill=0x22,
):
    bone_count = len(bone_ids)
    ptr_bone = 64
    ptr_bone_map = (
        ptr_bone + bone_count * (24 + 2 * 64) + 256
    )
    ptr_mat_id = ptr_bone_map + bone_map_count * 32
    mod = bytearray(ptr_mat_id + 8)
    mod[:4] = b"MOD\0"
    struct.pack_into("<H", mod, 6, bone_count)
    struct.pack_into("<II", mod, 12, vertices, vertices * 3)
    struct.pack_into("<I", mod, 24, 28 * vertices)
    struct.pack_into("<I", mod, 32, bone_map_count)
    struct.pack_into("<III", mod, 36, ptr_bone, ptr_bone_map, ptr_mat_id)
    mod[ptr_bone:ptr_bone_map] = bytes([section_fill]) * (
        ptr_bone_map - ptr_bone
    )
    for index, bone_id in enumerate(bone_ids):
        mod[ptr_bone + index * 24] = bone_id
    lut_start = ptr_bone + bone_count * (24 + 2 * 64)
    mod[lut_start:lut_start + 256] = lut
    mod[ptr_bone_map:ptr_mat_id] = bytes([map_fill]) * (
        ptr_mat_id - ptr_bone_map
    )
    mod[ptr_mat_id:] = b"meshtail"
    return bytes(mod)


class ArcHairFlagTests(unittest.TestCase):
    def test_path_rewrite_preserves_compressed_and_uncompressed_mrls(self):
        source_path = b"player\\mod\\m\\pl001\\m_helm001"
        target_path = b"player\\mod\\m\\pl001\\m_body001"
        self.assertEqual(len(source_path), len(target_path))
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                payload = zlib.compress(source_path) if compressed else source_path
                flags = 0x40000000 if compressed else 0
                source = bytearray(make_arc([(MRL_RESOURCE, flags, payload)]))
                source[12:76] = source_path.ljust(64, b"\0")

                result = rewrite_arc(source, source_path.decode(), target_path.decode())
                entry = parse_arc(result)[0]
                rewritten = result[entry["offset"]:entry["offset"] + entry["size"]]
                if compressed:
                    rewritten = zlib.decompress(rewritten)

                self.assertEqual(entry["name"], target_path.decode())
                self.assertEqual(rewritten, target_path)

    def test_path_rewrite_supports_longer_paths_in_padded_mrl_fields(self):
        source_path = b"player\\mod\\m\\pl001\\m_arm001"
        target_path = b"player\\mod\\m\\pl001\\m_body001"
        padding = b"\0" * 24
        expected = target_path + b"_BM\0" + padding[:-1]

        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                payload = source_path + b"_BM\0" + padding
                flags = 0x40000000 if compressed else 0
                if compressed:
                    payload = zlib.compress(payload)
                source = bytearray(make_arc([
                    (MRL_RESOURCE, flags, payload),
                    (0x241F5DEB, 0, b"texture"),
                ]))
                source[12:76] = source_path.ljust(64, b"\0")
                texture_name = source_path + b"_BM+A"
                source[92:156] = texture_name.ljust(64, b"\0")

                result = rewrite_arc(source, source_path.decode(), target_path.decode())
                entries = parse_arc(result)
                entry = entries[0]
                rewritten = result[entry["offset"]:entry["offset"] + entry["size"]]
                if compressed:
                    rewritten = zlib.decompress(rewritten)

                self.assertEqual(entry["name"], target_path.decode())
                self.assertEqual(entries[1]["name"], (target_path + b"_BM+A").decode())
                self.assertEqual(rewritten, expected)

    def test_path_rewrite_supports_shorter_paths_in_padded_mrl_fields(self):
        source_path = b"player\\mod\\m\\pl001\\m_body001"
        target_path = b"player\\mod\\m\\pl001\\m_arm001"
        padding = b"\0" * 24
        expected = target_path + b"_BM\0" + padding + b"\0"
        payload = source_path + b"_BM\0" + padding
        source = bytearray(make_arc([(MRL_RESOURCE, 0, payload)]))
        source[12:76] = source_path.ljust(64, b"\0")

        result = rewrite_arc(source, source_path.decode(), target_path.decode())
        entry = parse_arc(result)[0]

        self.assertEqual(entry["name"], target_path.decode())
        self.assertEqual(
            result[entry["offset"]:entry["offset"] + entry["size"]],
            expected,
        )

    def test_path_rewrite_rejects_longer_path_without_mrl_padding(self):
        source_path = b"player\\mod\\m\\pl001\\m_arm001"
        target_path = b"player\\mod\\m\\pl001\\m_body001"
        payload = source_path + b"_BM\0"
        source = bytearray(make_arc([(MRL_RESOURCE, 0, payload)]))
        source[12:76] = source_path.ljust(64, b"\0")

        with self.assertRaisesRegex(ValueError, "does not fit the padded"):
            rewrite_arc(source, source_path.decode(), target_path.decode())

    def test_rewrite_sets_both_flags_for_every_hairstyle(self):
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                payload = make_xfs((0, 0))
                flags = 0x40000000 if compressed else 0
                if compressed:
                    payload = zlib.compress(payload)
                source = make_arc([(XFS_RESOURCE, flags, payload)])

                result = rewrite_arc(source, hide_hunter_head_hair=True)
                xfs = xfs_resource(result)
                first_entry = (
                    HAIRSTYLE_ENTRY_PREFIX
                    + b"\x02\x00"
                    + HAIRSTYLE_ENTRY_SUFFIX
                )
                start = xfs.index(first_entry)
                for hairstyle in range(HAIRSTYLE_COUNT):
                    entry = start + hairstyle * HAIRSTYLE_ENTRY_SIZE
                    self.assertEqual(
                        struct.unpack_from("<H", xfs, entry + 12)[0],
                        HIDDEN_HAIR_FLAGS[0],
                    )
                    self.assertEqual(
                        struct.unpack_from("<H", xfs, entry + 18)[0],
                        HIDDEN_HAIR_FLAGS[1],
                    )

    def test_missing_helm_xfs_is_copied_and_normalized(self):
        replacement = make_arc([(RMODEL, 0, b"model")])
        target_helm_without_xfs = make_arc([(RMODEL, 0, b"target model")])
        reference = make_arc([(XFS_RESOURCE, 0x40000000, zlib.compress(make_xfs()))])

        with_xfs = ensure_helm_xfs(
            replacement,
            target_helm_without_xfs,
            reference,
        )
        result = rewrite_arc(with_xfs, hide_hunter_head_hair=True)

        self.assertEqual(
            {entry["resource_type"] for entry in parse_arc(result)},
            {RMODEL, XFS_RESOURCE},
        )
        self.assertEqual(len(parse_arc(result)), 2)
        xfs = xfs_resource(result)
        first_entry = (
            HAIRSTYLE_ENTRY_PREFIX
            + b"\x02\x00"
            + HAIRSTYLE_ENTRY_SUFFIX
        )
        start = xfs.index(first_entry)
        self.assertEqual(
            struct.unpack_from("<H", xfs, start + 12)[0],
            HIDDEN_HAIR_FLAGS[0],
        )
        self.assertEqual(
            struct.unpack_from("<H", xfs, start + 18)[0],
            HIDDEN_HAIR_FLAGS[1],
        )
        with self.assertRaisesRegex(ValueError, "neither input helm ARC"):
            ensure_helm_xfs(replacement, target_helm_without_xfs)


class ArcRigNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.bone_ids = (0, 17, 18, 19, 14, 15, 16, 1, 2, 3, 4, 9, 10, 11, 12, 5, 6, 7, 8)
        self.lut = bytes(range(256))
        self.reference = make_mod(
            self.bone_ids,
            self.lut,
            section_fill=0xA1,
            map_fill=0xB2,
        )

    def test_normalizes_rig_and_bone_maps_for_compressed_and_plain_models(self):
        source_mod = make_mod(
            self.bone_ids,
            self.lut,
            section_fill=0x33,
            map_fill=0x44,
        )
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                flags = 0x40000000 if compressed else 0
                payload = zlib.compress(source_mod) if compressed else source_mod
                source_arc = make_arc([(RMODEL, flags, payload)])

                result = normalize_arc_rig(source_arc, self.reference)
                entry = parse_arc(result)[0]
                normalized = result[
                    entry["offset"]:entry["offset"] + entry["size"]
                ]
                if compressed:
                    normalized = zlib.decompress(normalized)

                source_layout = 64
                reference_map = struct.unpack_from("<I", self.reference, 40)[0]
                map_count = struct.unpack_from("<I", self.reference, 32)[0]
                map_end = reference_map + map_count * 32
                self.assertEqual(
                    normalized[source_layout:map_end],
                    self.reference[source_layout:map_end],
                )
                self.assertEqual(normalized[-8:], b"meshtail")
                self.assertEqual(entry["flags"], flags)

    def test_rejects_different_bone_order_and_lookup_table(self):
        reversed_ids = tuple(reversed(self.bone_ids))
        with self.assertRaisesRegex(ValueError, "bone order"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, make_mod(reversed_ids, self.lut))]),
                self.reference,
            )

        different_lut = bytes(reversed(range(256)))
        with self.assertRaisesRegex(ValueError, "lookup table"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, make_mod(self.bone_ids, different_lut))]),
                self.reference,
            )

    def test_rejects_different_bone_map_count(self):
        source_mod = make_mod(self.bone_ids, self.lut, bone_map_count=1)
        with self.assertRaisesRegex(ValueError, "bone-map records"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, source_mod)]),
                self.reference,
            )

    def test_rejects_arc_without_nonempty_model(self):
        empty_mod = make_mod(self.bone_ids, self.lut, vertices=0)
        with self.assertRaisesRegex(ValueError, "no rModel with vertices"):
            normalize_arc_rig(
                make_arc([(RMODEL, 0, empty_mod)]),
                self.reference,
            )


def make_rig_mod(bones, center=(0.0, -10.0, 5.0), scale=100.0, vertices=1):
    """MOD with real bone info/local/inverse blocks; parents precede children."""
    count = len(bones)
    ptr_bone = 0x84
    ptr_bone_map = ptr_bone + count * 152 + 256
    ptr_mat_id = ptr_bone_map + 32
    mod = bytearray(ptr_mat_id + 8)
    mod[:4] = b"MOD\0"
    struct.pack_into("<H", mod, 6, count)
    struct.pack_into("<II", mod, 12, vertices, vertices * 3)
    struct.pack_into("<I", mod, 24, 28 * vertices)
    struct.pack_into("<I", mod, 32, 1)
    struct.pack_into("<III", mod, 36, ptr_bone, ptr_bone_map, ptr_mat_id)
    struct.pack_into("<3f", mod, 0x40, *center)
    absolute = []
    for index, (bone_id, parent, local) in enumerate(bones):
        origin = (0.0, 0.0, 0.0) if parent == 255 else absolute[parent]
        position = tuple(origin[axis] + local[axis] for axis in range(3))
        absolute.append(position)
        info = ptr_bone + index * 24
        mod[info], mod[info + 1] = bone_id, parent
        struct.pack_into(
            "<5f", mod, info + 4, 1.0, math.sqrt(sum(v * v for v in local)), *local
        )
        local_matrix = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *local, 1)
        struct.pack_into(
            "<16f", mod, ptr_bone + count * 24 + index * 64, *local_matrix
        )
        inverse = (
            scale, 0, 0, 0, 0, scale, 0, 0, 0, 0, scale, 0,
            *(center[axis] - position[axis] for axis in range(3)), 1,
        )
        struct.pack_into(
            "<16f", mod, ptr_bone + count * 88 + index * 64, *inverse
        )
    lut = ptr_bone + count * 152
    mod[lut:lut + 256] = bytes(range(256))
    mod[ptr_mat_id:] = b"meshtail"
    return bytes(mod)


class ArcRigAlignmentTests(unittest.TestCase):
    # Reference: waist(1) at -3, chest(2) 27 above it, neck(3) 20 above that.
    REFERENCE_BONES = (
        (0, 255, (0.0, 0.0, 0.0)),
        (1, 0, (0.0, -3.0, 0.0)),
        (2, 1, (0.0, 27.0, 0.4)),
        (3, 2, (0.0, 20.0, -2.1)),
    )
    # Source: same neck position, but the chest bone sits 20 units too low and
    # a cape bone (id 20) hangs off it.
    SOURCE_BONES = (
        (0, 255, (0.0, 0.0, 0.0)),
        (1, 0, (0.0, -3.0, 0.0)),
        (2, 1, (0.0, 7.0, 2.0)),
        (3, 2, (0.0, 40.0, -4.1)),
        (20, 2, (0.0, 20.0, -2.0)),
        (21, 4, (0.0, 0.0, -25.0)),
    )

    def setUp(self):
        self.reference = make_rig_mod(self.REFERENCE_BONES, vertices=0)
        self.reference_rig = collect_reference_rig([self.reference])
        self.source = make_rig_mod(self.SOURCE_BONES, center=(0.0, -12.0, -20.0))

    def test_chest_moves_to_reference_and_cape_stays_in_place(self):
        before = _mod_rig_pose(self.source)["bones"]
        aligned = align_mod_rig(self.source, self.reference_rig)
        after = _mod_rig_pose(aligned)["bones"]

        self.assertAlmostEqual(after[2]["abs"][1], 24.0, places=3)
        self.assertAlmostEqual(after[2]["abs"][2], 0.4, places=3)
        self.assertAlmostEqual(after[2]["local"][1], 27.0, places=3)
        self.assertAlmostEqual(after[3]["abs"][1], 44.0, places=3)
        for index in (4, 5):
            for axis in range(3):
                self.assertAlmostEqual(
                    after[index]["abs"][axis], before[index]["abs"][axis], places=3
                )
        self.assertAlmostEqual(after[4]["local"][1], 0.0, places=3)
        self.assertAlmostEqual(after[4]["local"][2], -0.4, places=3)
        self.assertEqual(after[5]["local"], before[5]["local"])

    def test_inverse_bind_uses_model_centre_and_keeps_model_scale(self):
        aligned = align_mod_rig(self.source, self.reference_rig)
        count = len(self.SOURCE_BONES)
        chest = struct.unpack_from("<16f", aligned, 0x84 + count * 88 + 2 * 64)
        self.assertAlmostEqual(chest[0], 100.0)
        self.assertAlmostEqual(chest[13], -12.0 - 24.0, places=3)
        self.assertAlmostEqual(chest[14], -20.0 - 0.4, places=3)
        cape = struct.unpack_from("<16f", aligned, 0x84 + count * 88 + 4 * 64)
        original = struct.unpack_from("<16f", self.source, 0x84 + count * 88 + 4 * 64)
        self.assertEqual(cape, original)

    def test_vertices_bone_map_and_size_are_untouched(self):
        aligned = align_mod_rig(self.source, self.reference_rig)
        count = len(self.SOURCE_BONES)
        tail = 0x84 + count * 152
        self.assertEqual(len(aligned), len(self.source))
        self.assertEqual(aligned[tail:], self.source[tail:])
        self.assertEqual(aligned[:0x84], self.source[:0x84])

    def test_alignment_is_idempotent_and_ignores_matching_rigs(self):
        aligned = align_mod_rig(self.source, self.reference_rig)
        self.assertEqual(align_mod_rig(aligned, self.reference_rig), aligned)
        same = make_rig_mod(self.REFERENCE_BONES)
        self.assertEqual(align_mod_rig(same, self.reference_rig), same)

    def test_models_without_vertices_only_get_bone_positions(self):
        source = make_rig_mod(self.SOURCE_BONES, vertices=0)
        aligned = align_mod_rig(source, self.reference_rig)
        count = len(self.SOURCE_BONES)
        inverse_block = slice(0x84 + count * 88, 0x84 + count * 152)
        self.assertEqual(aligned[inverse_block], source[inverse_block])
        self.assertAlmostEqual(
            _mod_rig_pose(aligned)["bones"][2]["abs"][1], 24.0, places=3
        )

    def test_rejects_models_with_no_shared_bones_or_rotations(self):
        stranger = make_rig_mod(((40, 255, (0.0, 0.0, 0.0)),))
        with self.assertRaisesRegex(ValueError, "shares no bones"):
            align_mod_rig(stranger, self.reference_rig)

        rotated = bytearray(self.source)
        struct.pack_into("<f", rotated, 0x84 + len(self.SOURCE_BONES) * 24 + 2 * 64, 0.5)
        with self.assertRaisesRegex(ValueError, "rotations"):
            align_mod_rig(bytes(rotated), self.reference_rig)

    def test_reference_rig_follows_the_majority_and_skips_extra_bones(self):
        odd = make_rig_mod(self.SOURCE_BONES, vertices=0)
        rig = collect_reference_rig([odd, self.reference, self.reference])
        self.assertAlmostEqual(rig[2][1], 24.0, places=3)
        self.assertNotIn(20, rig)
        with self.assertRaisesRegex(ValueError, "no usable reference"):
            collect_reference_rig([])

    def test_arc_alignment_handles_compressed_models_and_keeps_other_resources(self):
        for compressed in (False, True):
            with self.subTest(compressed=compressed):
                flags = 0x40000000 if compressed else 0
                payload = zlib.compress(self.source) if compressed else self.source
                source_arc = make_arc([
                    (RMODEL, flags | len(self.source), payload),
                    (MRL_RESOURCE, 0, b"material"),
                ])
                result = align_arc_rig(source_arc, self.reference_rig)
                entries = parse_arc(result)
                model = entries[0]
                data = result[model["offset"]:model["offset"] + model["size"]]
                if compressed:
                    data = zlib.decompress(data)
                self.assertEqual(model["flags"], flags | len(self.source))
                self.assertEqual(len(entries), 2)
                self.assertAlmostEqual(
                    _mod_rig_pose(data)["bones"][2]["abs"][1], 24.0, places=3
                )
                last = entries[1]
                self.assertEqual(
                    result[last["offset"]:last["offset"] + last["size"]],
                    b"material",
                )

    def test_arc_without_models_or_with_aligned_rig_is_returned_unchanged(self):
        plain = make_arc([(MRL_RESOURCE, 0, b"material")])
        self.assertEqual(align_arc_rig(plain, self.reference_rig), plain)
        aligned = make_arc([(RMODEL, len(self.reference), self.reference)])
        self.assertEqual(align_arc_rig(aligned, self.reference_rig), aligned)

    def test_reference_rig_from_arcs_reads_compressed_models(self):
        arc = make_arc([
            (RMODEL, 0x40000000 | len(self.reference), zlib.compress(self.reference))
        ])
        rig = reference_rig_from_arcs([arc])
        self.assertAlmostEqual(rig[3][1], 44.0, places=3)


if __name__ == "__main__":
    unittest.main()
