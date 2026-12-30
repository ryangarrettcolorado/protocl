# Protocōl

**Protocōl puts your lab results, sleep, training and body scans in one place, then explains what changed in plain language.**

Health data usually sits in separate apps, and none of them can see the others. I built Protocōl to bring it together. It is a working Python app, with Google sign-in and separate health data for each user. You can run it on sample data without any accounts or keys.

The main design choice is where AI fits. **For core lab markers, fixed rules work out the facts and the language model only puts them into words.** A health app should not guess at a number.

## What it does

- **One timeline.** Lab results, workouts, body scans, routines and notes share one view, so you can see what changed around the same time. Wearables, sleep and glucose have their own pages.
- **Plain explanations.** Charts can carry an "Explain this chart" panel: what the chart means, what your data shows, and a box for your own question.
- **A sleep score you can check.** The score is a weighted blend of duration, stages, heart rate variability and consistency, and the app shows the formula.
- **Biological age.** Calculated with the published [PhenoAge method (Levine, 2018)](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC5940111/), with a breakdown of what moves the result.
- **Alerts.** Rules flag results outside a range, data that has gone stale and lab work that is due.
- **Personal experiments.** Set up a one-person trial, then compare before and after.
- **A summary for your doctor.** A structured report you can export as a PDF.

## How an explanation gets made

```mermaid
flowchart LR
    A[Lab results] --> B[Rules engine]
    B --> C["Facts: status, range,<br/>trend, speed of change"]
    C --> D[Remove personal details]
    D --> E{Name or email<br/>still there?}
    E -- yes --> F[Stop. Nothing is sent]
    E -- no --> G[Small model<br/>writes the wording]
    G --> H[Explanation with<br/>a disclaimer]
```

There are three levels, and each one gives the model a little more room:

| Level | What you get | Who works out the facts | Model |
|---|---|---|---|
| 1 | What this marker means and where you stand | Fixed rules for 14 core lab markers, fixed text for other charts | Small (`gpt-4o-mini`) |
| 2 | What this chart shows about your data | The model, using only that chart's data | Small (`gpt-4o-mini`) |
| 3 | An answer to your own question | The model, using only that chart's data | Large (`gpt-4o`) |

With no API key, level 1 still works. The app writes the sentence directly from the rules.

## Design choices

**Rules before the model.** The same lab result should give the same answer every time, and a rule can be tested. The cost is coverage: each marker needs its own rule, so I started with 14.

**Send the model as little as possible.** A chart explanation sends that chart's data and nothing else from the profile. Names, emails and IDs are removed first, and a second check blocks the request if one gets through. Automated tests cover both steps.

**Use the small model by default.** The large model answers open questions only. Explanations are cached, each user has a daily limit, and the whole app has one too. An admin page shows what the calls cost.

**Make privacy part of the structure.** The storage layer takes the user from the signed-in session, not from the page, and it rejects file names that point outside that user's folder. I can view someone else's dashboard only if they agree, and only to read it.

**Don't show empty charts.** On the home and lab pages, a new user sees what to add next. Charts appear once there is data to draw.

**Check the first one by hand.** The first weekly email is saved as a draft for review before any go out.

**Rank feedback without a model.** The feedback box asks three short questions. A small text-ranking script then surfaces the words that stand out in negative comments, which is enough for a small group and costs nothing to run.

The longer reasoning, including what I chose not to build, is in [DECISIONS.md](DECISIONS.md).

## Run it on sample data

You need Python 3.11.

```bash
git clone https://github.com/ryangarrettcolorado/protocl.git
cd protocl
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
PROTOCL_DEMO=1 streamlit run protocl/app.py
```

Then open <http://localhost:8501>. Demo mode skips sign-in and loads made-up data from `protocl/data/samples/`.

To turn on the written explanations, copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and add an OpenAI key. The same file has the settings for Google sign-in and for a private data repository.

Run the tests with `pytest`. There are about 300, covering the rules, sleep scoring, storage, privacy checks, file imports and connectors.

## How the code is organized

| Path | What it holds |
|---|---|
| `protocl/app.py` | Starts the app: data, sign-in, navigation |
| `protocl/pages/` | One file for each page |
| `protocl/explainers/` | Rules engine, model calls, caching and limits |
| `protocl/storage.py`, `protocl/auth.py` | User separation, sign-in and access |
| `protocl/modules/` | Scoring, alerts, imports, charts and connectors |
| `config/biomarker_catalog.yaml` | 118 lab markers. Adding one is a settings change, not a code change |
| `scripts/` | Daily sync and scheduled jobs |
| `tests/` | Automated tests |

**Built with:** Python, Streamlit, pandas, Plotly, the OpenAI API and GitHub Actions. Real data stays in a separate private repository, and this one holds code and sample data.

I built Protocōl with AI coding agents, mainly Claude.

## Where it stands

Protocōl is a personal project, set up as an invite-only beta for a handful of people. Some limits today:

- The personal-details check covers chart explanations. The weekly briefing, the doctor summary and photo imports call the model by a separate path that doesn't have it yet.
- There is no scored test set for the model's wording. It comes before any wider use of AI in the app.
- Apple Health data syncs through a GitHub Actions job, and Strava workouts import from a saved file. The Oura, WHOOP and Google Health connectors are written and tested, and are off by default.
- Health data is separate for each user, but app settings and some alert history are not yet.
- Data is stored in simple files, which suits a small group and not a large one.

## Not medical advice

Protocōl is for learning and for better conversations with your doctor. Its target ranges can be tighter than standard lab ranges, and it does not diagnose or treat anything.
