"""Match website locations to CRM accounts and turn the differences into proposals.

Outcomes per website location
  matched      confident match, nothing to change            (no proposal)
  update       right account, stale fields (e.g. old name)   PATCH fields
  reparent     right account, wrong parent, no billing hold  PATCH parent_id (+ fields)
  chow         right account, wrong parent, billing hold     leave old account alone, create a
                                                             new one, point old -> new (the SOP)
  duplicate    second CRM account for the same facility      duplicate_of_account + Inactive
  create       no CRM account yet                            POST new account
And per CRM account under the Bellhaven parent that is not on the website
  chow_link    another owner's account exists at the same address and this one has a billing
               hold: keep it as is, set chow_current_account to the other account (the SOP)
  off_website  no sign of a successor                        status Needs Review + note

Nothing here writes to the CRM. It only returns proposals for the review app.
"""
from datetime import date

from . import config, normalize as N
from .crm import key, val, money, has_billing_hold

# --- Tunables ---------------------------------------------------------------
STRONG = 70    # at or above: treated as the same facility
POSSIBLE = 45  # between POSSIBLE and STRONG: proposed, but flagged low confidence
OFF_WEBSITE_STATUS = "Needs Review"
NOTE_TAG = "[bellhaven-sync {day}]"

# Website wording -> the CRM's care_type vocabulary.
CARE_MAP = {
    "assisted living": "Assisted Living", "memory support": "Memory Care", "memory care": "Memory Care",
    "short-term rehabilitation & nursing": "Skilled Nursing", "skilled nursing": "Skilled Nursing",
    "independent living": "Independent Living",
}


def crm_care_types(loc):
    return [CARE_MAP[c.lower()] for c in loc.get("care_offerings", []) if c.lower() in CARE_MAP]


def score(loc, account, contact_names=()):
    """Return (points, [human readable signals]). Roughly 0..100, can run past 100 when
    everything agrees. Address is the anchor: names change in a rebrand, the building does not."""
    points, signals, geo = 0, [], False
    loc_street, acc_street = N.street(loc["street"]), N.street(val(account, "street"))

    if loc_street and loc_street == acc_street:
        points += 45; geo = True
        signals.append(f"street address identical ({val(account, 'street')})")
    elif (loc_street and acc_street and N.house_number(loc_street) == N.house_number(acc_street)
          and N.ratio(loc_street, acc_street) >= 0.8):
        points += 38; geo = True
        signals.append(f"street address near-identical (CRM '{val(account, 'street')}' vs site '{loc['street']}')")
    elif N.is_po_box(acc_street):
        signals.append(f"CRM address is a PO box ({val(account, 'street')}), so the street cannot confirm or deny")
    elif loc_street and acc_street:
        points -= 15
        signals.append(f"street addresses differ (CRM '{val(account, 'street')}' vs site '{loc['street']}')")

    if N.zip5(loc["zip"]) and N.zip5(loc["zip"]) == N.zip5(val(account, "zip")):
        points += 15; geo = True
        signals.append("zip matches")
    elif val(account, "zip"):
        signals.append(f"zip differs (CRM {val(account, 'zip')} vs site {loc['zip']})")
    same_state = N.clean(loc["state"]) == N.clean(val(account, "state"))
    if same_state and N.ratio(N.clean(loc["city"]), N.clean(val(account, "city"))) >= 0.9:
        points += 10; geo = True
        signals.append("city and state match")

    name_sim = N.name_similarity(loc["name"], val(account, "name"))
    points += round(30 * name_sim)
    signals.append(f"name similarity {name_sim:.0%} ('{val(account, 'name')}' vs '{loc['name']}')")

    if N.phone(loc.get("phone")) and N.phone(loc.get("phone")) == N.phone(val(account, "phone")):
        points += 10
        signals.append("phone matches")
    if loc.get("administrator") and N.clean(loc["administrator"]) in contact_names:
        points += 10
        signals.append(f"website administrator {loc['administrator']} is a CRM contact on this account")
    care = crm_care_types(loc)
    if care and val(account, "care_type"):
        if val(account, "care_type") in care:
            signals.append(f"care type consistent ({val(account, 'care_type')})")
        else:
            points -= 10
            signals.append(f"care type differs (CRM {val(account, 'care_type')} vs site {', '.join(loc['care_offerings'])})")

    if not geo:  # the same name in another town or state is a different facility
        points = min(points, POSSIBLE - 5)
    return points, signals


def find_parent(accounts):
    """Return (the Bellhaven parent account, [other accounts that look like copies of it], child counts)."""
    children = {}
    for a in accounts:
        if val(a, "parent_id"):
            children[val(a, "parent_id")] = children.get(val(a, "parent_id"), 0) + 1
    if config.PARENT_ID_OVERRIDE:
        candidates = [a for a in accounts if val(a, "id") == config.PARENT_ID_OVERRIDE]
    else:
        target = N.clean(config.PARENT_NAME)
        candidates = [a for a in accounts
                      if N.clean(val(a, "name")).startswith(target) or N.ratio(N.clean(val(a, "name")), target) >= 0.85]
        candidates.sort(key=lambda a: (children.get(val(a, "id"), 0), val(a, "status") == "Active"), reverse=True)
    if not candidates:
        raise RuntimeError(f"No CRM account looks like the parent '{config.PARENT_NAME}'. Set BELLHAVEN_PARENT_ID in .env.")
    return candidates[0], candidates[1:], children


def _summary(account):
    """The account fields a reviewer needs to see."""
    fields = ["id", "name", "street", "city", "state", "zip", "phone", "care_type", "parent_id", "parent_name",
              "status", "lifetime_revenue", "outstanding_ar", "duplicate_of_account", "chow_current_account", "note"]
    return {f: val(account, f, None) for f in fields}


def _change(account, field, after, **labels):
    return {"field": key(field), "before": val(account, field, None), "after": after, **labels}


def _note(account, text, day):
    existing = val(account, "note")
    line = f"{NOTE_TAG.format(day=day)} {text}"
    return {"field": "note", "before": existing or None, "after": f"{existing}\n{line}" if existing else line}


def _field_fixes(loc, account):
    """Field-level differences between the website and the matched account."""
    fixes = []
    if not N.same_text(loc["name"], val(account, "name")):
        fixes.append(_change(account, "name", loc["name"]))
    # A PO box is a legitimate billing address, so it is left alone.
    if loc["street"] and not N.is_po_box(val(account, "street")) and N.street(loc["street"]) != N.street(val(account, "street")):
        fixes.append(_change(account, "street", loc["street"]))
    if loc["city"] and not N.same_text(loc["city"], val(account, "city")):
        fixes.append(_change(account, "city", loc["city"]))
    if loc["state"] and not N.same_text(loc["state"], val(account, "state")):
        fixes.append(_change(account, "state", loc["state"]))
    if loc["zip"] and N.zip5(loc["zip"]) != N.zip5(val(account, "zip")):
        fixes.append(_change(account, "zip", loc["zip"]))
    if val(account, "status") != "Active":
        fixes.append(_change(account, "status", "Active"))
    return fixes


def _new_account(loc, parent, day):
    care = crm_care_types(loc)
    return {
        "name": loc["name"], key("street"): loc["street"], key("city"): loc["city"], key("state"): loc["state"],
        key("zip"): loc["zip"], "phone": loc.get("phone", ""), "care_type": care[0] if care else "",
        "parent_id": val(parent, "id"), "status": "Active",
        "note": f"{NOTE_TAG.format(day=day)} Created from website listing {loc['url']}",
    }


def build_proposals(locations, accounts, contacts=(), not_a_match=(), rejected_changes=(), preferred=None, day=None):
    """locations: list of dicts from the scraper. accounts/contacts: raw CRM rows.
    not_a_match: {(slug, account_id)} pairs a reviewer said are different facilities.
    rejected_changes: {(account_id, field, new_value)} a reviewer already said no to.
    preferred: {slug: account_id} where a reviewer picked which duplicate to keep."""
    preferred = preferred or {}
    day = day or date.today().isoformat()
    not_a_match = {(s, str(a)) for s, a in not_a_match}
    rejected_changes = {(str(a), f, str(v)) for a, f, v in rejected_changes}
    parent, dup_parents, child_counts = find_parent(accounts)
    parent_id, parent_label = val(parent, "id"), val(parent, "name")
    bellhaven_ids = {parent_id} | {val(p, "id") for p in dup_parents}
    by_id = {val(a, "id"): a for a in accounts}
    parent_of = lambda a: val(by_id.get(val(a, "parent_id"), {}), "name") or val(a, "parent_name") or "no parent"
    aid = lambda a: val(a, "id")

    contact_names = {}
    for c in contacts:
        contact_names.setdefault(c.get("account_id"), set()).add(N.clean(c.get("name", "")))

    # Facilities = everything that is not itself a parent company.
    facilities = sorted((a for a in accounts if aid(a) not in bellhaven_ids and not child_counts.get(aid(a))), key=aid)
    resolved = lambda a: bool(val(a, "duplicate_of_account") or val(a, "chow_current_account"))

    # Score every location/account pair, then give each account to its best location only.
    pairs = []
    for loc in locations:
        for a in facilities:
            if (loc["slug"], aid(a)) in not_a_match:
                continue
            pts, signals = score(loc, a, contact_names.get(aid(a), ()))
            if pts >= POSSIBLE:
                pairs.append((pts, loc["slug"], aid(a), signals))
    pairs.sort(key=lambda p: -p[0])
    assigned, per_loc = {}, {}
    for pts, slug, account_id, signals in pairs:
        if account_id not in assigned:
            assigned[account_id] = slug
            per_loc.setdefault(slug, []).append((pts, by_id[account_id], signals))

    proposals, matched = [], []

    def describe(kind, loc, account, payload):
        """Short texts for the review app: (facility name, one-line list label, one-sentence summary)."""
        name = val(account, "name") if account else loc["name"]
        owner = parent_of(account).replace(" (Parent Account)", "").replace("no parent", "No parent") if account else ""
        where = f"sits under {owner}" if account and val(account, "parent_id") else "has no parent"
        changes = {c["field"]: c for c in payload.get("changes", []) if c["field"] != "note"}
        if kind == "create":
            return loc["name"], "No CRM account yet. Create under Bellhaven.", \
                "This website location has no CRM account. The closest look-alikes are different facilities."
        if kind == "chow":
            return loc["name"], f"Under {owner} with AR. New account, keep old.", \
                f"The CRM account is the right facility but {where}. It has a billing hold, so it must not be moved."
        if kind == "reparent":
            return name, f"{owner} → Bellhaven" + (", rename." if "name" in changes else "."), \
                f"The CRM account is the right facility but {where}. There is no billing hold, so it can be moved directly."
        if kind == "update":
            if "name" in changes:
                short = f"Rename to {changes['name']['after']}."
            elif key("zip") in changes:
                short = f"Zip {changes[key('zip')]['before']} → {changes[key('zip')]['after']}."
            else:
                short = "Fix " + ", ".join(changes) + "."
            return name, short, "The right account, but some fields no longer agree with the website."
        if kind == "duplicate":
            keep = val(by_id[payload["survivor_id"]], "name")
            return name, f"Copy of {keep}.", f"Another account for the same facility. '{keep}' is the one to keep."
        if kind == "chow_link":
            current = by_id[payload["current_id"]]
            return name, "Has AR. Link to the current account only.", \
                (f"This account has a billing hold, so it stays exactly as it is and is only pointed at "
                 f"'{val(current, 'name')}' under {parent_of(current).replace(' (Parent Account)', '')}.")
        return name, f"Set to {OFF_WEBSITE_STATUS}.", \
            "Under Bellhaven in the CRM but not on the website, with no sign of who owns it now."

    def add(kind, title, loc=None, account=None, confidence="high", pts=None, signals=(), reasons=(), **payload):
        if "changes" in payload:
            payload["changes"] = [c for c in payload["changes"]
                                  if (aid(account), c["field"], str(c["after"])) not in rejected_changes]
            if not [c for c in payload["changes"] if c["field"] != "note"]:
                return  # everything in this proposal was already rejected
        facility, short, summary = describe(kind, loc, account, payload)
        proposals.append({
            "kind": kind, "title": title, "facility": facility, "short": short, "summary": summary, "confidence": confidence,
            "score": None if pts is None else max(0, min(100, pts)),
            "slug": loc["slug"] if loc else None, "account_id": aid(account) if account else None,
            "evidence": {"location": loc, "account": _summary(account) if account else None,
                         "parent_name": parent_of(account) if account else None,
                         "signals": list(signals), "reasons": list(reasons)},
            **payload,
        })

    def mark_duplicate(loser, survivor, loc, pts, signals, why, cluster=()):
        reasons = [why, f"Surviving account: '{val(survivor, 'name')}' ({aid(survivor)}), under '{parent_of(survivor)}'."]
        if has_billing_hold(loser):
            reasons.append("WARNING: this copy has revenue history and outstanding AR. Check with billing before approving.")
        where = f"; same facility as {loc['url']}" if loc else ""
        add("duplicate", f"Mark '{val(loser, 'name')}' as a duplicate of '{val(survivor, 'name')}'",
            loc, loser, pts=pts, signals=signals, reasons=reasons, survivor_id=aid(survivor), cluster=list(cluster),
            changes=[_change(loser, "duplicate_of_account", aid(survivor), after_label=val(survivor, "name")),
                     _change(loser, "status", "Inactive"),
                     _note(loser, f"Duplicate of {aid(survivor)} ({val(survivor, 'name')}){where}", day)])

    for loc in locations:
        candidates = [c for c in per_loc.get(loc["slug"], []) if not resolved(c[1])]
        strong = [c for c in candidates if c[0] >= STRONG] or candidates[:1]  # else the best low-confidence one
        if not strong:
            near = sorted(((score(loc, a)[0], val(a, "name"), f"{val(a, 'street')}, {val(a, 'city')} {val(a, 'state')}")
                           for a in facilities), reverse=True)[:3]
            add("create", f"Create CRM account for '{loc['name']}'", loc, parent_name=parent_label,
                reasons=["No CRM account matches this website location.",
                         "Closest accounts, all rejected as different facilities: "
                         + "; ".join(f"{n} at {addr} (score {max(0, s)})" for s, n, addr in near)],
                create=_new_account(loc, parent, day))
            continue

        # Which account is the real one? Prefer the copy already under Bellhaven, then billing history.
        under_bellhaven = [c for c in strong if val(c[1], "parent_id") in bellhaven_ids]
        if under_bellhaven:
            rank = lambda c: (val(c[1], "parent_id") == parent_id, money(c[1], "lifetime_revenue") > 0,
                              val(c[1], "status") == "Active", c[0])
        else:
            rank = lambda c: (has_billing_hold(c[1]), money(c[1], "lifetime_revenue") > 0,
                              val(c[1], "status") == "Active", c[0])
        chosen = [c for c in strong if aid(c[1]) == preferred.get(loc["slug"])]  # the reviewer's pick wins
        pool = chosen or under_bellhaven or strong
        best = max(pool, key=rank)
        pts, survivor, signals = best
        tied = [c for c in pool if rank(c) == rank(best)]
        # Every account that matches this location, for the "Accounts at this address" table in the review app.
        cluster = [{"id": aid(a), "name": val(a, "name"), "parent": parent_of(a), "status": val(a, "status"),
                    "revenue": money(a, "lifetime_revenue"), "ar": money(a, "outstanding_ar"), "hold": has_billing_hold(a),
                    "contacts": len(contact_names.get(aid(a), ())), "score": max(0, min(100, c_pts)),
                    "keep": aid(a) == aid(survivor)} for c_pts, a, _ in strong] if len(strong) > 1 else []
        confidence = "high" if pts >= STRONG else "low"
        others = [c for c in strong if aid(c[1]) != aid(survivor)]
        fixes = _field_fixes(loc, survivor)
        wrong_parent = val(survivor, "parent_id") != parent_id
        billing = (f"lifetime_revenue={money(survivor, 'lifetime_revenue'):,.0f}, "
                   f"outstanding_ar={money(survivor, 'outstanding_ar'):,.0f}")
        tie_note = ([f"{len(tied)} accounts at this address are equally good matches (" +
                     ", ".join(f"'{val(c[1], 'name')}'" for c in tied) + "). Kept the lowest account id; use "
                     "'Keep this one' under Accounts at this address to choose another."] if len(tied) > 1 else [])
        if chosen:
            tie_note = ["A reviewer chose this account as the one to keep."]

        if wrong_parent and has_billing_hold(survivor):
            # The SOP: never re-parent an account with revenue history AND outstanding AR.
            reasons = [f"Parent is '{parent_of(survivor)}', should be '{parent_label}'.",
                       f"SOP: {billing}. Revenue history AND outstanding AR > 0, so the old account is "
                       "preserved untouched for billing. A new account is created under the correct parent and "
                       "chow_current_account on the old account points to it."]
            if others:
                reasons.append(f"{len(others)} other matching account(s) will be handled on the next run, once the new account exists.")
            add("chow", f"Change of ownership: new account for '{loc['name']}', keep '{val(survivor, 'name')}' for billing",
                loc, survivor, confidence, pts, signals, reasons + tie_note, create=_new_account(loc, parent, day),
                parent_name=parent_label, cluster=cluster)
            continue  # old account must stay exactly as it is, so no field fixes and no duplicate handling yet

        if wrong_parent:
            changes = [_change(survivor, "parent_id", parent_id, before_label=parent_of(survivor), after_label=parent_label)] + fixes
            add("reparent", f"Move '{val(survivor, 'name')}' under '{parent_label}'", loc, survivor, confidence, pts, signals,
                [f"Parent is '{parent_of(survivor)}', should be '{parent_label}'.",
                 f"SOP check passed, safe to re-parent directly: {billing}."] + tie_note,
                changes=changes, parent_name=parent_label, cluster=cluster)
        elif fixes:
            add("update", f"Update '{val(survivor, 'name')}' to match the website", loc, survivor, confidence, pts, signals,
                ["Matched account has fields that no longer agree with the website."] + tie_note, changes=fixes, cluster=cluster)
        else:
            matched.append({"slug": loc["slug"], "location": loc["name"], "account_id": aid(survivor),
                            "account": val(survivor, "name"), "score": max(0, min(100, pts)), "signals": signals})

        for o_pts, other, o_signals in others:
            if val(other, "parent_id") not in bellhaven_ids and has_billing_hold(other):
                # A prior owner's record with a billing hold: keep it, just point it at the current account.
                add("chow_link", f"Point prior-owner account '{val(other, 'name')}' at the current account", loc, other,
                    pts=o_pts, signals=o_signals, current_id=aid(survivor), cluster=cluster,
                    reasons=[f"Same facility as '{val(survivor, 'name')}' ({aid(survivor)}), which is the current account.",
                             f"SOP: this copy sits under '{parent_of(other)}' with revenue history and outstanding AR, "
                             "so it is kept as is and only gets chow_current_account."],
                    changes=[_change(other, "chow_current_account", aid(survivor), after_label=val(survivor, "name"))])
            else:
                mark_duplicate(other, survivor, loc, o_pts, o_signals,
                               f"{len(strong)} CRM accounts match website location '{loc['name']}'. "
                               f"This one sits under '{parent_of(other)}'.", cluster)

    # Duplicate parent-company accounts.
    for dup in dup_parents:
        if not resolved(dup):
            mark_duplicate(dup, parent, None, None, [],
                           f"Looks like a second copy of the parent company. '{parent_label}' has "
                           f"{child_counts.get(parent_id, 0)} child accounts, this one has {child_counts.get(aid(dup), 0)}.")

    # Accounts under Bellhaven that are not on the website any more.
    for a in facilities:
        if (val(a, "parent_id") not in bellhaven_ids or aid(a) in assigned or resolved(a)
                or val(a, "status") in ("Inactive", OFF_WEBSITE_STATUS)):
            continue
        near = sorted(((score(l, a)[0], l["name"]) for l in locations), reverse=True)[:2]
        gone = [f"No website location matches this account (checked {len(locations)} locations).",
                "Closest website locations: " + "; ".join(f"{n} (score {max(0, s)})" for s, n in near)]
        # Did another operator's account appear at the same address? That is where the facility went.
        successors = [o for o in facilities
                      if aid(o) != aid(a) and val(o, "parent_id") not in bellhaven_ids and not resolved(o)
                      and val(o, "status") == "Active" and N.street(val(o, "street")) == N.street(val(a, "street"))
                      and N.zip5(val(o, "zip")) == N.zip5(val(a, "zip"))]
        if successors:
            new = successors[0]
            found = (f"'{val(new, 'name')}' ({aid(new)}) under '{parent_of(new)}' is at the same address, "
                     "so the facility appears to have changed hands.")
            if has_billing_hold(a):
                add("chow_link", f"'{val(a, 'name')}' changed hands: point it at '{val(new, 'name')}'", None, a,
                    current_id=aid(new), reasons=gone + [found,
                        f"SOP: lifetime_revenue={money(a, 'lifetime_revenue'):,.0f}, outstanding_ar={money(a, 'outstanding_ar'):,.0f}. "
                        "Revenue history AND outstanding AR > 0, so this account is not re-parented or changed. The new "
                        "owner's account already exists, so only chow_current_account is set on this one."],
                    changes=[_change(a, "chow_current_account", aid(new), after_label=val(new, "name"))])
            else:
                mark_duplicate(a, new, None, None, [], " ".join(gone[:1] + [found]) +
                               " No billing hold on this copy, so it is retired in favour of the new owner's account.")
            continue
        add("off_website", f"'{val(a, 'name')}' is under Bellhaven but not on the website", None, a,
            reasons=gone + ["No other account exists at this address, so there is no sign of who owns it now. "
                            "Flagging for a human instead of guessing."],
            changes=[_change(a, "status", OFF_WEBSITE_STATUS),
                     _note(a, f"Not listed on {config.BASE_URL}/communities. Possible divestiture or closure; "
                              "confirm ownership before further outreach.", day)])

    return {"parent": _summary(parent), "proposals": proposals, "matched": matched}
