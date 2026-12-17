"""SQLite state: proposals, reviewer decisions, run history and an audit log of CRM writes.

This file is what makes re-runs safe. Every proposal has a fingerprint built from
WHAT it would change (not when it was generated). A fingerprint that has already
been decided is never proposed again.
"""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
    kind TEXT, title TEXT, slug TEXT, account_id TEXT, confidence TEXT, score INTEGER,
    body TEXT NOT NULL,                      -- full proposal JSON (changes, evidence, ...)
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | applied | rejected | failed | superseded
    first_run INTEGER, last_run INTEGER,
    decided_at TEXT, decided_by TEXT, decision_note TEXT, result TEXT
);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT, stats TEXT);
CREATE TABLE IF NOT EXISTS not_a_match (slug TEXT, account_id TEXT, PRIMARY KEY (slug, account_id));
CREATE TABLE IF NOT EXISTS rejected_changes (account_id TEXT, field TEXT, value TEXT,
                                             PRIMARY KEY (account_id, field, value));
CREATE TABLE IF NOT EXISTS survivor_choice (slug TEXT PRIMARY KEY, account_id TEXT);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at TEXT, proposal_id INTEGER,
                                  method TEXT, path TEXT, body TEXT, status INTEGER, response TEXT);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def fingerprint(p):
    """Identity of a proposal: kind + target + the change itself. Notes carry a date, so they are excluded."""
    core = {
        "kind": p["kind"], "slug": p.get("slug"), "account_id": str(p.get("account_id")),
        "changes": sorted((c["field"], str(c["after"])) for c in p.get("changes", []) if c["field"] != "note"),
        "create": {k: v for k, v in (p.get("create") or {}).items() if k != "note"},
    }
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode()).hexdigest()


def exclusions(db):
    not_a_match = {(r["slug"], r["account_id"]) for r in db.execute("SELECT * FROM not_a_match")}
    rejected = {(r["account_id"], r["field"], r["value"]) for r in db.execute("SELECT * FROM rejected_changes")}
    return not_a_match, rejected


def survivors(db):
    """{slug: account_id}: which duplicate a reviewer chose to keep for a website location."""
    return {r["slug"]: r["account_id"] for r in db.execute("SELECT * FROM survivor_choice")}


def set_survivor(db, slug, account_id):
    db.execute("INSERT OR REPLACE INTO survivor_choice VALUES (?, ?)", (slug, account_id))
    db.commit()


def save_run(db, started_at, proposals, extra_stats):
    """Upsert this run's proposals. Returns stats including how many were skipped as already decided."""
    run_id = db.execute("INSERT INTO runs (started_at) VALUES (?)", (started_at,)).lastrowid
    stats = {"new": 0, "still_pending": 0, "already_decided": 0, "superseded": 0}
    for p in proposals:
        fp = fingerprint(p)
        row = db.execute("SELECT id, status FROM proposals WHERE fingerprint = ?", (fp,)).fetchone()
        if row is None:
            db.execute(
                "INSERT INTO proposals (fingerprint, kind, title, slug, account_id, confidence, score, body, first_run, last_run)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (fp, p["kind"], p["title"], p.get("slug"), str(p.get("account_id") or ""), p["confidence"],
                 p.get("score"), json.dumps(p), run_id, run_id))
            stats["new"] += 1
        elif row["status"] in ("pending", "superseded", "failed"):
            # Same change, still undecided (or its write failed): refresh the evidence, keep it in the queue.
            db.execute("UPDATE proposals SET body = ?, title = ?, score = ?, status = 'pending', last_run = ? WHERE id = ?",
                       (json.dumps(p), p["title"], p.get("score"), run_id, row["id"]))
            stats["still_pending"] += 1
        else:
            stats["already_decided"] += 1  # applied / rejected: never re-proposed
    # Pending items the pipeline no longer produces are stale (the CRM or the website moved on).
    stats["superseded"] = db.execute(
        "UPDATE proposals SET status = 'superseded' WHERE status = 'pending' AND last_run < ?", (run_id,)).rowcount
    stats.update(extra_stats)
    db.execute("UPDATE runs SET finished_at = ?, stats = ? WHERE id = ?", (now(), json.dumps(stats), run_id))
    db.commit()
    return stats


def get(db, proposal_id):
    row = db.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    return _hydrate(row) if row else None


def list_proposals(db, status="pending", kind=None):
    sql, args = "SELECT * FROM proposals WHERE status = ?", [status]
    if kind:
        sql += " AND kind = ?"; args.append(kind)
    order = " ORDER BY kind, confidence DESC, title" if status == "pending" else " ORDER BY decided_at DESC"
    return [_hydrate(r) for r in db.execute(sql + order, args)]


def counts(db):
    return {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM proposals GROUP BY status")}


def _hydrate(row):
    p = dict(row)
    p["body"] = json.loads(p["body"])
    p["result"] = json.loads(p["result"]) if p["result"] else None
    return p


def decide(db, proposal_id, status, note="", result=None, body=None):
    db.execute("UPDATE proposals SET status = ?, decided_at = ?, decided_by = ?, decision_note = ?, result = ?"
               + (", body = ?" if body else "") + " WHERE id = ?",
               [status, now(), config.REVIEWER, note, json.dumps(result) if result is not None else None]
               + ([json.dumps(body)] if body else []) + [proposal_id])
    db.commit()


def remember_rejection(db, proposal, changes=None, not_same_facility=False):
    """Record what was rejected so tomorrow's run does not bring it back in another shape."""
    body = proposal["body"]
    for c in (changes if changes is not None else body.get("changes", [])):
        if c["field"] != "note":
            db.execute("INSERT OR IGNORE INTO rejected_changes VALUES (?,?,?)",
                       (str(body["account_id"]), c["field"], str(c["after"])))
    if not_same_facility and body.get("slug") and body.get("account_id"):
        db.execute("INSERT OR IGNORE INTO not_a_match VALUES (?,?)", (body["slug"], str(body["account_id"])))
    db.commit()


def audit(db, proposal_id, method, path, body, status, response):
    db.execute("INSERT INTO audit (at, proposal_id, method, path, body, status, response) VALUES (?,?,?,?,?,?,?)",
               (now(), proposal_id, method, path, json.dumps(body), status, json.dumps(response)[:4000]))
    db.commit()


def last_runs(db, limit=20):
    rows = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "stats": json.loads(r["stats"] or "{}")} for r in rows]
