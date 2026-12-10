import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware"))
import pytest
import rrcfg
from rrcfg import parse, Policy, DEFAULT, attempts_first_hour

GOOD = "rev=4;slot=60;dur=0;sample=120;car=kddi,docomo,softbank;tiers=8/15/180,8/30/360,8/60/720,5/120/1440;mode=rr"


def cfg(s):
    c, e = parse(s)
    assert c is not None, e
    return c


# ---------------- parse -----------------
def test_default_parses_and_has_37_attempts():
    assert DEFAULT["rev"] == 0
    assert attempts_first_hour(DEFAULT["tiers"]) == 37


def test_good_full():
    c = cfg(GOOD)
    assert c["car"] == ("kddi", "docomo", "softbank")
    assert c["tiers"][0] == (8, 15, 180)
    assert c["crc"] == rrcfg.crc(GOOD)


def test_minimal_takes_defaults():
    c = cfg("rev=5;car=docomo")
    assert c["slot"] == 60 and c["car"] == ("docomo",) and c["tiers"] == DEFAULT["tiers"]


@pytest.mark.parametrize("s,why", [
    (None, "empty"),
    ("slot=60", "rev missing"),
    ("rev=1;slot=14", "slot"),
    ("rev=1;slot=121", "slot"),          # upper bound keeps uploads at least every 2 h
    ("rev=1;slot=1440", "slot"),
    ("rev=1;dur=337", "dur"),
    ("rev=1;dur=-1", "dur"),
    ("rev=1;sample=59", "sample"),
    ("rev=1;car=", "car empty"),
    ("rev=1;car=kddi,kddi", "duplicate carrier"),
    ("rev=1;car=rakuten", "unknown carrier"),
    ("rev=1;tiers=8/9/180", "interval"),    # below T3411
    ("rev=1;tiers=8/15/60", "rest"),
    ("rev=1;tiers=21/15/180", "cnt"),
    ("rev=1;tiers=8/15", "cnt/interval/rest"),
    ("rev=1;tiers=8/15/180,8/15/180,8/15/180,8/15/180,8/15/180", "1-4 tiers"),
    ("rev=1;tiers=20/10/180", "attempts/h"),  # signalling storm
    ("rev=1;tiers=1/10/3500,20/10/180", "attempts/h"),
    ("rev=1;mode=stop", "mode"),
    ("rev=1;slot=6O", "integer"),
    ("rev=1;slot=+60", "integer"),
    ("rev=1;foo=1", "unknown key"),
    ("rev=1;dur=2;slot=60;car=kddi,docomo,softbank", "one cycle"),
    ("rev=1;rev=2", "duplicate key"),
    ("rev=1;garbage", "bad item"),
    ("rev=1;" + "x" * 1100, "too long"),
])
def test_rejects(s, why):
    c, e = parse(s)
    assert c is None
    assert why in e


def test_dur_zero_and_bounds_ok():
    assert cfg("rev=1;dur=0")["dur"] == 0
    assert cfg("rev=1;dur=1;slot=20")["dur"] == 1
    assert cfg("rev=1;dur=3")["dur"] == 3
    assert cfg("rev=1;dur=336")["dur"] == 336
    assert cfg("rev=1;slot=15;sample=60")["slot"] == 15


def test_whitespace_and_trailing_semicolon():
    assert cfg(" rev=1 ; car = kddi , docomo ; ")["car"] == ("kddi", "docomo")


# ---------------- policy: offer / apply -----------------
def test_older_or_equal_rev_ignored():
    p = Policy()
    assert p.offer(cfg("rev=0"))[0] == "ignore"
    assert p.offer(cfg("rev=3"))[0] == "pending"
    assert p.offer(cfg("rev=3"))[0] == "ignore"      # same as pending
    assert p.offer(cfg("rev=2"))[0] == "ignore"


def test_pending_applies_at_boundary_and_goes_to_trial():
    p = Policy()
    p.offer(cfg("rev=3;car=docomo,softbank"))
    assert p.cur["rev"] == 0
    ev, changed = p.boundary()
    assert ("apply", 3) in ev and changed and p.trial
    assert p.rotation() == ["docomo", "softbank"]


def run_cycle(p, outcomes):
    """outcomes: {carrier: (registered, uploaded)} in rotation order"""
    evs = []
    for c in p.rotation():
        r, u = outcomes.get(c, (True, True))
        evs += p.record_slot(c, r, u)
    e, ch = p.boundary()
    return evs + e, ch


def test_trial_commits_when_all_carriers_register_and_upload():
    p = Policy()
    p.offer(cfg(GOOD))
    p.boundary()
    ev, ch = run_cycle(p, {})
    assert ("commit", 4) in ev and not ch
    assert p.lkg["rev"] == 4 and not p.trial


def test_kddi_only_on_kddi_less_sim_rolls_back():
    """the attack: KDDI-only tag on a SIM that cannot use KDDI"""
    p = Policy()
    p.offer(cfg(GOOD))
    p.boundary()
    run_cycle(p, {})                       # rev 4 committed
    p.offer(cfg("rev=9;car=kddi"))
    p.boundary()
    assert p.rotation() == ["kddi"]
    ev, ch = run_cycle(p, {"kddi": (False, True)})   # fallback upload works, KDDI never registers
    assert ("rollback", 9, 4) in ev and ch
    assert p.cur["rev"] == 4 and p.rotation() == ["kddi", "docomo", "softbank"]
    assert p.offer(cfg("rev=9;car=kddi"))[0] == "ignore"  # never again


def test_trial_needs_upload_too():
    p = Policy()
    p.offer(cfg("rev=2;car=docomo"))
    p.boundary()
    ev, _ = run_cycle(p, {"docomo": (True, False)})
    assert ("rollback", 2, 0) in ev


def test_no_quarantine_during_trial():
    p = Policy()
    p.offer(cfg("rev=2"))
    p.boundary()
    ev = p.record_slot("kddi", False, False) + p.record_slot("kddi", False, False)
    assert ev == [] and not p.quarantined


def test_auto_applies_now_and_commits_on_any_upload():
    p = Policy()
    assert p.offer(cfg("rev=2;mode=auto"))[0] == "apply_now"
    ev, ch = p.boundary(now_apply=True)
    assert ("apply", 2) in ev and ch and p.mode() == "auto" and p.cycle_len() == 1
    p.record_slot(None, False, True)
    ev, ch = p.boundary()
    assert ("commit", 2) in ev


def test_auto_without_any_upload_rolls_back():
    p = Policy()
    p.offer(cfg("rev=2;mode=auto"))
    p.boundary(now_apply=True)
    p.record_slot(None, False, False)
    ev, _ = p.boundary()
    assert ("rollback", 2, 0) in ev and p.mode() == "rr"


def test_pending_during_trial_waits_for_verdict():
    p = Policy()
    p.offer(cfg("rev=2"))
    p.boundary()                      # trial of 2
    p.offer(cfg("rev=3;car=docomo"))  # arrives mid-trial
    ev, _ = run_cycle(p, {})
    assert ("commit", 2) in ev and ("apply", 3) in ev and p.cur["rev"] == 3


def test_pending_older_than_lkg_after_rollback_is_dropped():
    p = Policy()
    p.offer(cfg("rev=5"))
    p.boundary()
    run_cycle(p, {})                  # lkg 5
    p.offer(cfg("rev=6;car=kddi"))
    p.boundary()
    ev, _ = run_cycle(p, {"kddi": (False, False)})
    assert ("rollback", 6, 5) in ev and p.cur["rev"] == 5


# ---------------- policy: quarantine -----------------
def committed():
    p = Policy()
    p.offer(cfg(GOOD))
    p.boundary()
    run_cycle(p, {})
    assert not p.trial
    return p


def test_quarantine_after_two_failed_slots_and_rebase():
    p = committed()
    ev, ch = run_cycle(p, {"softbank": (False, True)})
    assert ev == [] and not ch
    ev, ch = run_cycle(p, {"softbank": (False, True)})
    assert ("quarantine", "softbank") in ev and ch
    assert p.rotation() == ["kddi", "docomo"] and p.cycle_len() == 2


def test_one_success_resets_streak():
    p = committed()
    run_cycle(p, {"softbank": (False, True)})
    run_cycle(p, {})
    ev, _ = run_cycle(p, {"softbank": (False, True)})
    assert not p.quarantined


def test_all_quarantined_falls_back_to_auto():
    p = Policy()
    p.offer(cfg("rev=2;car=kddi"))
    p.boundary()
    run_cycle(p, {})                       # commit
    run_cycle(p, {"kddi": (False, True)})
    ev, ch = run_cycle(p, {"kddi": (False, True)})
    assert ("quarantine", "kddi") in ev and ch
    assert p.mode() == "auto" and p.rotation() == []


def test_new_config_clears_quarantine():
    p = committed()
    run_cycle(p, {"softbank": (False, True)})
    run_cycle(p, {"softbank": (False, True)})
    p.offer(cfg("rev=7"))
    p.boundary()
    assert p.rotation() == ["kddi", "docomo", "softbank"]


# ---------------- persistence -----------------
def test_roundtrip_and_corrupt_state():
    p = committed()
    p.rejected.add(9)
    q = Policy.from_dict(p.to_dict())
    assert q.lkg["rev"] == 4 and 9 in q.rejected and q.cur["rev"] == 4
    for bad in ({}, {"lkg": "rev=1;slot=999"}, {"lkg": None, "rejected": "x"}, {"rejected": ["a"]}):
        r = Policy.from_dict(bad)
        assert r.cur["rev"] == 0       # falls back to the built-in default


def test_trial_cut_by_reboot_is_rejected():
    """a config that crashes the device must not come back on every boot"""
    p = Policy()
    p.offer(cfg("rev=2"))
    p.boundary()
    q = Policy.from_dict(p.to_dict())
    assert q.cur["rev"] == 0 and not q.trial and q.dropped_trial == 2
    assert q.offer(cfg("rev=2"))[0] == "ignore"
    assert q.offer(cfg("rev=3"))[0] == "pending"


def test_committed_config_has_no_trial_mark():
    p = committed()
    assert "trial" not in p.to_dict()


def test_dense_later_tiers_rejected():
    c, e = parse("rev=1;tiers=1/10/3500,20/10/180")   # quiet first hour, storm afterwards
    assert c is None and "attempts/h" in e


def test_interval_must_fit_slot():
    c, e = parse("rev=1;slot=15;tiers=3/600/600")
    assert c is None and "1/3 slot" in e
    assert parse("rev=1;slot=15")[0] is not None   # default tiers fit a 15-min slot


def test_registered_but_no_upload_counts_as_failure():
    p = committed()
    run_cycle(p, {"docomo": (True, False)})
    ev, ch = run_cycle(p, {"docomo": (True, False)})
    assert ("quarantine", "docomo") in ev


def test_same_rev_new_content_reports():
    p = committed()
    act, why = p.offer(cfg("rev=4;car=docomo"))
    assert act == "ignore" and "raise rev" in why


# ---------------- round 2: unknown slots, release -----------------
def test_shared_outage_is_unknown_not_quarantine():
    """Harvest down for everyone: main records unknown, never record_slot -> no quarantine"""
    p = committed()
    for _ in range(5):
        for c in p.rotation():
            p.record_unknown(c)
        p.boundary()
    assert not p.quarantined and p.mode() == "rr"


def test_trial_with_unknown_slot_is_extended_then_commits():
    p = Policy()
    p.offer(cfg(GOOD))
    p.boundary()
    p.record_slot("kddi", True, True)
    p.record_unknown("docomo")                 # partial slot
    p.record_slot("softbank", True, True)
    ev, ch = p.boundary()
    assert ("extend", 4) in ev and p.trial and not ch
    ev, _ = run_cycle(p, {})
    assert ("commit", 4) in ev


def test_trial_extension_is_bounded():
    p = Policy()
    p.offer(cfg("rev=2;car=docomo"))
    p.boundary()
    for _ in range(rrcfg.TRIAL_EXTEND_MAX):
        p.record_unknown("docomo")
        ev, _ = p.boundary()
        assert ("extend", 2) in ev
    p.record_unknown("docomo")
    ev, _ = p.boundary()
    assert ("rollback", 2, 0) in ev


def test_definite_failure_beats_unknown():
    p = Policy()
    p.offer(cfg(GOOD))
    p.boundary()
    p.record_slot("kddi", False, True)
    p.record_unknown("docomo")
    p.record_slot("softbank", True, True)
    ev, _ = p.boundary()
    assert ("rollback", 4, 0) in ev


def test_quarantine_released_after_some_cycles():
    p = committed()
    run_cycle(p, {"softbank": (False, True)})
    run_cycle(p, {"softbank": (False, True)})
    assert "softbank" in p.quarantined
    released = False
    for i in range(rrcfg.RELEASE_AFTER):
        ev, ch = run_cycle(p, {})
        if ("release", "softbank") in ev:
            released = True
            assert ch and i == rrcfg.RELEASE_AFTER - 1
    assert released and p.rotation() == ["kddi", "docomo", "softbank"]


# ---------------- reject causes -----------------
@pytest.mark.parametrize("reply,cause", [
    ("3,3,6322,06F02501,7,0,15", 15),     # new reject with TAC
    ("3,3,,,,0,15", 15),                  # the modem repeating an earlier reject
    ("3,3,6320,06E9D704,7,0,7", 7),
    ("3,5,632C,06612614,7", None),        # registered
    ("3,2", None),                        # searching
    ("3,3,6322,06F02501,7,1,15", None),   # cause type 1 is not EMM
    ("3,3,6322,06F02501,7,0,x", None),
    ("", None),
    (None, None),
])
def test_reject_cause(reply, cause):
    assert rrcfg.reject_cause(reply) == cause


@pytest.mark.parametrize("cause,cls", [
    (3, "sim"), (6, "sim"), (7, "sim"), (8, "sim"),
    (11, "plmn"), (14, "plmn"),
    (15, "retry"), (12, "retry"), (13, "retry"), (22, "retry"), (None, "retry"),
])
def test_reject_class(cause, cls):
    assert rrcfg.reject_class(cause) == cls


def test_quarantine_now_skips_carrier_from_next_cycle_and_releases_later():
    p = committed()
    assert p.quarantine_now("softbank") == [("quarantine", "softbank")]
    assert p.quarantine_now("softbank") == []          # once
    ev, ch = run_cycle(p, {"softbank": (False, True)})
    assert ch and p.rotation() == ["kddi", "docomo"]
    released = False
    for _ in range(rrcfg.RELEASE_AFTER):
        ev, ch = run_cycle(p, {})
        released = released or ("release", "softbank") in ev
    assert released and p.rotation() == ["kddi", "docomo", "softbank"]


def test_quarantine_now_not_during_trial_or_auto():
    p = Policy()
    p.offer(cfg(GOOD))
    p.boundary()
    assert p.trial and p.quarantine_now("softbank") == []
    assert committed().quarantine_now(None) == []
