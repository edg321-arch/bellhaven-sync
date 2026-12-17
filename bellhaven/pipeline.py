"""Daily pipeline: scrape -> read CRM -> match -> queue proposals for review.

    python -m bellhaven.pipeline            # normal run
    python -m bellhaven.pipeline --probe    # print what the site and API look like, change nothing
    python -m bellhaven.pipeline --dump     # save site + CRM data to state/dump.json, change nothing

This never writes to the CRM. Writes only happen from the review app on approval.
"""
import argparse
import json
import sys

from . import matcher, scraper, store
from .crm import CRM


def probe():
    locations, warnings = scraper.scrape()
    print(f"website: {len(locations)} locations")
    for w in warnings:
        print("  !", w)
    if locations:
        print("  sample:", json.dumps(locations[0].to_dict()))
    crm = CRM()
    print("me:", json.dumps(crm.me()))
    accounts = crm.list_accounts()
    print(f"crm: {len(accounts)} accounts; fields: {sorted(accounts[0]) if accounts else []}")
    for a in accounts[:3]:
        print("  sample:", json.dumps(a))
    contacts = crm.list_contacts()
    print(f"crm: {len(contacts)} contacts; sample: {json.dumps(contacts[0]) if contacts else None}")
    print("statuses:", sorted({str(a.get('status')) for a in accounts}))


def dump(path="state/dump.json"):
    """Save everything the matcher reads (site + CRM) to one file, for offline tuning and debugging."""
    import requests
    from pathlib import Path
    from . import config
    locations, warnings = scraper.scrape()
    crm = CRM()
    html = {u: requests.get(config.BASE_URL + u, timeout=30).text
            for u in ["/", "/communities"] + [f"/communities/{l.slug}" for l in locations[:2]]}
    out = {"locations": [l.to_dict() for l in locations], "warnings": warnings, "me": crm.me(),
           "accounts": crm.list_accounts(), "contacts": crm.list_contacts(), "html": html}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(out, indent=1))
    print(f"wrote {path}: {len(out['locations'])} locations, {len(out['accounts'])} accounts, {len(out['contacts'])} contacts")


def run():
    started = store.now()
    db = store.connect()
    locations, warnings = scraper.scrape()
    if not locations:
        # Fail loudly: an empty scrape would otherwise flag every account as "off the website".
        sys.exit("Scrape returned 0 locations. Site down or markup changed. Aborting, nothing queued.")
    crm = CRM()
    accounts, contacts = crm.list_accounts(), crm.list_contacts()
    not_a_match, rejected = store.exclusions(db)
    result = matcher.build_proposals([l.to_dict() for l in locations], accounts, contacts, not_a_match, rejected,
                                     preferred=store.survivors(db))
    stats = store.save_run(db, started, result["proposals"], {
        "locations": len(locations), "accounts": len(accounts),
        "matched_no_change": len(result["matched"]), "warnings": warnings,
        "parent": result["parent"]["name"], "matched": result["matched"],
    })
    by_kind = {}
    for p in result["proposals"]:
        by_kind[p["kind"]] = by_kind.get(p["kind"], 0) + 1
    print(f"website locations: {len(locations)} | crm accounts: {len(accounts)} | parent: {result['parent']['name']}")
    print(f"confident matches needing no change: {len(result['matched'])}")
    print("proposals this run:", by_kind or "none")
    print(f"queue: {stats['new']} new, {stats['still_pending']} still pending, "
          f"{stats['already_decided']} skipped (already decided), {stats['superseded']} superseded")
    for w in warnings:
        print("warning:", w)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--probe", action="store_true", help="inspect site + API, change nothing")
    parser.add_argument("--dump", action="store_true", help="save site + CRM data to state/dump.json, change nothing")
    args = parser.parse_args()
    probe() if args.probe else dump() if args.dump else run()
