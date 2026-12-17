"""Write one approved proposal to the CRM.

Every write re-reads the account first. If the CRM no longer looks the way it
did when the proposal was generated, nothing is written and the proposal is
marked failed so the next pipeline run can re-evaluate it.
"""
from . import normalize as N
from .crm import val, has_billing_hold


class Stale(RuntimeError):
    """The CRM changed since this proposal was generated."""


def _same(a, b):
    return str(a if a is not None else "") == str(b if b is not None else "")


def _new_id(created):
    return created.get("account_id") or (created.get("account") or {}).get("account_id")


def _read_back(crm, account_id, expected, label):
    """Re-read an account after writing and compare each field we set with what the CRM now holds."""
    live = crm.get_account(account_id)
    return [{"account_id": account_id, "account": label, "field": f, "expected": v, "actual": live.get(f),
             "ok": _same(live.get(f), v)} for f, v in expected.items()]


def _untouched(crm, before, wrote, label):
    """SOP proof: apart from the one field we set, is the old account identical to how we found it?"""
    live = crm.get_account(val(before, "id"))
    changed = sorted(k for k in before if k not in (wrote, "updated_at") and not _same(before[k], live.get(k)))
    return {"account_id": val(before, "id"), "account": label, "field": "every other field", "expected": "unchanged",
            "actual": "unchanged" if not changed else "changed: " + ", ".join(changed), "ok": not changed}


def _create(crm, body):
    return _new_id(crm.create_account(body["create"]))


def _expected_new(body):
    """What a newly created account should look like. parent_name is filled in by the CRM from
    parent_id (the API rejects writes to it), so it is only checked, never written."""
    return {**body["create"], **({"parent_name": body["parent_name"]} if body.get("parent_name") else {})}


def apply(crm, proposal, selected_fields=None):
    """Returns a result dict. `selected_fields` limits which field changes are written."""
    body = proposal["body"]
    kind = body["kind"]
    previous = proposal.get("result") or {}  # set if an earlier attempt got part way

    if kind == "create":
        loc = body["evidence"]["location"]
        clash = [a for a in crm.list_accounts(zip=loc["zip"])
                 if N.street(val(a, "street")) == N.street(loc["street"])]
        if clash:
            raise Stale(f"An account already exists at this address ({val(clash[0], 'id')}). Re-run the pipeline.")
        new_id = _create(crm, body)
        return {"created_id": new_id, "verified": _read_back(crm, new_id, _expected_new(body), "new account")}

    account = crm.get_account(body["account_id"])

    if kind == "chow":
        if val(account, "chow_current_account"):
            raise Stale("Old account already has chow_current_account set.")
        if not has_billing_hold(account):
            raise Stale("Old account no longer has revenue history plus outstanding AR, so the SOP "
                        "says re-parent it directly. Re-run the pipeline.")
        new_id = previous.get("created_id") or _create(crm, body)
        result = {"created_id": new_id, "old_account_id": body["account_id"]}
        try:
            # The ONLY write to the old account. Everything else on it stays as it was.
            crm.update_account(body["account_id"], {"chow_current_account": new_id})
        except Exception as exc:
            exc.partial_result = result  # so a retry reuses the account that was already created
            raise
        result["verified"] = (_read_back(crm, new_id, _expected_new(body), "new account")
                              + _read_back(crm, body["account_id"], {"chow_current_account": new_id}, "old account")
                              + [_untouched(crm, account, "chow_current_account", "old account")])
        return result

    # Everything else is a PATCH of specific fields on one account.
    changes = [c for c in body["changes"]
               if selected_fields is None or c["field"] in selected_fields or c["field"] == "note"]
    if not [c for c in changes if c["field"] != "note"]:
        raise Stale("No field changes selected.")
    patch = {}
    for c in changes:
        if c["field"] == "note":
            line = c["after"].split("\n")[-1]
            current_note = val(account, "note")
            patch["note"] = f"{current_note}\n{line}" if current_note else line
            continue
        if not _same(account.get(c["field"]), c["before"]):
            raise Stale(f"{c['field']} is now '{account.get(c['field'])}' in the CRM, expected '{c['before']}'. "
                        "Re-run the pipeline.")
        patch[c["field"]] = c["after"]
    if "parent_id" in patch and has_billing_hold(account):
        raise Stale("SOP block: this account now has revenue history AND outstanding AR, so it must not be "
                    "re-parented. Re-run the pipeline to get a change-of-ownership proposal instead.")
    if kind == "chow_link":
        patch = {"chow_current_account": patch["chow_current_account"]}  # SOP: nothing else on this account changes
    crm.update_account(body["account_id"], patch)
    expected = dict(patch)
    if "parent_id" in patch and body.get("parent_name"):
        expected["parent_name"] = body["parent_name"]  # the CRM derives this from parent_id; check it followed
    verified = _read_back(crm, body["account_id"], expected, val(account, "name"))
    if kind == "chow_link":
        verified.append(_untouched(crm, account, "chow_current_account", val(account, "name")))
    return {"patched": patch, "account_id": body["account_id"], "verified": verified}
