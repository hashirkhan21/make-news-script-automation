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


if __name__ == "__main__":
    unittest.main()
