import unittest

from player_data_recorder_builder import make_source


class PlayerDataRecorderTests(unittest.TestCase):
    def test_source_scans_and_logs_flag_mask_changes(self):
        source = make_source({})

        self.assertIn("for (unsigned bit = 0; bit < 64; ++bit)", source)
        self.assertIn("if (!have_flags_snapshot || flags != last_flags) log_flags(flags);", source)
        self.assertIn("equipment_style=%u", source)
        self.assertIn("polling every 30 updates", source)

    def test_custom_plugin_metadata_is_applied(self):
        source = make_source({
            "plugin_name": "Buff Probe",
            "log_prefix": "buff-test",
            "major": 2,
            "minor": 3,
            "patch": 4,
        })

        self.assertIn('const char name[] = "Buff Probe";', source)
        self.assertIn('log_prefix[] = "buff-test"', source)
        self.assertIn("p->major=2; p->minor=3; p->patch=4;", source)

    def test_invalid_log_prefix_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "log_prefix"):
            make_source({"log_prefix": "buff test"})

    def test_invalid_plugin_metadata_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "plugin_name"):
            make_source({"plugin_name": "x" * 64})
        with self.assertRaisesRegex(ValueError, "version"):
            make_source({"major": 65536})


if __name__ == "__main__":
    unittest.main()
