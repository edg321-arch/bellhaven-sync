"""Turn a stored proposal into what the review screen shows. No I/O, no CRM calls."""
from . import config, normalize as N
from .matcher import crm_care_types

# Sidebar groups, in review order. The billing SOP cases come first because they matter most.
GROUPS = [("Billing SOP", ["chow", "chow_link"]), ("Re-parent", ["reparent"]), ("Field fix", ["update"]),
          ("Duplicate", ["duplicate"]), ("New account", ["create"]), ("Not on website", ["off_website"])]
KIND_LABELS = {"chow": "Change of ownership · Billing SOP", "chow_link": "Link to current account · Billing SOP",
               "reparent": "Re-parent", "update": "Field fix", "duplicate": "Duplicate",
               "create": "New account", "off_website": "Not on website"}


def grouped(proposals):
    """[(group label, [proposals])] in review order, skipping empty groups."""
    out = []
    for label, kinds in GROUPS:
        rows = sorted((p for p in proposals if p["kind"] in kinds), key=lambda p: (kinds.index(p["kind"]), p["title"]))
        if rows:
            out.append((label, rows))
    return out


def money(value):
    try:
        return f"${float(value or 0):,.0f}"
    except (TypeError, ValueError):
        return str(value)


def billing_hold(account):
    return bool(account) and float(account.get("lifetime_revenue") or 0) > 0 and float(account.get("outstanding_ar") or 0) > 0


def evidence_rows(body):
    """Rows of the website-vs-CRM table: (label, website value, CRM value, verdict, tone).
    tone is one of ok / bad / hold / muted and only drives the colour of the verdict."""
    ev = body["evidence"]
    loc, acc = ev.get("location"), ev.get("account")
    site = lambda text: text if loc else "Not on the website"
    crm = lambda text: (text or "(empty)") if acc else "No CRM account"
    both = bool(loc and acc)
    rows = []

    def row(label, site_value, crm_value, same, differs=("Differs", "bad"), same_label="Same"):
        verdict = (same_label, "ok") if same else differs
        rows.append((label, site_value, crm_value, *(verdict if both else ("", "muted"))))

    row("Name", site(loc and loc["name"]), crm(acc and acc["name"]),
        both and N.same_text(loc["name"], acc["name"]), ("Outdated", "bad"))
    po_box = bool(acc) and N.is_po_box(acc.get("street"))
    row("Street", site(loc and loc["street"]), crm(acc and acc["street"]),
        both and N.street(loc["street"]) == N.street(acc["street"]),
        ("PO box, not compared", "muted") if po_box else ("Differs", "bad"))
    row("City, zip", site(loc and f"{loc['city']}, {loc['state']} {loc['zip']}"),
        crm(acc and f"{acc['city']}, {acc['state']} {acc['zip']}"),
        both and N.same_text(loc["city"], acc["city"]) and N.zip5(loc["zip"]) == N.zip5(acc["zip"]))
    row("Care type", site(loc and ", ".join(loc["care_offerings"])), crm(acc and acc.get("care_type")),
        both and acc.get("care_type") in crm_care_types(loc), same_label="Consistent")
    row("Phone", site(loc and loc.get("phone")), crm(acc and acc.get("phone")),
        both and N.phone(loc.get("phone")) == N.phone(acc.get("phone")), ("Differs, not used", "muted"))
    is_contact = any("is a CRM contact" in s for s in ev.get("signals", []))
    row("Administrator", site(loc and loc.get("administrator")), crm("Listed as a contact" if is_contact else "Not among contacts") if acc else crm(""),
        both and is_contact, ("No signal", "muted"), same_label="CRM contact")
    if acc:
        under_bellhaven = N.clean(ev.get("parent_name") or "").startswith(N.clean(config.PARENT_NAME))
        if loc:
            rows.append(("Parent", config.PARENT_NAME, ev.get("parent_name"),
                         *(("Same", "ok") if under_bellhaven else ("Wrong parent", "bad"))))
        else:
            rows.append(("Parent", "Not on the website", ev.get("parent_name"), "", "muted"))
        rows.append(("Status", "", acc.get("status"), "", "muted"))
        rows.append(("Billing", "", f"Revenue {money(acc.get('lifetime_revenue'))} · AR {money(acc.get('outstanding_ar'))}",
                     *(("Hold", "hold") if billing_hold(acc) else ("No hold", "muted"))))
    return rows


def write_steps(body):
    """What approving sends to the CRM, as a list of {verb, text parts...} for the template."""
    steps = []
    if body.get("create"):
        new = body["create"]
        address = ", ".join(str(new.get(k, "")) for k in ("billing_street", "billing_city", "billing_state")) + f" {new.get('billing_zip', '')}"
        steps.append({"verb": "POST", "kind": "create", "name": new.get("name"),
                      "parent": (body.get("parent_name") or "").replace(" (Parent Account)", ""),
                      "rest": f"{address}, {new.get('care_type') or 'care type unknown'}, {new.get('status')}"})
    if body["kind"] == "chow":
        steps.append({"verb": "PATCH", "kind": "pointer"})
        steps.append({"verb": "NONE", "kind": "untouched"})
    for c in body.get("changes", []):
        steps.append({"verb": "PATCH", "kind": "note" if c["field"] == "note" else "field", **c,
                      "note_line": c["after"].split("\n")[-1] if c["field"] == "note" else ""})
    if body["kind"] == "chow_link":
        steps.append({"verb": "NONE", "kind": "untouched"})
    return steps
