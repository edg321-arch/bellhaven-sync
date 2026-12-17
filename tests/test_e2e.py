"""End-to-end test against the mock site + CRM:  python tests/test_e2e.py  (or python -m pytest tests)"""
import os, sys, tempfile, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
PORT = 5599
os.environ.update(BELLHAVEN_BASE_URL=f"http://127.0.0.1:{PORT}", BELLHAVEN_CRM_TOKEN="test-token",
                  BELLHAVEN_DB=str(Path(tempfile.mkdtemp()) / "test.db"))

from werkzeug.serving import make_server
from tests import mock_server
from bellhaven import pipeline, store
from bellhaven.app import app as review_app


def test_full_cycle():
    mock = mock_server.create_app()
    server = make_server("127.0.0.1", PORT, mock)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    accounts = lambda: {a["account_id"]: a for a in mock.state["accounts"]}
    try:
        pipeline.run()
        db = store.connect()
        pending = {(p["kind"], p["account_id"] or p["slug"]): p for p in store.list_proposals(db)}
        print("proposals:", sorted(pending))
        assert set(pending) == {
            ("reparent", "A2"),                     # old brand, wrong parent, no billing -> move + rename
            ("chow", "A3"),                         # wrong parent with revenue AND AR -> SOP
            ("update", "A4"), ("duplicate", "A5"),  # old name; second copy under another parent
            ("create", "amberly-manor"),            # same name exists in another state: not a match
            ("create", "bellhaven-at-union-square"),  # similar name in the same town, other building: not a match
            ("reparent", "A7"),                     # revenue but no AR -> direct re-parent
            ("reparent", "A8"), ("duplicate", "A9"), ("duplicate", "A9b"),  # three copies, none under Bellhaven
            ("update", "A16"),                      # zip typo
            ("chow_link", "A17"),                   # sold, billing hold, new owner's account exists
            ("off_website", "A12"),                 # gone from the site, no successor
        }, sorted(pending)
        assert not db.execute("SELECT 1 FROM audit").fetchone()  # nothing written before approval
        before = {k: dict(v) for k, v in accounts().items()}
        client = review_app.test_client()

        # The reviewer picks a different survivor for the three Kettering copies: proposals regenerate, nothing is written.
        assert [c["id"] for c in pending[("reparent", "A8")]["body"]["cluster"] if c["keep"]] == ["A8"]
        client.post("/survivor", data={"slug": "bellhaven-of-kettering", "account_id": "A9b"})
        db = store.connect()
        pending = {(p["kind"], p["account_id"] or p["slug"]): p for p in store.list_proposals(db)}
        assert {("reparent", "A9b"), ("duplicate", "A8"), ("duplicate", "A9")} <= set(pending), sorted(pending)
        assert ("reparent", "A8") not in pending and ("duplicate", "A9b") not in pending
        assert accounts() == before and not db.execute("SELECT 1 FROM audit").fetchone()

        # Reject one, approve the rest.
        client.post(f"/proposals/{pending[('off_website', 'A12')]['id']}/reject", data={"note": "still ours"})
        for key, p in pending.items():
            if key != ("off_website", "A12"):
                fields = [c["field"] for c in p["body"].get("changes", [])]
                assert client.post(f"/proposals/{p['id']}/approve", data={"has_fields": "1", "fields": fields}).status_code == 302
        db = store.connect()
        counts = store.counts(db)
        assert counts["applied"] == 12 and counts["rejected"] == 1 and "pending" not in counts, counts
        # Every write was read back from the CRM and matched what was intended.
        for p in store.list_proposals(db, "applied"):
            assert p["result"]["verified"] and all(c["ok"] for c in p["result"]["verified"]), (p["title"], p["result"])
        now = accounts()
        bellhaven = mock_server.PARENTS["P1"]

        # SOP: old accounts untouched except the pointer; the new account sits under the right parent.
        new_tiffin = next(a for a in now.values() if a["name"] == "Bellhaven of Tiffin" and a["account_id"] != "A3")
        assert new_tiffin["parent_id"] == "P1" and new_tiffin["parent_name"] == bellhaven
        assert now["A3"] == {**before["A3"], "chow_current_account": new_tiffin["account_id"]}
        assert now["A17"] == {**before["A17"], "chow_current_account": "A18"}
        # Direct re-parents (no revenue, or revenue but no AR), with parent_name kept in step.
        assert now["A2"]["parent_id"] == "P1" and now["A2"]["name"] == "Bellhaven of Marion" and now["A2"]["parent_name"] == bellhaven
        assert now["A7"]["parent_id"] == "P1" and now["A9b"]["parent_id"] == "P1" and now["A9b"]["name"] == "Bellhaven of Kettering"
        # Duplicates and field fixes.
        assert now["A5"]["duplicate_of_account"] == "A4" and now["A5"]["status"] == "Inactive"
        assert now["A9"]["duplicate_of_account"] == "A9b" and now["A8"]["duplicate_of_account"] == "A9b"
        assert now["A4"]["name"] == "Bellhaven Terrace of Akron" and now["A16"]["billing_zip"] == "45662"
        # Rejected, look-alike and unrelated accounts are untouched (including the PO box address).
        for untouched in ("A1", "A6", "A10", "A11", "A12", "A13", "A14", "A15", "A18", "P1", "P3", "P4", "P5"):
            assert now[untouched] == before[untouched], untouched
        created = {a["name"] for a in now.values() if a["account_id"].startswith("N")}
        assert created == {"Bellhaven of Tiffin", "Amberly Manor", "Bellhaven at Union Square"}, created

        # Re-run: nothing new, nothing re-proposed (including the rejected one), no extra accounts.
        pipeline.run()
        db = store.connect()
        assert store.list_proposals(db) == [], [p["title"] for p in store.list_proposals(db)]
        last = store.last_runs(db)[0]["stats"]
        assert last["new"] == 0 and last["matched_no_change"] == 12, last
        assert len(accounts()) == len(before) + 3
        print("OK: all cases handled, second run proposed nothing")
    finally:
        server.shutdown()


if __name__ == "__main__":
    test_full_cycle()
