"""NewsList demo: the same logic as the Make.com scenario, runnable locally.

Pipeline (mirrors make/newslist-scenario.blueprint.json):
  1. Pull stories from RSS feeds, grouped into categories (config.json)
  2. Remove duplicate stories that several feeds carry
  3. Score and shortlist the top stories per active category
  4. Ask OpenAI to rank the shortlist and write a short spoken script
  5. Write everything to one Markdown file (the Make version writes a Google Doc)

Usage:
  python newslist.py --config config.json --out output.md
  python newslist.py --config config.json --offline ../samples/feeds   # use saved feeds
Set OPENAI_API_KEY to get AI ranking and scripts; without it the script
still fetches, dedupes and ranks, and prints the prompt it would send.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

STOPWORDS = set(
    "a an the and or of to in on for with at by from as is are was were be after over "
    "into says say new its it this that than amid about up out".split()
)


@dataclass
class Story:
    title: str
    link: str
    source: str
    category: str
    published: datetime | None
    summary: str = ""
    sources: list[str] = field(default_factory=list)
    score: float = 0.0


# ---------- 1. gather ----------
def fetch_xml(url: str, offline_dir: Path | None) -> bytes:
    if offline_dir:
        name = re.sub(r"[^a-z0-9]+", "_", url.lower()).strip("_")[-80:] + ".xml"
        return (offline_dir / name).read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "newslist-demo/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def parse_feed(xml: bytes, source: str, category: str) -> list[Story]:
    root = ET.fromstring(xml)
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        pub = item.findtext("pubDate")
        try:
            published = parsedate_to_datetime(pub) if pub else None
        except (TypeError, ValueError):
            published = None
        summary = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
        out.append(Story(title, (item.findtext("link") or "").strip(), source,
                         category, published, summary[:300], [source]))
    return out


# ---------- 2. dedupe ----------
def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", title.lower().split(" - ")[0])
    return {w for w in words if w not in STOPWORDS and len(w) > 2}


def similar(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def dedupe(stories: list[Story], threshold: float = 0.5) -> list[Story]:
    """Merge stories whose titles overlap; keep a count of how many feeds ran them."""
    kept: list[tuple[set[str], Story]] = []
    for s in stories:
        t = tokens(s.title)
        for kt, k in kept:
            if k.category == s.category and similar(t, kt) >= threshold:
                if s.source not in k.sources:
                    k.sources.append(s.source)
                break
        else:
            kept.append((t, s))
    return [k for _, k in kept]


# ---------- 3. score + shortlist ----------
def score(s: Story, now: datetime, pinned: list[str]) -> float:
    hours = (now - s.published).total_seconds() / 3600 if s.published else 24
    freshness = max(0.0, 1 - hours / 24)          # 1.0 = just published, 0 after a day
    coverage = min(len(s.sources), 4) / 4          # carried by more feeds = bigger story
    words = set(re.findall(r"[a-z0-9]+", s.title.lower()))
    pin = 0.5 if any(set(p.lower().split()) <= words for p in pinned) else 0.0  # whole-word match
    return round(0.5 * coverage + 0.4 * freshness + pin, 3)


def shortlist(stories, categories, per_cat, pinned, now):
    out = {}
    for cat in categories:
        items = [s for s in stories if s.category == cat]
        for s in items:
            s.score = score(s, now, pinned)
        out[cat] = sorted(items, key=lambda s: s.score, reverse=True)[:per_cat]
    return out


# ---------- 4. OpenAI rank + script ----------
PROMPT = """You are the producer of NewsList, a short YouTube news show.
Category: {category}
Candidate stories (score = how many outlets carry it + freshness):
{items}

1. Pick the {pick} stories most worth covering and give a one-line reason each.
2. For each pick, write a 60-90 second spoken script: plain words, a hook in the
   first sentence, no "in this video", end with one line that sets up the next story.
Return JSON: {{"picks":[{{"title":"","reason":"","script":""}}]}}"""


def build_prompt(category, items, pick):
    lines = "\n".join(f"- [{s.score}] {s.title} ({', '.join(s.sources)})" for s in items)
    return PROMPT.format(category=category, items=lines, pick=pick)


def ask_openai(prompt: str, model: str) -> dict:
    key = os.environ["OPENAI_API_KEY"]
    body = json.dumps({
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)
    return json.loads(data["choices"][0]["message"]["content"])


# ---------- 5. output ----------
def render(run_time, short, picks_by_cat) -> str:
    md = [f"# NewsList run: {run_time:%Y-%m-%d %H:%M} UTC", ""]
    for cat, items in short.items():
        md += [f"## {cat}", "", "| Score | Story | Feeds |", "|---|---|---|"]
        md += [f"| {s.score} | [{s.title}]({s.link}) | {len(s.sources)} |" for s in items]
        md.append("")
        for p in picks_by_cat.get(cat, {}).get("picks", []):
            md += [f"### {p['title']}", f"_Why:_ {p['reason']}", "", p["script"], ""]
    return "\n".join(md)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--out", default="output.md")
    ap.add_argument("--offline", help="folder of saved feed XML files")
    args = ap.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text())
    offline = Path(args.offline) if args.offline else None
    now = datetime.fromisoformat(cfg["now"]) if offline and cfg.get("now") else datetime.now(timezone.utc)

    active = [c for c, v in cfg["categories"].items() if v.get("active", True)]
    raw = []
    for cat in active:
        for feed in cfg["categories"][cat]["feeds"]:
            try:
                raw += parse_feed(fetch_xml(feed["url"], offline), feed["source"], cat)
            except Exception as e:  # one bad feed shouldn't stop the run
                print(f"skip {feed['url']}: {e}", file=sys.stderr)

    stories = dedupe(raw, cfg.get("dedupe_threshold", 0.5))
    print(f"{len(raw)} items -> {len(stories)} unique stories across {len(active)} active categories")
    short = shortlist(stories, active, cfg.get("shortlist_per_category", 5), cfg.get("pinned_topics", []), now)

    picks = {}
    for cat, items in short.items():
        prompt = build_prompt(cat, items, cfg.get("scripts_per_category", 2))
        if os.environ.get("OPENAI_API_KEY") and items:
            picks[cat] = ask_openai(prompt, cfg.get("model", "gpt-4o-mini"))
        else:
            print(f"\n--- prompt for {cat} (set OPENAI_API_KEY to send it) ---\n{prompt}")

    Path(args.out).write_text(render(now, short, picks))
    print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
