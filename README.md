# NewsList: news feeds to YouTube scripts, every 8 hours (Make.com demo)

[![tests](https://github.com/hashirkhan21/make-news-script-automation/actions/workflows/tests.yml/badge.svg)](https://github.com/hashirkhan21/make-news-script-automation/actions/workflows/tests.yml)

A small demo of a hands-off news pipeline for a YouTube news channel:

1. Pull fresh stories from RSS feeds, one list of feeds per category
2. Run only the categories you've switched on
3. Drop duplicates, so one story carried by three outlets becomes one story (and counts as bigger news)
4. Have OpenAI rank the shortlist and write short spoken scripts
5. Append the scripts to one Google Doc you can read on your phone

It comes in two parts:

| Part | What it is |
|---|---|
| `make/newslist-scenario.blueprint.json` | The Make.com scenario, ready to import |
| `python/newslist.py` | The same logic in plain Python, so you can run and test it locally without a Make account |

> Built as a demo for this use case. It is not a client deliverable and has no production usage behind it.
> So far the Python version has run on the saved sample feeds only. The Make.com blueprint and the OpenAI step have not been run against live accounts.

## How the flow works

```mermaid
flowchart LR
    A[Schedule<br/>every 8 hours] --> B[Google Sheet<br/>Feeds tab<br/>active categories only]
    B --> C[RSS<br/>read each feed]
    C --> D{Published in<br/>last 8 hours?}
    D -- yes --> E[Story key<br/>normalised title]
    E --> F{Seen before?<br/>Data store}
    F -- no --> G[Save key]
    G --> H[Group stories<br/>by category]
    H --> I[OpenAI<br/>rank + write scripts]
    I --> J[Google Doc<br/>append this run]
```

Make.com modules, in order:

| # | Module | Job |
|---|---|---|
| 1 | Google Sheets: Search rows | Reads the `Feeds` tab and keeps only rows where `active` is TRUE |
| 2 | RSS: Retrieve RSS feed items | Reads up to 15 items per feed |
| 3 | Tools: Set variable | Filter keeps items from the last 8 hours, then makes a `story_key` from the cleaned-up title |
| 4-5 | Data store: Get / Add record | Skips stories already seen in an earlier run, saves new ones |
| 6 | Text aggregator (grouped by category) | One list of new stories per category |
| 7 | OpenAI: Create a completion | Treats near-identical headlines as one story, ranks, writes 2 scripts per category as JSON |
| 8 | JSON: Parse | Turns the reply into fields |
| 9 | Google Docs: Append text | Adds a heading with the category and time, the picks and the scripts |

Turning a category on or off is just changing TRUE/FALSE in the sheet. No need to open Make.

## Set up the Make.com scenario

You need your own Make.com account, OpenAI API key and Google account.

1. Copy `make/feeds-sheet-template.csv` into a Google Sheet, name the tab `Feeds`, and put your real feed URLs in. Set `active` to TRUE for the categories you want covered.
2. Create an empty Google Doc for the scripts.
3. In Make: **Scenarios > Create a new scenario > ... menu > Import Blueprint**, and pick `newslist-scenario.blueprint.json`.
4. Open each module that needs an account (Google Sheets, OpenAI, Google Docs) and connect yours. Pick your sheet in module 1 and your doc in module 9.
5. In modules 4 and 5, create a data store called `newslist_seen` with fields `title`, `category`, `seen_at`.
6. Run once with **Run once** and check the doc. Then set the schedule to every 480 minutes (8 hours) and switch it on.

The blueprint was written by hand for this demo. After import, open each module once to confirm the field mappings, since Make sometimes resets them when the connected accounts change.

Costs to expect: three runs a day uses roughly 9 modules x feeds x stories operations, so a busy feed list can outgrow Make's free tier. `gpt-4o-mini` keeps the OpenAI side to cents per day.

## Run the Python version

No packages needed, Python 3.10+.

```bash
cd python
python newslist.py --config config.json --offline ../samples/feeds --out ../samples/sample-run.md   # saved sample feeds
python newslist.py --config config.json --check-config                                               # check the config only
python -m unittest discover -s tests                                                                  # 26 tests
```

Before each run the config is checked, and every problem is listed in plain words (a feed URL that isn't http/https, a category with no feeds, no active category, a threshold outside 0 to 1, more scripts than shortlisted stories). Feeds can be RSS 2.0 or Atom. Dates without a time zone are read as UTC. One broken or unreachable feed is skipped and counted, and the run stops without writing anything only if every feed fails.

Exit codes: `0` ran fine, `1` every feed failed, `2` config missing, unreadable or invalid.

For live feeds, put real URLs in `config.json` and drop `--offline`. Set `OPENAI_API_KEY` (see `.env.example`; load it with `set -a; source .env; set +a`) to get the ranked picks and scripts in the output; without it the script still fetches, dedupes and ranks, and prints the exact prompt it would send. Rate limits, server errors and timeouts are retried up to 3 times with a growing wait; if a category still fails, the run carries on and writes the shortlist without scripts for it.

The Python version does fuzzy duplicate matching (word overlap between headlines), and scores each story on how many feeds carry it, how fresh it is, and whether it matches a pinned topic (for example a topic that already performs well on your channel).

## Sample output

- `samples/sample-run.md`: real output of `newslist.py` on the sample feeds (the headlines in `samples/feeds/` are fictional test data). 17 feed items became 13 unique stories across 3 active categories.
- `samples/example-doc-output.md`: what one run looks like in the Google Doc.

## What a full build would add

- YouTube trending (YouTube Data API, News & Politics) as an extra source next to RSS
- YouTube Analytics check, so topics that already do well on the channel stay pinned
- A short walkthrough video for running it day to day

## Layout

```
make/      Make.com blueprint + Feeds sheet template
python/    newslist.py, config.json, tests/
samples/   sample feeds, sample run, example Google Doc output
```

## License

MIT
