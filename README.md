# bellhaven-sync

Keeps the CRM's picture of Bellhaven Senior Living in step with Bellhaven's public website.
A daily pipeline scrapes every location, matches it to CRM accounts, and queues proposed
fixes. A reviewer approves or rejects each one in a small local web app. **Only an approval
writes to the CRM.**

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # paste your CRM token into BELLHAVEN_CRM_TOKEN

python -m bellhaven.pipeline  # scrape + match + queue proposals (never writes to the CRM)
python -m bellhaven.app       # review at http://127.0.0.1:5057
```

In the review app the queue is on the left (billing SOP cases first) and one proposal is open on
the right: what approving will send to the CRM, why, and a website-vs-CRM evidence table.
Keys: `J`/`K` move through the queue, `A` approves, `R` rejects (ignored while typing in a field).

- **Approve asks first.** It opens a confirmation that says how many changes will be sent; nothing
  is written until you confirm.
- **Every write is read back.** After writing, the app re-reads each account it touched and shows
  intended vs actual per field on the approved proposal. For the billing SOP cases it also checks
  that every other field on the old account is unchanged.
- **Duplicate sets show every copy.** "Accounts at this address" lists all CRM accounts for the
  facility with parent, billing and contacts. "Keep this one" changes which copy survives and
  regenerates the proposals without writing anything.
- Set `CRM_BROWSER_ACCOUNT_URL` in `.env` (with `{id}` where the account id goes) to get
  "Open in CRM" links next to every account.

Other commands:

```bash
python -m bellhaven.pipeline --probe   # show what the site and API return, change nothing
python -m bellhaven.pipeline --dump    # save site + CRM data to state/dump.json for debugging
python tests/demo.py                   # whole thing against a built-in fake site + CRM (no token needed)
python tests/test_e2e.py               # end-to-end test against the same fake
```

## How it works

```
scraper.py   website  -> locations (name, address, city, state, zip, phone, care offerings)
crm.py       CRM API  -> accounts + contacts          (the only module that talks to the API)
matcher.py   locations x accounts -> proposals        (pure function, no I/O, easy to test)
store.py     SQLite: proposals, decisions, run history, audit log of every write
apply.py     one approved proposal -> CRM writes      (re-reads the account first)
app.py       review UI routes: queue, approve, reject, runs
views.py     shapes a proposal for the screen (evidence table, "what approving writes")
pipeline.py  the daily job: scrape -> match -> queue
```

### Scraping

The crawler starts from the home page and the `/communities` directory, follows pagination,
and collects every `/communities/<slug>` link, then opens each detail page for the address.
It crawls the home page deliberately: a community can be linked there and be missing from
the paginated directory. It also compares what it found with the "N communities listed"
count on the page and warns on a mismatch. A scrape that returns zero locations aborts the
run, so a site outage can never flag every account as "off the website".

### Matching

Each location/account pair gets a score. The street address is the anchor (45 points),
because a rebrand changes the name and not the building. Zip (15), city and state (10), name
similarity on the distinctive words (up to 30; brand and generic words such as "Bellhaven",
"Harborview", "of", "Rehabilitation" are ignored), phone (10) and a website administrator
who is also a CRM contact on the account (10) add to it. A conflicting street costs 15 and a
conflicting care type 10. The same name with no geographic agreement can never match.
70+ is a match; 45 to 69 is still proposed but flagged low confidence. The weights and
thresholds are constants at the top of `matcher.py`.

Each account is assigned to its best location only, then each location is classified:

| Outcome | When | Write on approval |
|---|---|---|
| matched | account agrees with the website | none, no proposal |
| `update` | right account, stale name/address/zip/status | PATCH those fields |
| `reparent` | wrong parent, SOP allows a direct move | PATCH `parent_id` (+ field fixes) |
| `chow` | wrong parent, revenue history AND outstanding AR > 0 | old account untouched; POST new account under Bellhaven; PATCH `chow_current_account` on the old one |
| `duplicate` | another account for the same facility | `duplicate_of_account` = survivor, `status` = Inactive, note |
| `create` | no account for a website location | POST new account under Bellhaven |

Then every Active account under Bellhaven that matched no location:

| Outcome | When | Write on approval |
|---|---|---|
| `chow_link` | another operator's account exists at the same address, and this one has a billing hold | PATCH `chow_current_account` only |
| `off_website` | no sign of a successor | `status` = Needs Review, note |

Choices worth knowing about:

- **The SOP is checked twice**: when the proposal is generated and again against live data
  at the moment of approval. If the billing fields changed in between, nothing is written.
- **The SOP runs in both directions.** A facility Bellhaven bought with a billing hold gets a
  new account (`chow`). A facility Bellhaven sold with a billing hold stays exactly as it is
  and points at the buyer's existing account (`chow_link`).
- **Survivor of a duplicate set**: the copy already under Bellhaven, then the one with
  revenue history, then Active, then the best match (phone and contacts break ties). If
  nothing separates them the lowest account id survives, the proposal says so, and the reviewer
  can pick a different survivor in the app.
- **Look-alikes are not matches.** The same name in another state, or a similar name on a
  different street in the same town with a different administrator, leads to a new account,
  and the look-alike is listed in the evidence so the reviewer can overrule.
- **A PO box is a billing address, not a wrong address.** It neither helps nor hurts the
  match and is never overwritten with the street address.
- **Off-website accounts get Needs Review, not Inactive.** The website tells us Bellhaven no
  longer lists it. It does not tell us whether it was sold or closed, so a human should decide.
- **Accounts under other parents that are not on the site are never touched.**
- **Phone numbers are evidence only.** Many clean matches have a different phone in the CRM,
  so the pipeline never proposes phone changes.

### Safe re-runs

Every proposal has a fingerprint built from what it would change (kind + target + new
values), not from when it was generated. On each run:

- fingerprint already **applied or rejected**: skipped, never proposed again
- still **pending**: evidence refreshed, stays in the queue (no duplicates)
- pending but **no longer produced**: marked superseded (the CRM or site moved on)

Rejections are also remembered at the field level, and "these are not the same facility"
is remembered per location/account pair, so a rejected change cannot come back bundled
inside a slightly different proposal. Applied changes do not come back because the CRM now
agrees with the website.

Every write re-reads the account and compares it with the "before" values in the proposal.
If they differ, the write is refused and the proposal is marked failed for the next run.
Every request sent to the CRM is in the audit log (Runs & audit log tab).

## Running daily

`crontab.example` has the entry; it calls `scripts/run_daily.sh`, which takes a lock, runs
the pipeline and appends to `state/pipeline.log`. The job only queues proposals, so it is
safe unattended. State lives in `state/bellhaven.db` next to the review app. To run the job
somewhere else (for example GitHub Actions), move that state to a shared database first so
the job and the reviewers see the same decisions.
