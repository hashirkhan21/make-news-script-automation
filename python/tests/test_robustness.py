import copy, io, json, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
import xml.etree.ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import newslist
from newslist import parse_date, parse_feed, score, validate_config, Story

HERE = Path(__file__).resolve().parents[1]
GOOD = json.loads((HERE / "config.json").read_text())
NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


class TestConfigValidation(unittest.TestCase):
    def errs(self, change):
        cfg = copy.deepcopy(GOOD)
        change(cfg)
        return validate_config(cfg)

    def test_shipped_config_is_valid(self):
        self.assertEqual(validate_config(GOOD), [])

    def test_no_active_category(self):
        def off(c):
            for v in c["categories"].values():
                v["active"] = False
        self.assertTrue(any("no active categories" in e for e in self.errs(off)))

    def test_bad_feed_url_and_missing_source(self):
        def bad(c):
            c["categories"]["Business"]["feeds"] = [{"url": "ftp://x", "source": ""}]
        errs = self.errs(bad)
        self.assertTrue(any("'url'" in e for e in errs))
        self.assertTrue(any("'source'" in e for e in errs))

    def test_threshold_out_of_range(self):
        self.assertTrue(any("dedupe_threshold" in e for e in self.errs(lambda c: c.update(dedupe_threshold=1.5))))

    def test_more_scripts_than_shortlist(self):
        self.assertTrue(any("can't be more" in e for e in self.errs(
            lambda c: c.update(shortlist_per_category=2, scripts_per_category=3))))

    def test_active_must_be_boolean(self):
        def s(c):
            c["categories"]["Science"]["active"] = "yes"
        self.assertTrue(any("true or false" in e for e in self.errs(s)))

    def test_empty_categories(self):
        self.assertEqual(len(validate_config({"categories": {}})), 1)


class TestFeedsAndDates(unittest.TestCase):
    def test_rss_date_without_zone_is_utc(self):
        d = parse_date("Mon, 15 Dec 2026 09:00:00 -0000")
        self.assertEqual(d.tzinfo, timezone.utc)
        # used to raise TypeError (naive minus aware) inside score()
        s = Story("x", "", "A", "Tech", d, "", ["A"])
        self.assertGreater(score(s, NOW, []), 0)

    def test_atom_feed(self):
        xml = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom story</title>
        <link href="https://example.com/a"/><updated>2026-12-15T10:00:00Z</updated></entry></feed>'''
        [s] = parse_feed(xml, "Atom src", "Tech")
        self.assertEqual((s.title, s.link), ("Atom story", "https://example.com/a"))
        self.assertEqual(s.published, datetime(2026, 12, 15, 10, tzinfo=timezone.utc))

    def test_date_only_forms_are_read(self):
        for text in ("22 Dec 2026", "December 22, 2026", "Tue, 22 Dec 2026"):
            self.assertEqual(parse_date(text), datetime(2026, 12, 22, tzinfo=timezone.utc), text)

    def test_bad_date_becomes_none(self):
        self.assertIsNone(parse_date("not a date"))

    def test_future_date_does_not_inflate_score(self):
        future = Story("x", "", "A", "Tech", NOW.replace(day=17), "", ["A"])
        fresh = Story("x", "", "A", "Tech", NOW, "", ["A"])
        self.assertEqual(score(future, NOW, []), score(fresh, NOW, []))

    def test_broken_xml_raises(self):
        with self.assertRaises(ET.ParseError):
            parse_feed(b"<rss><channel><item>", "A", "Tech")


class TestMain(unittest.TestCase):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = newslist.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_check_config_ok(self):
        code, out, _ = self.run_main("--config", str(HERE / "config.json"), "--check-config")
        self.assertEqual((code, out.strip()), (0, "config OK"))

    def test_invalid_json_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "c.json"); p.write_text("{ nope")
            code, _, err = self.run_main("--config", str(p))
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_every_feed_failing_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out_file = Path(d, "out.md")
            code, _, err = self.run_main("--config", str(HERE / "config.json"),
                                         "--offline", d, "--out", str(out_file))
            self.assertEqual(code, 1)
            self.assertFalse(out_file.exists())
        self.assertIn("every feed failed", err)

    def test_offline_sample_run(self):
        with tempfile.TemporaryDirectory() as d:
            out_file = Path(d, "out.md")
            code, out, _ = self.run_main("--config", str(HERE / "config.json"),
                                         "--offline", str(HERE.parent / "samples" / "feeds"), "--out", str(out_file))
            self.assertEqual(code, 0)
            self.assertIn("17 items -> 13 unique stories", out)
            self.assertIn("## Technology", out_file.read_text())


if __name__ == "__main__":
    unittest.main()
