import plistlib
import unittest
from pathlib import Path

from friday_digest import UserError
from friday_digest.cron import build_plist, crontab_line, parse_hhmm


class TimeParseTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_hhmm("13:00"), (13, 0))
        self.assertEqual(parse_hhmm("6:30"), (6, 30))

    def test_invalid(self):
        for bad in ("25:00", "13:60", "noon", "13", "13:00:00"):
            with self.assertRaises(UserError, msg=bad):
                parse_hhmm(bad)


class PlistTests(unittest.TestCase):
    def test_roundtrip_and_weekday_mapping(self):
        root = Path("/tmp/ws")
        data = plistlib.loads(build_plist(root, 13, 0, py_weekday=4))  # Friday
        self.assertEqual(data["Label"], "com.friday-digest")
        self.assertEqual(data["StartCalendarInterval"]["Weekday"], 5)  # launchd Friday
        self.assertEqual(data["StartCalendarInterval"]["Hour"], 13)
        self.assertEqual(data["WorkingDirectory"], "/tmp/ws")
        self.assertIn("--cron", data["ProgramArguments"])
        self.assertIn("run", data["ProgramArguments"])
        self.assertFalse(data["RunAtLoad"])

    def test_sunday_maps_to_zero(self):
        data = plistlib.loads(build_plist(Path("/w"), 9, 15, py_weekday=6))
        self.assertEqual(data["StartCalendarInterval"]["Weekday"], 0)


class CrontabTests(unittest.TestCase):
    def test_line_shape(self):
        line = crontab_line(Path("/tmp/ws"), 13, 0, py_weekday=4)
        self.assertTrue(line.startswith("0 13 * * 5 "))
        self.assertIn("-m friday_digest --dir /tmp/ws run --cron", line)
        self.assertIn("logs/cron.log", line)


if __name__ == "__main__":
    unittest.main()
