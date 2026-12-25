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
import html
import json
import os
import re
import sys
import time
import urllib.error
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


# ---------- 0. config check ----------
def validate_config(cfg: dict) -> list[str]:
    """Return a list of plain-English problems; empty means the config is usable."""
    errors: list[str] = []
    cats = cfg.get("categories")
    if not isinstance(cats, dict) or not cats:
        return ["'categories' must be an object with at least one category"]
    active = 0
    for name, c in cats.items():
        if not isinstance(c, dict):
            errors.append(f"category '{name}' must be an object")
            continue
        if not isinstance(c.get("active", True), bool):
            errors.append(f"category '{name}': 'active' must be true or false")
        if c.get("active", True):
            active += 1
        feeds = c.get("feeds")
        if not isinstance(feeds, list) or not feeds:
            errors.append(f"category '{name}' needs at least one feed")
            continue
        for i, f in enumerate(feeds, 1):
            url = f.get("url", "") if isinstance(f, dict) else ""
            if not re.match(r"^https?://\S+$", url):
                errors.append(f"category '{name}', feed {i}: 'url' must start with http:// or https://")
            if not isinstance(f, dict) or not str(f.get("source", "")).strip():
                errors.append(f"category '{name}', feed {i}: 'source' name is missing")
    if active == 0:
        errors.append("no active categories: set \"active\": true on at least one")

    def number(key, lo, hi, integer=False):
        v = cfg.get(key)
        if v is None:
            return
        ok = isinstance(v, int) if integer else isinstance(v, (int, float))
        if isinstance(v, bool) or not ok or not lo <= v <= hi:
            kind = "a whole number" if integer else "a number"
            errors.append(f"'{key}' must be {kind} from {lo} to {hi}")

    number("dedupe_threshold", 0, 1)
    number("shortlist_per_category", 1, 50, integer=True)
    number("scripts_per_category", 1, 10, integer=True)
    if (isinstance(cfg.get("scripts_per_category"), int) and isinstance(cfg.get("shortlist_per_category"), int)
            and cfg["scripts_per_category"] > cfg["shortlist_per_category"]):
        errors.append("'scripts_per_category' can't be more than 'shortlist_per_category'")
    pinned = cfg.get("pinned_topics", [])
    if not isinstance(pinned, list) or not all(isinstance(p, str) and p.strip() for p in pinned):
        errors.append("'pinned_topics' must be a list of non-empty strings")
    if "now" in cfg:
        try:
            datetime.fromisoformat(cfg["now"])
        except (TypeError, ValueError):
            errors.append("'now' must be an ISO date like 2026-12-15T12:00:00+00:00")
    return errors


# ---------- 1. gather ----------
def fetch_xml(url: str, offline_dir: Path | None) -> bytes:
    if offline_dir:
        name = re.sub(r"[^a-z0-9]+", "_", url.lower()).strip("_")[-80:] + ".xml"
        return (offline_dir / name).read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "newslist-demo/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


ATOM = "{http://www.w3.org/2005/Atom}"


# Date-only forms some hand-made feeds use: "22 Dec 2026", "December 22, 2026".
_DATE_ONLY = ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%a, %d %b %Y")


def _date_only(text: str) -> datetime | None:
    for fmt in _DATE_ONLY:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_date(text: str | None) -> datetime | None:
    """RSS (RFC 822) or Atom (ISO 8601) date -> aware UTC datetime, or None."""
    if not text:
        return None
    text = text.strip()
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            dt = _date_only(text)
            if dt is None:
                return None
    # Some feeds send "-0000" or no zone at all; treat those as UTC so the
    # freshness maths never mixes naive and aware datetimes.
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def clean_text(raw: str | None) -> str:
    """Feed text to plain text: drop tags, decode entities like &amp; and &#8217;, squash spaces."""
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def atom_link(entry) -> str:
    """The entry's web page: the rel="alternate" link (or one with no rel), not self/edit/enclosure."""
    links = entry.findall(f"{ATOM}link")
    for link in links:
        if link.get("rel", "alternate") == "alternate" and link.get("href"):
            return link.get("href")
    return links[0].get("href", "") if links else ""


def parse_feed(xml: bytes, source: str, category: str) -> list[Story]:
    """Read RSS 2.0 <item>s or Atom <entry>s. Raises ET.ParseError on broken XML."""
    root = ET.fromstring(xml)
    out = []
    for item in root.iter("item"):
        title = clean_text(item.findtext("title"))
        if not title:
            continue
        summary = clean_text(item.findtext("description"))
        out.append(Story(title, (item.findtext("link") or "").strip(), source,
                         category, parse_date(item.findtext("pubDate")), summary[:300], [source]))
    for entry in root.iter(f"{ATOM}entry"):
        title = clean_text(entry.findtext(f"{ATOM}title"))
        if not title:
            continue
        link = atom_link(entry)
        date = entry.findtext(f"{ATOM}published") or entry.findtext(f"{ATOM}updated")
        summary = clean_text(entry.findtext(f"{ATOM}summary"))
        out.append(Story(title, link, source, category, parse_date(date), summary[:300], [source]))
    return out


# ---------- 2. dedupe ----------
def tokens(title: str) -> set[str]:
    """Title words for matching duplicates. Numbers and short acronyms (UK, US, AI) are kept,
    so "UK raises rates to 5%" and "US raises rates to 4%" are not merged as one story."""
    words = re.findall(r"[A-Za-z0-9]+", title.split(" - ")[0])
    keep = set()
    for w in words:
        if len(w) == 2 and w.isupper():  # an acronym, even where the word is a stopword ("US")
            keep.add(w.lower())
        elif w.lower() not in STOPWORDS and (len(w) > 2 or w.isdigit()):
            keep.add(w.lower())
    return keep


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
    freshness = min(1.0, max(0.0, 1 - hours / 24))  # 1.0 = just published, 0 after a day; future dates capped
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


def ask_with_retry(prompt: str, model: str, ask=None, attempts: int = 3, sleep=time.sleep) -> dict | None:
    """Ask OpenAI, retrying rate limits, server errors and timeouts with a growing wait.

    Returns None instead of raising, so one failed category doesn't lose the whole run.
    """
    ask = ask or ask_openai
    for attempt in range(1, attempts + 1):
        try:
            return ask(prompt, model)
        except urllib.error.HTTPError as e:
            retryable = e.code == 429 or e.code >= 500
            reason = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError) as e:
            retryable, reason = True, f"{type(e).__name__}: {e}"
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            retryable, reason = False, f"unreadable reply ({type(e).__name__})"
        if not retryable or attempt == attempts:
            print(f"OpenAI request failed: {reason}", file=sys.stderr)
            return None
        sleep(2 ** attempt)
    return None


# ---------- 5. output ----------
def _md_link(title: str, url: str) -> str:
    """A Markdown link that stays one table cell: "|" would start a new column, "[" and "]"
    would end the link text early, and spaces or brackets in the URL would end the link."""
    text = re.sub(r"([\\|\[\]])", r"\\\1", title)
    href = url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
    return f"[{text}]({href})" if href else text


def render(run_time, short, picks_by_cat) -> str:
    md = [f"# NewsList run: {run_time:%Y-%m-%d %H:%M} UTC", ""]
    for cat, items in short.items():
        md += [f"## {cat}", "", "| Score | Story | Feeds |", "|---|---|---|"]
        md += [f"| {s.score} | {_md_link(s.title, s.link)} | {len(s.sources)} |" for s in items]
        md.append("")
        picks = picks_by_cat.get(cat, {}).get("picks", [])
        for p in picks if isinstance(picks, list) else []:
            if not isinstance(p, dict) or not p.get("script"):
                continue  # a malformed pick from the model is left out, not a crash
            md += [f"### {p.get('title', 'Untitled')}", f"_Why:_ {p.get('reason', '')}", "", p["script"], ""]
    return "\n".join(md)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--out", default="output.md")
    ap.add_argument("--offline", help="folder of saved feed XML files")
    ap.add_argument("--check-config", action="store_true", help="only check the config, then exit")
    args = ap.parse_args(argv)

    try:
        cfg = json.loads(Path(args.config).read_text())
    except FileNotFoundError:
        print(f"config not found: {args.config}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as e:
        print(f"config is not valid JSON ({args.config}, line {e.lineno}): {e.msg}", file=sys.stderr)
        return 2
    problems = validate_config(cfg)
    if problems:
        print("config problems:\n" + "\n".join(f"  - {p}" for p in problems), file=sys.stderr)
        return 2
    if args.check_config:
        print("config OK")
        return 0
    offline = Path(args.offline) if args.offline else None
    now = datetime.fromisoformat(cfg["now"]) if offline and cfg.get("now") else datetime.now(timezone.utc)

    active = [c for c, v in cfg["categories"].items() if v.get("active", True)]
    raw, failed, total = [], 0, 0
    for cat in active:
        for feed in cfg["categories"][cat]["feeds"]:
            total += 1
            try:
                raw += parse_feed(fetch_xml(feed["url"], offline), feed["source"], cat)
            except Exception as e:  # one bad feed shouldn't stop the run
                failed += 1
                print(f"skip {feed['url']}: {type(e).__name__}: {e}", file=sys.stderr)
    if failed:
        print(f"{failed} of {total} feeds failed", file=sys.stderr)
    if failed == total:
        print("every feed failed, so nothing was written", file=sys.stderr)
        return 1

    stories = dedupe(raw, cfg.get("dedupe_threshold", 0.5))
    print(f"{len(raw)} items -> {len(stories)} unique stories across {len(active)} active categories")
    short = shortlist(stories, active, cfg.get("shortlist_per_category", 5), cfg.get("pinned_topics", []), now)

    picks = {}
    for cat, items in short.items():
        prompt = build_prompt(cat, items, cfg.get("scripts_per_category", 2))
        if os.environ.get("OPENAI_API_KEY") and items:
            result = ask_with_retry(prompt, cfg.get("model", "gpt-4o-mini"))
            if result is None:
                print(f"no scripts for {cat}: the OpenAI request failed, the shortlist is still written",
                      file=sys.stderr)
            else:
                picks[cat] = result
        else:
            print(f"\n--- prompt for {cat} (set OPENAI_API_KEY to send it) ---\n{prompt}")

    Path(args.out).write_text(render(now, short, picks))
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
