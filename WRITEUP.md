# Writeup

## Matching approach

I anchor on the street address, because a rebrand or sale changes the name and leaves the
building where it is. Each website location is scored against every CRM facility account:
address 45, zip 15, city/state 10, name similarity on distinctive words up to 30, phone 10,
website administrator found among the account's CRM contacts 10, with penalties for a
conflicting street or care type. A name match with no geographic agreement can never count.
70+ is a match; 45 to 69 is proposed but flagged low confidence.

Judgment calls:

- **Billing SOP, both directions.** Marietta and Tiffin were under Cedar Trail with revenue
  and outstanding AR, so the old accounts were left untouched: a new account was created
  under Bellhaven and `chow_current_account` set on the old one. Lima and Findlay had revenue
  but no AR, so they were re-parented directly. Sandusky is the reverse: off Bellhaven's
  website, Millstone already has an account at the same address, and the Bellhaven record has
  a billing hold, so it only got `chow_current_account` pointing at the Millstone account. The
  SOP is checked when a proposal is created and again on live data at approval.
- **Duplicates.** Monroe, Kettering, Port Clinton, Erie and Owosso had two or three accounts
  at one address. The survivor is the copy under Bellhaven, then the one with revenue
  history, then the best match. Kettering had three copies, none under Bellhaven and nothing
  to separate them, so I kept the parentless one and marked the other two as duplicates.
- **Look-alikes not matched.** "Amberly Manor" exists in the CRM in Colorado Springs, and
  "Union Square Senior Living" is in New Albany on a different street with a different
  administrator. Both website locations got new accounts.
- **PO box.** Ashtabula's billing address is a PO box. It matched on name, city, zip, phone
  and administrator, and the billing address was left alone.
- **Off the website.** Alliance and Coldwater have no successor account, so they were set to
  Needs Review with a note instead of Inactive.
- **Scraper.** The home page links Bellhaven Meadows of Findlay, which the paginated
  directory does not list (35 locations vs "34 communities listed"), so the crawler reads both.

## Results

35 locations scraped. 17 matched with no change needed. 28 proposals: I approved 27 (7 field
fixes, 4 re-parents, 2 change-of-ownership splits, 1 prior-owner link, 7 duplicates, 4 new
accounts, 2 off-website flags) and rejected 1 (a rename that only added "The" and a hyphen).
Every write was read back from the CRM: 110 of 110 field checks matched. A final pipeline
run proposed nothing new.

## Re-runs

Each proposal has a fingerprint of what it would change. Approved and rejected fingerprints
are never proposed again; rejections are also stored per field. Every write re-reads the
account first and refuses if the CRM no longer matches the proposal.

## How I used AI tools

I built this by directing Claude. I gave it the brief; it mapped the site and API and wrote
the scraper, matcher, review app and an offline mock CRM for testing. Its workspace could not
reach the sandbox, so I ran a read-only dump on my machine and it tuned the matching against
my real data. I had it mock up the review screen before building it, then asked for three
additions: choosing the survivor in a duplicate set, reading every write back from the CRM,
and a confirmation before any write. I had it explain the billing SOP cases until I could
work them myself, then reviewed the queue with its reasoning for each group and made the
approve and reject decisions in the app.

## What I'd build next

- Shared database instead of local SQLite, so the scheduled job and several reviewers use one queue.
- A digest after each run: new proposals, low-confidence matches, scrape warnings.
- More evidence for ownership: CMS provider numbers and state licence lookups.
- Track the new owner for off-website accounts so they can be re-parented, not just flagged.
