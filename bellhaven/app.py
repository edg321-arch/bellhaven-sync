"""Review app. A reviewer sees each proposed change with its evidence and approves or rejects it.

    python -m bellhaven.app      # then open http://127.0.0.1:5057

Approve = write to the CRM through the API right now, and record the result.
Reject  = write nothing, and remember the decision so it is never proposed again.
"""
import os

from flask import Flask, flash, redirect, render_template, request, url_for

from . import apply as applier
from . import config, pipeline, store, views
from .crm import CRM, CRMError

app = Flask(__name__)
app.secret_key = os.urandom(16)

# Which stored statuses each tab shows. A failed write goes back into the review queue.
TABS = {"pending": ["pending", "failed"], "applied": ["applied"], "rejected": ["rejected"], "superseded": ["superseded"]}


@app.context_processor
def layout_data():
    """Values every page needs for the header."""
    db = store.connect()
    counts = store.counts(db)
    runs = store.last_runs(db, 1)
    last = runs[0] if runs else None
    return {
        "counts": {**counts, "pending": counts.get("pending", 0) + counts.get("failed", 0),
                   "matched": len(last["stats"].get("matched", [])) if last else 0},
        "last_run": last, "kind_labels": views.KIND_LABELS, "money": views.money,
        "crm_link": lambda account_id: config.CRM_BROWSER_ACCOUNT_URL.format(id=account_id) if config.CRM_BROWSER_ACCOUNT_URL else "",
    }


@app.get("/")
def queue():
    db = store.connect()
    tab = request.args.get("status", "pending")
    proposals = [p for status in TABS.get(tab, ["pending"]) for p in store.list_proposals(db, status)]
    groups = views.grouped(proposals)
    ordered = [p for _, rows in groups for p in rows]
    selected_id = request.args.get("id", type=int)
    index = next((i for i, p in enumerate(ordered) if p["id"] == selected_id), 0)
    current = ordered[index] if ordered else None
    total = sum(store.counts(db).get(s, 0) for s in ("pending", "failed", "applied", "rejected"))
    return render_template(
        "queue.html", tab=tab, groups=groups, current=current, position=index + 1, shown=len(ordered),
        prev_id=ordered[index - 1]["id"] if index > 0 else None,
        next_id=ordered[index + 1]["id"] if index + 1 < len(ordered) else None,
        reviewed=total - len(ordered) if tab == "pending" else None, total=total,
        rows=views.evidence_rows(current["body"]) if current else [],
        steps=views.write_steps(current["body"]) if current else [],
        hold=views.billing_hold(current["body"]["evidence"].get("account")) if current else False,
    )


def _back_to_queue():
    """After a decision, land on the proposal that followed the one just decided."""
    return redirect(url_for("queue", id=request.form.get("next_id") or None))


@app.post("/proposals/<int:proposal_id>/approve")
def approve(proposal_id):
    db = store.connect()
    proposal = store.get(db, proposal_id)
    if not proposal or proposal["status"] not in ("pending", "failed"):
        flash("That proposal was already decided.", "warn")
        return _back_to_queue()
    body = proposal["body"]
    selected = set(request.form.getlist("fields")) if "changes" in body and request.form.get("has_fields") else None
    note = request.form.get("note", "")
    crm = CRM(on_write=lambda *args: store.audit(db, proposal_id, *args))
    try:
        result = applier.apply(crm, proposal, selected)
    except (applier.Stale, CRMError) as exc:
        store.decide(db, proposal_id, "failed", note, {"error": str(exc), **getattr(exc, "partial_result", {})})
        flash(f"Not applied: {exc}", "error")
        return redirect(url_for("queue", id=proposal_id))
    if selected is not None:
        # Unticked field changes count as rejected, so they are not proposed again.
        dropped = [c for c in body["changes"] if c["field"] not in selected and c["field"] != "note"]
        store.remember_rejection(db, proposal, dropped)
        body["changes"] = [c for c in body["changes"] if c["field"] in selected or c["field"] == "note"]
    store.decide(db, proposal_id, "applied", note, result, body)
    checks = result.get("verified", [])
    passed = sum(1 for c in checks if c["ok"])
    flash(f"Written to the CRM and read back, {passed} of {len(checks)} checks match: {proposal['title']}",
          "ok" if passed == len(checks) else "warn")
    return _back_to_queue()


@app.post("/proposals/<int:proposal_id>/reject")
def reject(proposal_id):
    db = store.connect()
    proposal = store.get(db, proposal_id)
    if not proposal or proposal["status"] not in ("pending", "failed"):
        flash("That proposal was already decided.", "warn")
        return _back_to_queue()
    store.remember_rejection(db, proposal, not_same_facility=bool(request.form.get("not_same")))
    store.decide(db, proposal_id, "rejected", request.form.get("note", ""))
    flash(f"Rejected, nothing written: {proposal['title']}", "warn")
    return _back_to_queue()


@app.post("/survivor")
def choose_survivor():
    """The reviewer picked which duplicate to keep. Remember it and regenerate the proposals."""
    store.set_survivor(store.connect(), request.form["slug"], request.form["account_id"])
    try:
        pipeline.run()
        flash("Survivor changed. Proposals for that facility were regenerated; nothing was written to the CRM.", "ok")
    except (SystemExit, Exception) as exc:
        flash(f"Saved the choice, but the pipeline run failed: {exc}", "error")
    db = store.connect()
    same_facility = [p for p in store.list_proposals(db) if p["slug"] == request.form["slug"]]
    kept = [p for p in same_facility if p["account_id"] == request.form["account_id"]]
    return redirect(url_for("queue", id=(kept or same_facility or [{"id": None}])[0]["id"]))


@app.post("/run")
def run_now():
    try:
        pipeline.run()
        flash("Pipeline run finished.", "ok")
    except SystemExit as exc:
        flash(f"Pipeline aborted: {exc}", "error")
    except Exception as exc:  # show the reviewer what went wrong instead of a stack trace page
        flash(f"Pipeline failed: {exc}", "error")
    return redirect(url_for("runs"))


@app.get("/matched")
def matched():
    runs = store.last_runs(store.connect(), 1)
    return render_template("matched.html", tab="matched", matched=runs[0]["stats"].get("matched", []) if runs else [])


@app.get("/runs")
def runs():
    db = store.connect()
    audit = db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 100").fetchall()
    return render_template("runs.html", tab="runs", runs=store.last_runs(db), audit=audit)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5057)), debug=False)
