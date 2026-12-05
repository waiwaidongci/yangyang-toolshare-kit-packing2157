from concurrent.futures import ThreadPoolExecutor

from .domain_support import DatabaseCase

BASE = 1796292000
MARKET = "warehouse"
AUDIENCE = "build-night"


def kit(item_id, deposit, checkout_minutes, capacity=3):
    return {
        "item_id": item_id,
        "market": MARKET,
        "revision": 1,
        "capacity": capacity,
        "spec": {
            "tools": {"drill": 1},
            "groups": ["volunteer"],
            "substitutes": {},
            "available": [BASE - 100000, BASE + 100000],
            "deposit": deposit,
            "checkout_minutes": checkout_minutes,
        },
    }


def request(request_id, units=1):
    return {
        "request_id": request_id,
        "audience": AUDIENCE,
        "market": MARKET,
        "revision": 1,
        "valid_from": BASE - 10000,
        "valid_until": BASE + 100000,
        "units": units,
        "criteria": {
            "required": {"drill": 1},
            "use_interval": [BASE + 7200, BASE + 72000],
            "group": "volunteer",
            "max_deposit": 100,
            "substitution_limit": 0,
        },
    }


class RankingTrialCase(DatabaseCase):
    """alpha scores higher; beta asks for a lower deposit."""

    def setUp(self):
        super().setUp()
        self.call("publish-kit", kit("alpha", deposit=40, checkout_minutes=0))
        self.call("publish-kit", kit("beta", deposit=10, checkout_minutes=60, capacity=4))
        for number in range(1, 6):
            self.call("publish-event-needs", request(f"request-{number}"))
        self.call("start-ranking-trial", {"trial_id": "ab", "market": MARKET, "as_of": BASE})

    def order(self, decision_id, request_id="request-1", **changes):
        return self.call("recommend-kit", {
            "audience": AUDIENCE, "decision_id": decision_id, "request_id": request_id,
            "as_of": BASE, **changes,
        })

    def trial_order(self, decision_id, trial_id="ab", request_id="request-1", limit=2):
        return self.order(decision_id, request_id, trial_id=trial_id, limit=limit)

    def hold(self, decision_id, item_id, commitment_id, as_of=BASE):
        return self.call("hold-checkout", {
            "audience": AUDIENCE, "decision_id": decision_id, "item_id": item_id,
            "commitment_id": commitment_id, "as_of": as_of})

    def confirm(self, commitment_id, as_of):
        return self.call("confirm-checkout", {
            "audience": AUDIENCE, "commitment_id": commitment_id, "as_of": as_of})

    def result(self, trial_id="ab"):
        return self.call("ranking-trial", {"trial_id": trial_id})

    def stop(self, as_of):
        return self.call("stop-ranking-trial", {"trial_id": "ab", "as_of": as_of})


class OrderingTests(RankingTrialCase):
    def test_arms_offer_their_own_order_and_alternate_first_pick(self):
        first = self.trial_order("first")
        self.assertEqual(first["item_ids"], ["alpha", "beta"])
        self.assertEqual([c["trial_arm"] for c in first["candidates"]], ["score", "deposit"])
        self.assertEqual(self.result()["next_first_arm"], "deposit")

    def test_a_running_trial_keeps_regular_orders_on_the_baseline(self):
        self.assertEqual(self.order("regular")["item_ids"][0], "alpha")

    def test_stopped_trial_ranks_new_orders_by_the_vote_leader(self):
        self.trial_order("first", request_id="request-1")
        self.hold("first", "beta", "vote-beta")
        self.stop(BASE + 60)
        self.confirm("vote-beta", BASE + 120)
        regular = self.order("after", "request-2")
        self.assertEqual(regular["item_ids"][0], "beta")


class VoteTests(RankingTrialCase):
    def test_claimed_kit_votes_once_for_the_arm_that_offered_it(self):
        self.trial_order("d1", request_id="request-1")
        self.hold("d1", "alpha", "hold-a")
        self.confirm("hold-a", BASE + 10)
        self.assertEqual(self.result()["votes"], {"score": 1, "deposit": 0})

    def test_retrying_a_confirmation_never_adds_a_second_vote(self):
        self.trial_order("d1", request_id="request-1")
        self.hold("d1", "alpha", "hold-a")
        first = self.confirm("hold-a", BASE + 10)
        again = self.confirm("hold-a", BASE + 10)
        self.assertTrue(first["trial_vote"]["changed"])
        self.assertFalse(again["trial_vote"]["changed"])
        self.assertEqual(self.result()["votes"], {"score": 1, "deposit": 0})

    def test_identical_first_choices_split_the_vote(self):
        self.call("publish-kit", kit("gamma", deposit=5, checkout_minutes=0))
        decision = self.trial_order("shared", limit=1)
        self.assertEqual(decision["item_ids"], ["gamma"])
        self.assertTrue(decision["candidates"][0]["trial_shared_top"])
        self.hold("shared", "gamma", "hold-g")
        self.confirm("hold-g", BASE + 10)
        self.assertEqual(self.result()["votes"], {"score": 0.5, "deposit": 0.5})


class SettlementTests(RankingTrialCase):
    def test_late_claim_of_a_pre_stop_hold_counts_and_can_flip_the_policy(self):
        # Round one leads with the score arm, round two with the deposit arm.
        self.trial_order("d1", request_id="request-1")
        self.trial_order("d2", request_id="request-2")
        self.trial_order("d3", request_id="request-3")
        self.hold("d1", "alpha", "pre-alpha")
        self.hold("d2", "beta", "pre-beta-1")
        self.hold("d3", "beta", "pre-beta-2")
        self.confirm("pre-alpha", BASE + 10)
        self.stop(BASE + 100)
        self.assertEqual(self.result()["policy"], "score")
        self.confirm("pre-beta-1", BASE + 150)
        self.confirm("pre-beta-2", BASE + 160)
        flipped = self.result()
        self.assertEqual(flipped["votes"], {"score": 1, "deposit": 2})
        self.assertEqual((flipped["winner"], flipped["policy"]), ("deposit", "deposit"))
        regular = self.order("next", "request-4")
        self.assertEqual(regular["item_ids"][0], "beta")

    def test_a_hold_taken_after_the_stop_does_not_count_for_the_trial(self):
        self.trial_order("late", request_id="request-1")
        self.stop(BASE + 100)
        self.hold("late", "beta", "post-hold", as_of=BASE + 200)
        self.confirm("post-hold", BASE + 250)
        self.assertEqual(self.result()["votes"], {"score": 0, "deposit": 0})

    def test_issued_orders_keep_their_original_order_on_read_back(self):
        first = self.trial_order("first")
        self.assertEqual(first["item_ids"], ["alpha", "beta"])
        self.stop(BASE + 60)
        self.hold("first", "beta", "vote-beta")
        self.confirm("vote-beta", BASE + 120)
        self.assertEqual(self.order("next", "request-2")["item_ids"][0], "beta")
        stored = self.call("kit-recommendation", {"audience": AUDIENCE, "decision_id": "first"})
        self.assertEqual(stored["item_ids"], ["alpha", "beta"])


class TrialAdministrationTests(RankingTrialCase):
    def test_concurrent_trial_orders_alternate_the_first_pick(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.trial_order, ("c1", "c2")))
        self.assertEqual(self.result()["rounds"], 2)
        with self.app.storage.connection() as db:
            arms = [row["first_arm"] for row in db.execute(
                "SELECT first_arm FROM packing_decision_meta ORDER BY round_number")]
        self.assertEqual(sorted(arms), ["deposit", "score"])

    def test_only_one_trial_runs_per_market(self):
        self.rejected("start-ranking-trial",
                      {"trial_id": "second", "market": MARKET, "as_of": BASE},
                      "trial_active", 409)

    def test_stopping_is_idempotent_and_closes_trial_orders(self):
        first = self.stop(BASE + 60)
        again = self.stop(BASE + 60)
        self.assertTrue(first["changed"])
        self.assertFalse(again["changed"])
        self.rejected("recommend-kit", {
            "audience": AUDIENCE, "decision_id": "d", "request_id": "request-1",
            "as_of": BASE + 120, "trial_id": "ab"}, "trial_not_running", 409)

    def test_trial_market_must_match_the_request(self):
        other = {**request("request-9"), "market": "elsewhere"}
        self.call("publish-event-needs", other)
        self.rejected("recommend-kit", {
            "audience": AUDIENCE, "decision_id": "d", "request_id": "request-9",
            "as_of": BASE, "trial_id": "ab"}, "trial_market_conflict", 409)

    def test_starting_a_trial_twice_with_the_same_inputs_is_a_replay(self):
        start = {"trial_id": "ab", "market": MARKET, "as_of": BASE}
        replay = self.call("start-ranking-trial", start)
        self.assertFalse(replay["changed"])
