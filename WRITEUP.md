# Writeup (draft, finish after the real run)

> Elijah: the bracketed parts need your real numbers and your own account of how you
> worked. Trim to about half a page before pasting into the form.

## Matching approach

I anchor on the street address, because a rebrand or sale changes the name and leaves the
building where it is. Each website location is scored against every CRM facility account:
address 45, zip 15, city/state 10, name similarity on distinctive words up to 30, phone 10,
website administrator found among the account's CRM contacts 10, with penalties for a
conflicting street or care type. A name match with no geographic agreement can never count.
70+ is a match, 45 to 69 is proposed but flagged low confidence.

Judgment calls:

- **Billing SOP, both directions.** A wrong-parent account with revenue history and
  outstanding AR > 0 is never touched: the tool creates a new account under Bellhaven and
  sets `chow_current_account` on the old one (Marietta, Tiffin). Revenue with zero AR is
  re-parented directly (Lima, Findlay). Bellhaven of Sandusky is the reverse case: it is off
  the website, Millstone has an account at the same address, and it has a billing hold, so
  it stays as is and only gets `chow_current_account` pointing at the Millstone account.
  The check runs at proposal time and again on live data at approval.
- **Duplicates.** Several facilities have two or three accounts at one address under old
  brands or old parents (Monroe, Kettering, Port Clinton, Erie, Owosso). The survivor is the
  copy under Bellhaven, then the one with revenue history, then the best match. Losers get
  `duplicate_of_account` and status Inactive. Kettering had three copies and none under
  Bellhaven with nothing to separate them, so I [kept ... because ...].
- **Look-alikes I did not match.** "Amberly Manor" exists in the CRM in Colorado Springs
  and "Union Square Senior Living" is in New Albany on a different street with a different
  administrator. Both website locations got new accounts instead.
- **PO box.** Bellhaven of Ashtabula has a PO box as its billing address. I matched it on
  name, city, zip, phone and administrator and left the billing address alone.
- **Off the website.** Alliance and Coldwater have no successor account, so I set Needs
  Review with a note instead of Inactive. The site says Bellhaven no longer lists them, not
  who owns them now.
- **Scraper.** The home page links Bellhaven Meadows of Findlay, which the paginated
  directory does not list (35 locations vs "34 communities listed"), so the crawler collects
  links from both.

Results on my CRM copy: 35 locations scraped. 17 confident matches needed no change. The
pipeline proposed 8 field fixes, 4 re-parents, 2 change-of-ownership splits, 1 prior-owner
link, 7 duplicates, 4 new accounts and 2 off-website flags. [I approved N and rejected N,
because ...].

## Re-runs

Each proposal has a fingerprint of what it would change. Applied and rejected fingerprints
are never proposed again; pending ones are refreshed in place. Rejections are also stored
per field and per location/account pair. Every write re-reads the account first and refuses
if the CRM no longer matches the proposal.

## How I used AI tools

[Your own account. What actually happened here: Claude did the site and API recon, wrote
the scraper, matcher, review app and an offline mock for testing, from the brief. Say what
you directed, what you checked by hand (for example spot-checking proposals against the CRM
browser, the SOP cases, the re-run), and what you changed or overruled.]

## What I'd build next

- Move state from SQLite to the team's database so the scheduled job and several reviewers
  share one queue, then run the job from CI.
- Slack or email digest after each run: new proposals, anything low confidence, scrape
  warnings such as a location count that dropped.
- Use more evidence for hard cases: CMS provider numbers / state licence lookups for
  ownership, and website history to tell "sold" from "closed".
- Bulk approve for high-confidence field fixes, with the SOP cases always reviewed one by one.
- Track who the new owner is for off-website accounts so they can be re-parented, not just flagged.
