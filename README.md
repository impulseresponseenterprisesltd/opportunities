# Opportunities

A web page of current remote jobs, UN jobs, grants, project funding, research
funding, conference funding, internships, consultancies and calls for papers.
Every listing links to its original post.

**How it works:** twice a day, GitHub runs `collector/collect.py`. It reads the
sources, removes duplicates and expired listings, and saves
`site/data/opportunities.json`. The page in `site/` reads that file.

## Put it online

You need a free GitHub account.

1. On GitHub, create a new **public** repository called `opportunities`. Leave it
   empty (no README). Public matters: on the free plan, GitHub Pages only works
   for public repositories, and scheduled runs are free there.
2. In a terminal in this folder, run these one at a time, with your own user name:

   ```powershell
   git init -b main
   git add .
   git commit -m "Opportunities website"
   git remote add origin https://github.com/YOUR-NAME/opportunities.git
   git push -u origin main
   ```

   Commits show the name and email set in Git. To keep your email private, turn on
   **Keep my email addresses private** in GitHub's email settings and first run
   `git config user.email` with the `noreply` address it shows you.
3. In the repository, open **Settings > Pages** and set **Source** to
   **GitHub Actions**, not "Deploy from a branch". (The branch option shows this
   README in place of the website.)
4. Open **Actions > Update listings and publish > Run workflow**. (The run started
   by your first push fails if Pages was not switched on yet. That is fine.)
5. After a few minutes the site is at `https://YOUR-NAME.github.io/opportunities/`.

## Put it in your Google Site

1. Open your site in Google Sites on a computer.
2. Best choice: in **Pages**, hover over **+** and choose **Full page embed**. Give
   the page a name, choose **Add embed**, and paste the address from step 5 above.
   The listings then fill the page, with no box inside a page.
3. Or, to put it on an existing page: **Insert > Embed > By URL**, paste the
   address, and drag the box to full width and as tall as you can.
4. Check **Preview** at phone size, then **Publish**.

The embed cannot grow with its content, so the list scrolls inside its box.
Links open in a new tab. The big heading hides itself inside another site.

**One category per page:** add it to the address, for example
`https://YOUR-NAME.github.io/opportunities/?category=grants`. The names are
`remote_jobs`, `un_jobs`, `grants`, `project_funding`, `research_funding`,
`conference_funding`, `internships`, `consultancies` and `calls_for_papers`.

## Keep it running

- GitHub switches off schedules in public repositories after 60 days without
  activity. The saved data normally counts as activity. If updates stop, open
  **Actions**, choose the workflow and click **Enable workflow**.
- Scheduled runs can start late when GitHub is busy.
- The bottom of the page shows any source that could not be reached. Its earlier
  listings stay until they expire.

## Run it on your computer

```powershell
pip install -r requirements.txt
python collector/collect.py
python -m http.server 8000
```

Then open <http://localhost:8000/site/>. For the embed test, open
<http://localhost:8000/tests/embed.html>. Tests: `python -m unittest discover tests`.

To add a source, write a function in `collector/sources.py` and add it to
`SOURCES` at the bottom of that file.

## Sources

| Source | Used for | Access |
|---|---|---|
| UN Careers | UN jobs, internships, consultancies | Official RSS feed |
| Grants.gov | US federal grants, research and conference grants | Official API |
| EU Funding & Tenders | Project and research funding | Official daily data file |
| UKRI | UK research and innovation funding | RSS, plus each call's page for its closing date |
| Remote OK, Jobicy, Himalayas, Arbeitnow | Remote jobs | Public APIs, credit and link required |
| We Work Remotely | Remote jobs | Public RSS feed |
| Opportunity Desk, Opportunities For Africans, Opportunities for Youth, Opportunities Circle | Conference funding, grants, internships, fellowships | RSS feeds |
| CCF Deadlines, confs.tech | Computer science and tech calls for papers | Open data, MIT licence |
| WikiCFP | Calls for papers in all fields | RSS at its requested pace, CC BY-SA 3.0 |

The collector reads each site's `robots.txt` on every run and skips anything it
disallows. It waits between requests and identifies itself with a generic bot name.

**Left out on purpose**

| Source | Why |
|---|---|
| ReliefWeb | `robots.txt` disallows its RSS feeds, and its API needs a free approved app name. The best one to add: ask at <https://apidoc.reliefweb.int/#appname> |
| UNjobs.org, UNDP jobs site | `robots.txt` disallows all unlisted bots |
| Remotive | `robots.txt` disallows `/api/` |
| fundsforNGOs, NIH Guide | Block automated visitors. NIH grants arrive through Grants.gov |
| SimplifyJobs internship list, Hugging Face AI deadlines | No licence found that allows reuse |
| LinkedIn, Indeed, Devex and similar | Not checked in detail: accounts or paid access, and terms that restrict copying |

**Before using this commercially,** check the terms again. UKRI content is
licensed for non-commercial use, and GitHub Pages is not meant for running an
online business.

## Credits

The idea of using CCF Deadlines, confs.tech and Grants.gov came from
[OpportunityBox](https://github.com/smAsifHossain/opportunitybox) (MIT). No code
was copied from it.
