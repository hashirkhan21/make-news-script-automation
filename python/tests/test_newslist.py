import sys, unittest
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from newslist import Story, dedupe, score

NOW = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)

def story(title, source, cat="Tech", hours_ago=1):
    pub = NOW.replace(hour=12 - hours_ago)
    return Story(title, "", source, cat, pub, "", [source])

class TestNewsList(unittest.TestCase):
    def test_same_story_from_two_feeds_is_merged(self):
        out = dedupe([story("Cloud outage disrupts major streaming services", "A"),
                      story("Major cloud outage disrupts streaming services for hours", "B")])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].sources, ["A", "B"])

    def test_different_stories_are_kept(self):
        out = dedupe([story("Cloud outage disrupts streaming", "A"),
                      story("Phone makers agree on repair standard", "A")])
        self.assertEqual(len(out), 2)

    def test_stories_that_differ_by_country_or_number_are_kept(self):
        out = dedupe([story("UK raises interest rates to 5%", "A"),
                      story("US raises interest rates to 4%", "B")])
        self.assertEqual(len(out), 2)
        out = dedupe([story("Apple unveils iPhone 17 with new camera", "A"),
                      story("Apple unveils iPhone 17 with bigger camera", "B")])
        self.assertEqual(len(out), 1)

    def test_pinned_topic_matches_whole_words_only(self):
        pinned = ["AI"]
        self.assertGreater(score(story("New AI model ships", "A"), NOW, pinned),
                           score(story("Airline merger cleared", "A"), NOW, pinned))

    def test_more_feeds_scores_higher(self):
        one = story("Rates held", "A"); two = story("Rates held", "A"); two.sources.append("B")
        self.assertGreater(score(two, NOW, []), score(one, NOW, []))


class TestFeedParsing(unittest.TestCase):
    def test_feed_text_is_decoded_and_atom_uses_the_alternate_link(self):
        from newslist import parse_feed

        rss = b"""<rss><channel><item><title>Fed&amp;#8217;s rate call &amp;amp; markets</title>
          <description>&lt;p&gt;Rates&amp;nbsp;held &lt;b&gt;steady&lt;/b&gt;&lt;/p&gt;</description>
          <link>https://example.com/a</link></item></channel></rss>"""
        s = parse_feed(rss, "Wire", "business")[0]
        self.assertEqual(s.title, "Fed\u2019s rate call & markets")
        self.assertEqual(s.summary, "Rates held steady")

        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Chip news</title>
          <link rel="self" href="https://example.com/feed/1"/>
          <link rel="alternate" href="https://example.com/story/1"/>
          <updated>2026-12-07T09:00:00Z</updated></entry></feed>"""
        self.assertEqual(parse_feed(atom, "Atom", "tech")[0].link, "https://example.com/story/1")


class TestOpenAIFailures(unittest.TestCase):
    def test_retries_a_rate_limit_then_succeeds(self):
        import urllib.error
        from newslist import ask_with_retry

        calls = []

        def ask(prompt, model):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)
            return {"picks": []}

        self.assertEqual(ask_with_retry("p", "m", ask=ask, sleep=lambda s: None), {"picks": []})
        self.assertEqual(len(calls), 2)

    def test_gives_up_quietly_on_a_bad_key_or_unreadable_reply(self):
        import json
        import urllib.error
        from newslist import ask_with_retry

        def bad_key(prompt, model):
            raise urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)

        def not_json(prompt, model):
            raise json.JSONDecodeError("x", "doc", 0)

        self.assertIsNone(ask_with_retry("p", "m", ask=bad_key, sleep=lambda s: None))
        self.assertIsNone(ask_with_retry("p", "m", ask=not_json, sleep=lambda s: None))

    def test_render_skips_malformed_picks(self):
        from datetime import datetime, timezone
        from newslist import render

        md = render(datetime(2026, 12, 25, tzinfo=timezone.utc), {"tech": []},
                    {"tech": {"picks": [{"title": "Good", "reason": "r", "script": "Hello."}, {"title": "no script"}, "x"]}})
        self.assertIn("### Good", md)
        self.assertNotIn("no script", md)


class TestMarkdownOutput(unittest.TestCase):
    def test_headline_with_pipe_or_brackets_stays_one_table_cell(self):
        from newslist import render

        s = Story("Markets | Reuters [LIVE]", "https://e.com/a_(b)", "A", "biz", None, "", ["A"])
        row = [line for line in render(NOW, {"biz": [s]}, {}).splitlines() if "Markets" in line][0]
        self.assertIn(r"[Markets \| Reuters \[LIVE\]](https://e.com/a_%28b%29)", row)
        self.assertEqual(row.count(" | "), 2)  # three columns: score, story, feeds


if __name__ == "__main__":
    unittest.main()
