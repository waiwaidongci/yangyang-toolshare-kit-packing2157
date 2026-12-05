"""Compare two station ranking policies and credit the policy whose kit gets taken.

A trial alternates which arm picks first.  Both arms take turns offering eligible kits
that are not already on the other arm's list.  The kit a request ends up claiming votes
for the arm that offered it; if both arms preferred the same kit first, the point is
split.  Once a trial is stopped, new orders follow the arm with more votes, and a claim
on a hold created before the stop still settles against the original trial.
"""
import json

from ..errors import ServiceError
from .validation import instant, one_of, token

ARMS = ("score", "deposit")


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS kit_trials(
            trial_id TEXT PRIMARY KEY,
            market TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('running','stopped')),
            first_arm TEXT NOT NULL CHECK(first_arm IN ('score','deposit')),
            started_at INTEGER NOT NULL,
            stopped_at INTEGER,
            rounds INTEGER NOT NULL DEFAULT 0 CHECK(rounds >= 0),
            CHECK(stopped_at IS NULL OR stopped_at > started_at)
        )
    """)
    db.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS kit_trials_running_market
        ON kit_trials(market) WHERE status='running'
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS kit_trial_votes(
            commitment_id TEXT NOT NULL REFERENCES checkout_ledger(commitment_id),
            trial_id TEXT NOT NULL REFERENCES kit_trials(trial_id),
            arm TEXT NOT NULL CHECK(arm IN ('score','deposit')),
            item_id TEXT NOT NULL,
            halves INTEGER NOT NULL CHECK(halves > 0),
            created_at INTEGER NOT NULL,
            PRIMARY KEY(commitment_id, arm)
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS kit_trial_votes_trial
        ON kit_trial_votes(trial_id, arm)
    """)


def other(arm):
    return "deposit" if arm == "score" else "score"


def get(db, trial_id):
    row = db.execute("SELECT * FROM kit_trials WHERE trial_id=?", (trial_id,)).fetchone()
    if row is None:
        raise ServiceError(404, "unknown_trial", f"No ranking trial for {trial_id}")
    return dict(row)


def latest(db, market):
    row = db.execute(
        "SELECT * FROM kit_trials WHERE market=? ORDER BY started_at DESC,trial_id DESC LIMIT 1",
        (market,),
    ).fetchone()
    return dict(row) if row else None


def halves_for(db, trial_id):
    totals = {arm: 0 for arm in ARMS}
    for row in db.execute(
        "SELECT arm,sum(halves) AS halves FROM kit_trial_votes WHERE trial_id=? GROUP BY arm",
        (trial_id,),
    ):
        totals[row["arm"]] = row["halves"]
    return totals


def leader(halves):
    """More votes lead; an even split falls back to the total-score arm."""
    return "deposit" if halves["deposit"] > halves["score"] else "score"


def display(halves):
    return halves // 2 if halves % 2 == 0 else halves / 2


def vote_view(halves):
    return {arm: display(halves[arm]) for arm in ARMS}


def policy_for(db, market):
    """The newest stopped trial decides; a running comparison keeps the prior winner."""
    row = db.execute(
        "SELECT * FROM kit_trials WHERE market=? AND status='stopped' "
        "ORDER BY started_at DESC,trial_id DESC LIMIT 1",
        (market,),
    ).fetchone()
    if row is None:
        return "score"
    return leader(halves_for(db, row["trial_id"]))


def view(db, found, changed=None):
    halves = halves_for(db, found["trial_id"])
    stopped = found["status"] == "stopped"
    if found["rounds"] % 2:
        upcoming = other(found["first_arm"])
    else:
        upcoming = found["first_arm"]
    result = {
        "trial_id": found["trial_id"],
        "market": found["market"],
        "status": found["status"],
        "first_arm": found["first_arm"],
        "started_at": found["started_at"],
        "stopped_at": found["stopped_at"],
        "rounds": found["rounds"],
        "votes": vote_view(halves),
        "leader": leader(halves),
        "winner": leader(halves) if stopped else None,
        "policy": leader(halves) if stopped else "score",
        "next_first_arm": None if stopped else upcoming,
    }
    if changed is not None:
        result["changed"] = changed
    return result


def start(db, data):
    trial_id = token(data["trial_id"], "trial_id")
    market = token(data["market"], "market")
    first_arm = one_of(data.get("first_arm", "score"), "first_arm", ARMS)
    started_at = instant(data["as_of"], "as_of")
    incoming = (market, first_arm, started_at)
    previous = db.execute("SELECT * FROM kit_trials WHERE trial_id=?", (trial_id,)).fetchone()
    if previous:
        if (previous["market"], previous["first_arm"], previous["started_at"]) == incoming:
            return view(db, dict(previous), changed=False)
        raise ServiceError(409, "trial_conflict", "Trial identifiers cannot be reassigned")
    if db.execute("SELECT 1 FROM kit_trials WHERE market=? AND status='running'", (market,)).fetchone():
        raise ServiceError(409, "trial_active", "A ranking trial is already running for this market")
    db.execute("INSERT INTO kit_trials VALUES(?,?,?,?,?,?,?)",
               (trial_id, market, "running", first_arm, started_at, None, 0))
    return view(db, get(db, trial_id), changed=True)


def stop(db, data):
    trial_id = token(data["trial_id"], "trial_id")
    stopped_at = instant(data["as_of"], "as_of")
    found = get(db, trial_id)
    if found["status"] == "stopped":
        return view(db, found, changed=False)
    if stopped_at <= found["started_at"]:
        raise ValueError("A trial must stop after it started")
    db.execute("UPDATE kit_trials SET status='stopped',stopped_at=? WHERE trial_id=?",
               (stopped_at, trial_id))
    return view(db, get(db, trial_id), changed=True)


def status(db, data):
    raw = data.get("trial_id")
    if raw is not None:
        found = get(db, token(raw, "trial_id"))
    else:
        found = latest(db, token(data["market"], "market"))
        if found is None:
            raise ServiceError(404, "unknown_trial", f"No ranking trial for that market")
    return view(db, found)


def running_for(db, trial_id, market):
    found = get(db, trial_id)
    if found["status"] != "running":
        raise ServiceError(409, "trial_not_running", "Only a running trial accepts trial orders")
    if found["market"] != market:
        raise ServiceError(409, "trial_market_conflict", "The trial and the request use different markets")
    return found


def record_claim(db, record):
    """Credit the claiming kit once to each arm it counted for.

    A claim made on a hold created before the trial stopped still settles against that
    trial.  Confirmations are idempotent at the ledger transition, and the vote insert
    additionally ignores duplicates so a retry can never add a second vote.
    """
    meta = db.execute(
        "SELECT trial_id,picks FROM packing_decision_meta WHERE decision_id=?",
        (record["decision_id"],),
    ).fetchone()
    if meta is None:
        return None
    found = db.execute("SELECT stopped_at FROM kit_trials WHERE trial_id=?",
                       (meta["trial_id"],)).fetchone()
    if found is None:
        return None
    if found["stopped_at"] is not None and record["created_at"] >= found["stopped_at"]:
        return None
    picks = json.loads(meta["picks"])
    pick = next((entry for entry in picks if entry["item_id"] == record["item_id"]), None)
    if pick is None:
        return None
    entries = (("score", 1), ("deposit", 1)) if pick["shared_top"] else ((pick["arm"], 2),)
    credited = []
    for arm, halves in entries:
        inserted = db.execute(
            "INSERT INTO kit_trial_votes(trial_id,commitment_id,arm,item_id,halves,created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(commitment_id,arm) DO NOTHING",
            (meta["trial_id"], record["commitment_id"], arm, record["item_id"], halves,
             record["updated_at"]),
        ).rowcount
        if inserted:
            credited.append({"arm": arm, "votes": display(halves)})
    return {"trial_id": meta["trial_id"], "arm": pick["arm"], "shared_top": pick["shared_top"],
            "votes": credited, "changed": bool(credited)}
