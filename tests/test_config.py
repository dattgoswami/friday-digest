import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from friday_digest import UserError
from friday_digest.config import find_workspace, init_workspace, load_config


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text: str):
        (self.root / "digest.toml").write_text(text, encoding="utf-8")

    def test_minimal_defaults(self):
        self.write("")
        cfg = load_config(self.root)
        self.assertEqual(cfg.name, "The Friday Digest")
        self.assertEqual(cfg.read_day, 4)
        self.assertEqual(cfg.newsletter.unlock_streak, 4)
        self.assertFalse(cfg.arxiv.enabled)
        self.assertEqual(cfg.db_path, self.root.resolve() / "friday.db")

    def test_full_config(self):
        self.write(
            """
[digest]
name = "My Digest"
author = "Datt"
timezone = "America/Edmonton"
read_day = "friday"
max_radar = 5

[arxiv]
categories = ["cs.LG"]
keywords = ["Continual Learning"]
max_papers = 7

[github]
watch = ["SakanaAI/ShinkaEvolve"]
[[github.searches]]
name = "cl"
query = "topic:continual-learning"

[[feeds]]
name = "HN"
url = "https://hnrss.org/frontpage"

[newsletter]
unlock_streak = 4
from = "Datt <d@example.com>"
to = ["me@example.com"]
"""
        )
        cfg = load_config(self.root)
        self.assertEqual(cfg.author, "Datt")
        self.assertEqual(str(cfg.timezone), "America/Edmonton")
        self.assertEqual(cfg.arxiv.keywords, ["continual learning"])  # lowercased
        self.assertEqual(cfg.github.searches[0].name, "cl")
        self.assertEqual(cfg.feeds[0].name, "HN")
        self.assertEqual(cfg.newsletter.to, ["me@example.com"])

    def test_bad_timezone(self):
        self.write('[digest]\ntimezone = "Mars/Olympus"')
        with self.assertRaises(UserError):
            load_config(self.root)

    def test_bad_read_day(self):
        self.write('[digest]\nread_day = "caturday"')
        with self.assertRaises(UserError):
            load_config(self.root)

    def test_search_without_query(self):
        self.write('[[github.searches]]\nname = "broken"')
        with self.assertRaises(UserError):
            load_config(self.root)

    def test_bad_watch_entry(self):
        self.write('[github]\nwatch = ["not-a-full-name"]')
        with self.assertRaises(UserError):
            load_config(self.root)

    def test_feed_without_url(self):
        self.write('[[feeds]]\nname = "broken"')
        with self.assertRaises(UserError):
            load_config(self.root)

    def test_invalid_toml(self):
        self.write("this is = not [ toml")
        with self.assertRaises(UserError):
            load_config(self.root)

    def test_init_creates_and_refuses_overwrite(self):
        target = self.root / "ws"
        path = init_workspace(target)
        self.assertTrue(path.is_file())
        self.assertTrue((target / "digests").is_dir())
        cfg = load_config(target)  # template must be valid
        self.assertTrue(cfg.arxiv.enabled)
        with self.assertRaises(UserError):
            init_workspace(target)

    def test_find_workspace_walks_up(self):
        self.write("")
        nested = self.root / "a" / "b"
        nested.mkdir(parents=True)
        found = find_workspace(nested)
        self.assertEqual(found, self.root.resolve())

    def test_find_workspace_missing(self):
        with self.assertRaises(UserError):
            find_workspace(Path("/"))


if __name__ == "__main__":
    unittest.main()
