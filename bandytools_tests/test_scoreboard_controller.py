import asyncio
import unittest

from scoreboard_controller import apply_changes


class ScoreboardControllerTests(unittest.TestCase):
    def setUp(self):
        self.state = {"f2": "0", "f5": "1.omgang", "pens_home": "", "pens_away": ""}
        self.teams = {
            "home": {"name": "f0", "color": "f1", "logo": "f20"},
            "away": {"name": "f3", "color": "f4", "logo": "f21"},
        }
        self.saved = []
        self.mirrored = []
        self.sent = []
        self.save_error = None
        self.send_result = {"ok": True}

        def save_config(values):
            self.saved.append(values)
            return self.save_error

        def mirror(values):
            self.mirrored.append(values)

        async def send(command, fields, quiet=False):
            self.sent.append((command, fields, quiet))
            return dict(self.send_result)

        self.save_config = save_config
        self.mirror = mirror
        self.send = send

    def run_apply(self, changes):
        return asyncio.run(apply_changes(
            changes, state=self.state, teams=self.teams,
            save_config=self.save_config, mirror_ui=self.mirror,
            send_scorebug=self.send,
            penalty_fields=lambda: {"f18": "1-0", "f19": "0-1"},
        ))

    def test_state_and_template_changes_are_sent_and_mirrored(self):
        changes = {"f2": "3", "pens_home": "1-0"}
        result = self.run_apply(changes)
        self.assertEqual(self.state["f2"], "3")
        self.assertEqual(self.state["pens_home"], "1-0")
        self.assertEqual(self.sent, [("update", {"f2": "3", "f18": "1-0", "f19": "0-1"}, True)])
        self.assertEqual(self.mirrored, [changes])
        self.assertEqual(result["changed"], changes)

    def test_team_configuration_is_saved(self):
        result = self.run_apply({"f0": "Solberg", "f1": "#ff0000", "f23": "🏁"})
        self.assertTrue(result["ok"])
        self.assertEqual(self.saved, [{
            "SCOREBOARD_HOME_NAME": "Solberg",
            "SCOREBOARD_HOME_COLOR": "#ff0000",
            "SCOREBOARD_CORNERS_ICON": "🏁",
        }])
        self.assertEqual(self.sent[0][1], {"f0": "Solberg", "f1": "#ff0000", "f23": "🏁"})

    def test_period_change_refreshes_penalty_fields(self):
        self.run_apply({"f5": "Straffer"})
        self.assertEqual(self.sent[0][1], {"f5": "Straffer", "f18": "1-0", "f19": "0-1"})

    def test_config_error_stops_ui_and_spx_side_effects(self):
        self.save_error = "disk full"
        result = self.run_apply({"f0": "Solberg"})
        self.assertEqual(result, {
            "ok": False, "kind": "failed", "message": "Could not save config: disk full"
        })
        self.assertEqual(self.mirrored, [])
        self.assertEqual(self.sent, [])

    def test_unsuccessful_spx_result_does_not_add_changed(self):
        self.send_result = {"ok": False, "message": "SPX unavailable"}
        result = self.run_apply({"f2": "2"})
        self.assertNotIn("changed", result)


if __name__ == "__main__":
    unittest.main()
