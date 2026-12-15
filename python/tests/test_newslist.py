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

if __name__ == "__main__":
    unittest.main()
