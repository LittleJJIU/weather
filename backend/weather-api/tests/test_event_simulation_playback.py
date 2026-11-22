"""Browser replay conversion uses frozen artifacts, never inference or pickle."""
import json
from pathlib import Path
import tempfile
import unittest

from app.services.event_simulation.playback import load_playback


def scenario():
    return {"length": 3, "metadata": {"ts": [0, .1, .2]}, "tracks": {"7": {
        "metadata": {"detected_class": "car"}, "state": {
            "valid": [True, False, True], "position": [[1, 2, .7], [0, 0, 0], [2, 3, .7]],
            "heading": [0, 0, 1], "velocity": [[3, 4], [0, 0], [0, 0]],
            "width": [2, 0, 2], "length": [4, 0, 4], "height": [1.5, 0, 1.5]}}}}


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        (self.folder / "reconstruction").mkdir()

    def load(self, value):
        (self.folder / "reconstruction" / "scenario.json").write_text(json.dumps(value), "utf8")
        return load_playback(self.folder, job_id="a" * 32, event_id=8, target_ids=["7"])

    def test_units_target_speed_and_missing_states_are_preserved(self):
        result = self.load(scenario())
        vehicle = result["vehicles"][0]
        self.assertEqual(vehicle["samples"], [[1., 2., 0., 5.], None, [2., 3., 1., 0.]])
        self.assertEqual(vehicle["dimensions_m"], {"width": 2., "length": 4., "height": 1.5})
        self.assertTrue(vehicle["is_event_target"])
        self.assertFalse(result["estimation"]["metric_validated"])
        self.assertNotIn(str(self.folder), json.dumps(result))

    def test_optional_road_data_is_an_explicit_geometry_allowlist(self):
        road = self.folder / "presentation" / "road"
        road.mkdir(parents=True)
        (road / "model.json").write_text(json.dumps({"surface_rectangles_m": [[0, 0, 4, 9]],
            "private_source_path": "hidden", "layout": {"context_layers": [
                {"kind": "schematic_edge", "rectangles_m": [[0, 0, 1, 2]]},
                {"kind": "unknown", "rectangles_m": [[0, 0, 1, 2]]}]}}), "utf8")
        result = self.load(scenario())
        self.assertEqual(result["road"]["surfaces"], [[0., 0., 4., 9.]])
        self.assertEqual(len(result["road"]["context"]), 1)
        self.assertNotIn("hidden", json.dumps(result))

    def test_nonfinite_misaligned_and_nonmonotonic_states_are_rejected(self):
        for change in ("nan", "timeline", "length", "dimensions"):
            value = scenario()
            state = value["tracks"]["7"]["state"]
            if change == "nan": state["position"][0][0] = float("nan")
            if change == "timeline": value["metadata"]["ts"] = [0, .2, .1]
            if change == "length": state["velocity"].pop()
            if change == "dimensions": state["length"][0] = -1
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load(value)

    def test_resource_limits_and_unphysical_speed(self):
        value = scenario()
        value["length"] = 3601
        value["metadata"]["ts"] = list(range(3601))
        with self.assertRaises(ValueError): self.load(value)
        value = scenario()
        value["tracks"]["7"]["state"]["velocity"][0] = [150, 0]
        self.assertIsNone(self.load(value)["vehicles"][0]["samples"][0][3])

    def test_repeated_frames_do_not_turn_moving_vehicles_into_zero_speed(self):
        value = scenario()
        value["metadata"]["repeat_frame_indices"] = [1]
        state = value["tracks"]["7"]["state"]
        state["valid"] = [True, True, True]
        for key in ("width", "length", "height"):
            state[key][1] = state[key][0]
        state["position"][1] = [1, 2, .7]
        state["velocity"] = [[3, 4], [0, 0], [3, 4]]
        result = self.load(value)["vehicles"][0]["samples"]
        self.assertEqual(result[1], [1., 2., 0., 5.])
        state["valid"][0] = False
        self.assertIsNone(self.load(value)["vehicles"][0]["samples"][1][3])


if __name__ == "__main__":
    unittest.main()
