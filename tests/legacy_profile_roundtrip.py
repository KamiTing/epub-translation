"""Run only on an intact Electron installation. Missing Node is an error."""
import json
import subprocess
import test_profile_roundtrip


class ProfileRoundtrip(test_profile_roundtrip.ProfileRoundtrip):
    def test_actual_ui_profiles_through_save_worker_and_receipt(self):
        snapshots = subprocess.check_output(
            ['node', 'tests/profile_roundtrip.mjs', '--emit'], cwd=test_profile_roundtrip.ROOT)
        self.assertEqual(json.loads(snapshots), test_profile_roundtrip.historical_profiles())
        self.exercise_profiles(json.loads(snapshots))
