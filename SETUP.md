# Lab Literature ‚Äî setup guide

This builds a small website that collects recent papers, clinical trials, deals
and podcast episodes for you, and refreshes itself twice a day. Everything runs
on free GitHub features. No API keys, no servers, nothing to install on your
computer.

Everything below happens in your web browser on github.com. You never need to
use git on your own machine.

Set aside about 20 minutes. Step 5 involves a fair amount of copy-and-paste.

---

## Step 1 ‚Äî Back up your old app (2 minutes)

Your old Streamlit repository is not touched by any of this, but tagging it
gives you a labelled snapshot you can always come back to.

1. Go to your **old** repository on github.com.
2. On the right-hand side, click **Releases**. (If you have never made one, the
   link says **Create a new release**.)
3. Click **Draft a new release**.
4. Click **Choose a tag**, type `v1-original`, then click
   **Create new tag: v1-original on publish**.
5. In **Release title**, type `Original Streamlit app`.
6. Click **Publish release**.

That snapshot now lives at the top of the Releases page of the old repo, forever.

---

## Step 2 ‚Äî Create the new repository (2 minutes)

1. Go to https://github.com/new
2. **Repository name**: `lab-literature`
3. Choose **Public**. (Public is required for free GitHub Pages and free
   Actions minutes.)
4. Leave **Add a README file** unticked and leave the other options alone.
5. Click **Create repository**.

You will land on a mostly empty page with setup instructions. Ignore those ‚Äî
use the steps below instead.

---

## Step 3 ‚Äî Turn on GitHub Pages (1 minute)

Do this **before** running the workflow, otherwise the first run fails at the
very last step.

1. In your new repository, click the **Settings** tab (top right).
2. In the left sidebar, click **Pages**.
3. Under **Build and deployment** ‚Üí **Source**, open the dropdown and choose
   **GitHub Actions**.

There is nothing to save ‚Äî the choice applies immediately. Ignore any message
saying the site is not published yet.

---

## Step 4 ‚Äî How to add a file (read this once)

You will do this four times, once per file. The pattern is always the same:

1. Click the **Code** tab of the repository to get back to the file list.
2. Click **Add file** (near the top right) ‚Üí **Create new file**.
3. In the filename box at the top, type the path exactly as given below.
   **Typing a `/` creates a folder** ‚Äî that is how the `.github/workflows/`
   folder gets made, and it is the only way to create folders in the browser.
4. Paste the file's contents into the big editor box.
5. Click the green **Commit changes...** button, then **Commit changes** in the
   dialog that appears.

> **Careful with the editor.** Paste into the box as-is. Do not let your editor
> reformat anything. The workflow file in particular is indentation-sensitive:
> if the spacing changes, it stops working.

---

## Step 5 ‚Äî Add the four files

Add them in this order. The exact contents were given to you alongside this
guide.

| # | Type this as the filename                | What it is                                   |
|---|------------------------------------------|----------------------------------------------|
| 1 | `fetch_data.py`                          | Collects the data                             |
| 2 | `docs/index.html`                        | The website itself                            |
| 3 | `.github/workflows/update-data.yml`      | The twice-a-day schedule                      |
| 4 | `SETUP.md`                               | This guide, so it stays with the project      |

Notes:

- For file 2, typing `docs/index.html` creates the `docs` folder automatically.
- For file 3, type `.github/workflows/update-data.yml` in one go ‚Äî including
  the leading dot. GitHub creates both folders as you type the slashes.
- File 4 is optional but worth having.

After the third file is committed, GitHub will automatically start a workflow
run. It will fail at the deploy step if you skipped Step 3 ‚Äî that is fine, Step
6 runs it again properly.

---

## Step 6 ‚Äî Run it once (6 minutes, mostly waiting)

1. Click the **Actions** tab.
2. If you see a banner asking you to enable workflows, click the green button
   to enable them.
3. In the left sidebar, click **Update data and deploy**.
4. On the right, click the **Run workflow** dropdown ‚Üí green **Run workflow**
   button.
5. Wait a few seconds, then refresh the page. A run appears with a yellow dot.
6. Click into it to watch. The whole thing takes about 6 minutes ‚Äî most of it
   is the fetcher politely waiting between requests to free APIs.

When both jobs show a green tick, you are done.

---

## Step 7 ‚Äî Open your site

    https://<your-username>.github.io/lab-literature/

Replace `<your-username>` with your GitHub username. The exact link is also
shown in **Settings ‚Üí Pages** once the first deployment finishes.

Bookmark it. The first load pulls about 2‚Äì3 MB of data (full abstracts, another
~3 MB, load quietly in the background); after that your browser caches it.

### What you are looking at

- **This Week** ‚Äî the week's headline numbers (with week-on-week change) in the
  banner, then "made by" and when the data was last updated. Below that:
  - your two featured topics, each with its three best papers; click **TLDR**
    or **Key finding** beside a paper to open its summary;
  - two short lists: trials on the move and the latest deals.
  - **From the top journals**: the week's best-matching papers from Nature,
    Cell, Science and NEJM/Lancet/JAMA, one from each family first.

  Each topic keeps one colour everywhere on the site (AAV blue, Genetic
  Circuits orange, and so on), so you can tell topics apart at a glance.
- **Literature** ‚Äî the main event. Top-tier journals get a quiet colour on the
  card edge and journal name: green for Nature, red for Cell, blue for
  Science, indigo for NEJM, Lancet and JAMA (key in the banner). The banner at the top shows the selected
  topic's numbers, an 8-week trend and the journals it draws most from (click
  one to filter). Filters cover lookback window, preprints vs
  peer-reviewed, journal, top journals only, open access only, hide reviews and
  unread only, plus free-text search (titles, abstracts, authors) and sorting.
  Each card shows *why* it matched (the keywords it hit), its key finding, the
  full abstract on demand, a Full text link for open-access papers, Cite
  (copies a citation) and Mark read. Papers that arrived since your last visit
  get a small pink dot, and **Show only the N new** (above the list) narrows
  the list to just those, for a quick daily scan.
- **Trials** ‚Äî ClinicalTrials.gov studies in your modalities, one row each.
  - Every row shows its **indication** (pink, e.g. HCC), its **target** (blue,
    e.g. IL-12 or CD19) or modality when no target is named (grey, e.g. CAR-T),
    and the **lead drug**. Indications use the registry's standard MeSH terms,
    and the lead drug uses its intervention types (gene, biological, drug), so
    they are reliable for most trials. Targets are still read from the text,
    so treat them as a good guess.
  - The **Indication** and **Target or modality** drop-downs filter by them,
    grouped by area, with counts. Clicking a chip on any row does the same.
  - The **phase chart** and the **Top indications** chart double as filters:
    click a bar to filter, and click it again to clear.
  - **Click a row** for the summary, indication, target, lead drug, conditions,
    interventions, countries and start date.
  - Tabs across the top pick a topic or your ‚òÖ Watchlist.
- **Companies** ‚Äî found automatically from trial sponsors, company addresses on
  papers and companies named in deals.
  - A row of **modality chips** under the search box shows how many companies
    work in each area. Click one to filter the whole page; click it again, or
    **All**, to clear it.
  - Your eight **watchlist** companies sit near the top in one table, most
    recent signal first: modalities, lead program (phase, drug, indication and
    target), latest headline, and counts of trials, papers and news. They get
    their own trial and news searches, so they show activity even outside your
    topic queries.
  - **Landscape**: Most signals and Furthest along rank companies by activity
    and by phase.
  - Everyone else is in a table you can sort by clicking a column heading.
  - **Click any company** to open its own page: a pipeline chart (one bar per
    program, Phase 1 to 4), then its trials, news and deals, and papers.
- **Deals & News** ‚Äî trade press plus Google News, with company, deal type, round
  and dollar amount parsed out of the headline.
  - One **time window** (7, 14, 30 or 60 days, top right) drives the whole
    page: the totals, **Biggest moves**, the largest rounds and the stories.
    The monthly financing chart always shows the last 12 months.
  - Stories are grouped by day and colour-coded by deal type: green for
    financing, violet for M&A, blue for partnerships.
  - Amounts for partnerships, acquisitions and anything "up to" are marked
    **headline value**: they usually include milestones that may never be
    paid. Only plain financing rounds are marked **raised**.
  - It opens on **For you**, a short briefing in three lanes: deals, news per
    watchlist company, and stories grouped by literature topic. The other tabs
    (**Everything**, deal types, Watchlist) list stories by day.
  - Ticker pages, quote widgets and filing stubs ("Stock Price, News & Quote",
    "Form 8K ... By Investing.com") are dropped.
- **Podcasts** ‚Äî recent episodes from 32 biotech, gene and cell therapy,
  science, clinical and startup shows, with show artwork. Tap a show to
  filter. Add or remove shows in the `PODCASTS` list in `fetch_data.py`.
- **Saved** ‚Äî anything you star, kept in your browser, with JSON export/import.
- **Status** ‚Äî every single source and whether it worked on the last run.

**Keyboard shortcuts** (press `?` on the site): `‚åòK` / `Ctrl+K` searches
everything, `/` searches the current page, `j`/`k` move between papers, `o`
opens, `e` expands the abstract, `s` saves, `x` marks read, `1`‚Äì`8` jump
between sections.

Read/unread marks, saved items and your filter choices live in your browser
only ‚Äî nothing is sent anywhere.

---

## Day-to-day use

**It refreshes itself** at about 10:17 and 22:17 UTC every day. You do not have
to do anything.

**To refresh it right now**: Actions tab ‚Üí **Update data and deploy** ‚Üí **Run
workflow** ‚Üí **Run workflow**. Give it about six minutes.

**If a source breaks**, the run keeps going and reuses that source's previous
results, then lists the failure on the Status page. A single broken feed never
blanks out the site.

**The data is not stored in the repository.** Each run downloads the data the
live site is currently serving, adds what is new, and publishes the result. The
repository stays small instead of growing by a few megabytes every run.

**The schedule stays alive** on its own. GitHub switches off scheduled
workflows in repositories with no commits for 60 days, so if nothing has been
committed for 45 days the workflow adds one empty commit (about eight a year).

---

## Changing what it tracks

Everything configurable sits near the top of `fetch_data.py` (above the line
`# HTTP + status plumbing`, roughly the first 430 lines), in plain lists you can edit directly on github.com (open the
file, click the pencil icon, edit, commit):

- `TOPICS` ‚Äî the eight subject areas, their search queries and their scoring
  keywords. The `kw` numbers are weights: a hit in the title counts triple.
- `JOURNAL_FEEDS`, `NEWS_FEEDS`, `PODCASTS` ‚Äî the feed lists. Adding a line is
  safe; if a feed breaks, it is reported on the Status page and skipped.
- `TRIAL_QUERIES` ‚Äî ClinicalTrials.gov search terms.
- `WATCHLIST` ‚Äî the pinned companies. If a company is registered or reported
  under another name, add it to `WATCHLIST_ALIASES` (for example ArsenalBio is
  "Arsenal Biosciences" on ClinicalTrials.gov).
- `WINDOW_DAYS` ‚Äî how much history to keep (60 days by default).
- `MAX_ITEMS_PER_TOPIC` ‚Äî the broad topics keep their top-ranked papers only
  (350 each). Featured topics keep everything. The Literature page says when a
  topic is showing a top-ranked subset.

Two settings live in `docs/index.html` instead, in the `CONFIG` block near the
top of the script: `creator` is the name in the "made by" badge (set it to `""`
to hide it ‚Äî the site is public, so it is visible to anyone with the link), and
`refreshUtc` must match the two `cron` times if you change the schedule.

After committing an edit, run the workflow to see the effect.

### Optional: faster, richer data

Neither is required and the site works fine without them. If you want them, go
to **Settings ‚Üí Secrets and variables ‚Üí Actions ‚Üí New repository secret**:

- `NCBI_API_KEY` ‚Äî a free key from your NCBI account; raises the PubMed rate
  limit.
- `S2_API_KEY` ‚Äî a free Semantic Scholar key; gets more of the one-line paper
  summaries.

---

## If something goes wrong

**The site shows "data files missing".** The fetcher has not run yet. Do Step 6.

**The workflow run has a red X.**
Click the run, then the failed job, to see which step failed.
- Failing at *Deploy to GitHub Pages* almost always means Step 3 was skipped.
  Set the Pages source to **GitHub Actions**, then run the workflow again.
- Failing at *Add an empty commit* (the small **keepalive** job) means the
  workflow cannot write to the repository: **Settings ‚Üí Actions ‚Üí General ‚Üí
  Workflow permissions** ‚Üí choose **Read and write permissions** ‚Üí **Save**.
  This only matters once every 45 days; the site keeps updating meanwhile.
- Failing at *Fetch fresh data* means every major source was unreachable at
  once, which is rare. Just run it again.

**The site loads but a section is empty.** Open the **Status** page. It names
every source, how many items it returned, and the error for any that failed.

**Nothing has updated for days.** Check the Actions tab for red runs. If the
schedule was disabled for inactivity, GitHub shows a banner with a button to
re-enable it.

---

## How to undo any of this

- **Undo one change**: on the repository's **Code** tab, click the clock icon
  (commit history), find the commit, and use the **Revert** option ‚Äî or just
  edit the file back.
- **Undo everything**: delete the `lab-literature` repository
  (**Settings ‚Üí General ‚Üí** scroll to the bottom **‚Üí Delete this repository**).
- **Go back to the old app**: your old repository was never modified. It is
  still there, still deployable, and `v1-original` from Step 1 marks exactly
  what it looked like today.

---

## What this costs

Nothing. Public repositories get unlimited GitHub Actions minutes and free
GitHub Pages hosting. Every data source used ‚Äî Europe PMC, PubMed,
bioRxiv/medRxiv, ClinicalTrials.gov, Semantic Scholar, publisher RSS feeds,
Google News RSS and public podcast feeds ‚Äî is free and needs no account.
