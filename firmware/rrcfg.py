# Remote configuration for the carrier round-robin meter (runs on MicroPython and CPython).
# The config comes from the SIM tag "rr_cfg" via the SORACOM Air metadata service, e.g.
#   rev=4;slot=60;dur=0;sample=120;car=kddi,docomo,softbank;tiers=8/15/180,8/30/360,8/60/720;mode=rr
# Nothing here touches hardware: time and outcomes are passed in, so it can be unit-tested on a PC.
try:
    import binascii
    _crc32 = binascii.crc32
except Exception:      # port without crc32: a simple FNV-1a is enough to tell configs apart in logs
    def _crc32(b):
        h = 0x811C9DC5
        for x in b:
            h = ((h ^ x) * 0x01000193) & 0xFFFFFFFF
        return h

CARRIER_PLMN = {"kddi": "44051", "docomo": "44010", "softbank": "44020"}
KEYS = ("rev", "slot", "dur", "sample", "car", "tiers", "mode")
DEFAULT_STR = ("rev=0;slot=60;dur=0;sample=120;car=kddi,docomo,softbank;"
               "tiers=8/15/180,8/30/360,8/60/720;mode=rr")

# Hard limits. They are part of the code on purpose: no tag can loosen them.
MAX_LEN = 1024
SLOT_MIN = (15, 120)          # minutes. The upper bound caps the time between upload attempts
DUR_H = (1, 336)              # hours, or 0 = no end
SAMPLE_S = (60, 3600)
TIER_COUNT = (1, 4)
TIER_CNT = (1, 20)
TIER_INTERVAL = (10, 600)     # >= 3GPP T3411 (10 s)
TIER_REST = (180, 7200)
MAX_ATTEMPTS_PER_HOUR = 40
QUARANTINE_AFTER = 2          # whole slots in a row that failed on that carrier
RELEASE_AFTER = 8             # cycles a quarantined carrier sits out before it is tried again
TRIAL_EXTEND_MAX = 2          # cycles a trial may be extended when some slots could not be judged
SIM_RECHECK_S = 6 * 3600      # after a SIM reject: wait this long, then re-initialise the SIM and try once

# EMM reject causes (3GPP TS 24.301 Annex A) sorted by what a retry can achieve.
# SIM: the UE treats the USIM as invalid for EPS until power-off or UICC removal, on every network
# (#3 illegal UE, #6 illegal ME, #7 EPS services not allowed, #8 EPS and non-EPS not allowed).
# PLMN: this network will not take the subscriber, other networks may
# (#11 PLMN not allowed, #14 EPS services not allowed in this PLMN).
# Everything else (#15 no suitable cells in TA, #12, #13, #22 congestion, ...) may pass on a retry.
REJECT_SIM = (3, 6, 7, 8)
REJECT_PLMN = (11, 14)


def reject_cause(reply):
    """EMM cause of an AT+CEREG? reply in mode 3 (n,stat,tac,ci,act,cause_type,cause), or None.
    Only stat 3 (denied) with cause type 0 (EMM) counts; the TAC may be empty when the modem
    repeats an earlier reject."""
    f = [x.strip() for x in (reply or "").split(",")]
    if len(f) != 7 or f[1] != "3" or f[5] != "0":
        return None
    try:
        return int(f[6])
    except ValueError:
        return None


def reject_class(cause):
    """'sim' (stop on every carrier), 'plmn' (skip this carrier) or 'retry' (back off and retry).
    None (no cause) is 'retry'."""
    if cause in REJECT_SIM:
        return "sim"
    if cause in REJECT_PLMN:
        return "plmn"
    return "retry"


def crc(s):
    return "%08x" % (_crc32(s.encode()) & 0xFFFFFFFF)


def _int(v, lo, hi, name):
    try:
        n = int(v)
    except Exception:
        raise ValueError("%s not an integer" % name)
    if str(n) != v.strip():
        raise ValueError("%s not an integer" % name)
    if n < lo or n > hi:
        raise ValueError("%s out of range %d-%d" % (name, lo, hi))
    return n


def attempt_times(tiers, horizon=6 * 3600):
    """Nominal start times of attach attempts when every attempt fails at once."""
    out = []
    t = 0
    i = 0
    while t < horizon:
        cnt, interval, rest = tiers[min(i, len(tiers) - 1)]
        for _ in range(cnt):
            if t >= horizon:
                break
            out.append(t)
            t += interval
        t += rest
        i += 1
    return out


def max_attempts_per_hour(tiers):
    """Worst sliding one-hour window over the first 6 hours (tiers can be dense later on)."""
    ts = attempt_times(tiers)
    best = 0
    j = 0
    for i in range(len(ts)):
        while ts[i] - ts[j] >= 3600:
            j += 1
        best = max(best, i - j + 1)
    return best


def attempts_first_hour(tiers):
    return len([t for t in attempt_times(tiers, 3600)])


def parse(s):
    """Return (cfg, None) or (None, reason). All or nothing: one bad field rejects the whole tag."""
    try:
        if s is None:
            return None, "empty"
        if len(s) > MAX_LEN:
            return None, "too long"
        kv = {}
        for part in s.strip().split(";"):
            if not part.strip():
                continue
            if "=" not in part:
                return None, "bad item %s" % part[:20]
            k, v = part.split("=", 1)
            k = k.strip()
            if k not in KEYS:
                return None, "unknown key %s" % k[:20]
            if k in kv:
                return None, "duplicate key %s" % k
            kv[k] = v.strip()
        if "rev" not in kv:
            return None, "rev missing"
        base = _defaults()
        for k in KEYS:
            if k not in kv:
                kv[k] = base[k]
        cfg = {"rev": _int(kv["rev"], 0, 10 ** 9, "rev"),
               "slot": _int(kv["slot"], SLOT_MIN[0], SLOT_MIN[1], "slot")}
        d = _int(kv["dur"], 0, DUR_H[1], "dur")
        if d != 0 and d < DUR_H[0]:
            raise ValueError("dur out of range")
        cfg["dur"] = d
        cfg["sample"] = _int(kv["sample"], SAMPLE_S[0], SAMPLE_S[1], "sample")
        car = [c.strip() for c in kv["car"].split(",") if c.strip()]
        if not car:
            raise ValueError("car empty")
        for c in car:
            if c not in CARRIER_PLMN:
                raise ValueError("unknown carrier %s" % c[:12])
        if len(set(car)) != len(car):
            raise ValueError("duplicate carrier")
        cfg["car"] = tuple(car)
        if d and d * 60 < cfg["slot"] * len(car):
            raise ValueError("dur shorter than one cycle")   # a trial must finish before the end
        tiers = []
        for t in kv["tiers"].split(","):
            f = t.strip().split("/")
            if len(f) != 3:
                raise ValueError("tier needs cnt/interval/rest")
            tiers.append((_int(f[0], TIER_CNT[0], TIER_CNT[1], "tier cnt"),
                          _int(f[1], TIER_INTERVAL[0], TIER_INTERVAL[1], "tier interval"),
                          _int(f[2], TIER_REST[0], TIER_REST[1], "tier rest")))
        if not (TIER_COUNT[0] <= len(tiers) <= TIER_COUNT[1]):
            raise ValueError("1-4 tiers")
        if max_attempts_per_hour(tiers) > MAX_ATTEMPTS_PER_HOUR:
            raise ValueError("more than %d attempts/h" % MAX_ATTEMPTS_PER_HOUR)
        for cnt, interval, rest in tiers:
            if interval * 3 > cfg["slot"] * 60:   # one attempt must fit well inside a slot
                raise ValueError("tier interval longer than 1/3 slot")
        cfg["tiers"] = tuple(tiers)
        if kv["mode"] not in ("rr", "auto"):
            raise ValueError("mode must be rr or auto")
        cfg["mode"] = kv["mode"]
        cfg["src"] = s.strip()
        cfg["crc"] = crc(cfg["src"])
        return cfg, None
    except ValueError as e:
        return None, str(e)
    except Exception as e:
        return None, "parse error %s" % repr(e)[:40]


def _defaults():
    kv = {}
    for part in DEFAULT_STR.split(";"):
        k, v = part.split("=", 1)
        kv[k] = v
    return kv


DEFAULT, _err = parse(DEFAULT_STR)
assert DEFAULT is not None, _err


class Policy:
    """Which config runs, and when it may change.

    - A new rev is held as pending and applied at the next cycle boundary
      (mode=auto applies at once: it only stops fixing carriers, it never stops measuring).
    - An applied config is on trial for one cycle: every carrier must register and upload.
      Otherwise it is rolled back to the last known good (LKG) config and its rev is never used again.
    - Under a confirmed config, a carrier that fails a whole slot QUARANTINE_AFTER times in a row
      leaves the rotation for RELEASE_AFTER cycles. With no carrier left the meter runs in auto mode.
    - A slot that cannot be judged (partial slot, upload outage on every network) is "unknown":
      it neither counts against the carrier nor fails a trial; the trial is extended instead.
    """

    def __init__(self, lkg=None, rejected=None):
        self.lkg = lkg or DEFAULT
        self.cur = self.lkg
        self.trial = False
        self.rejected = set(rejected or ())
        self.pending = None
        self.dropped_trial = None
        self._reset_cycle()
        self.streak = {}
        self.quarantined = set()
        self.q_age = {}
        self.extended = 0
        self._last_rot = tuple(self.rotation())

    def _reset_cycle(self):
        self.seen_reg = set()
        self.seen_up = set()
        self.failed = set()
        self.unknown = set()
        self.any_up = False

    def _clear_quarantine(self):
        self.quarantined = set()
        self.q_age = {}
        self.streak = {}

    # ---- persistence -------------------------------------------------
    def to_dict(self):
        d = {"lkg": self.lkg["src"], "rejected": sorted(self.rejected)}
        if self.trial:
            d["trial"] = self.cur["rev"]   # still set at the next boot = the trial did not survive
        return d

    @classmethod
    def from_dict(cls, d):
        lkg = None
        try:
            lkg, _ = parse(d.get("lkg"))
        except Exception:
            lkg = None
        rej = []
        try:
            rej = [int(x) for x in d.get("rejected", [])][-50:]
        except Exception:
            rej = []
        dropped = None
        try:
            if d.get("trial") is not None:
                dropped = int(d["trial"])
                rej.append(dropped)
        except Exception:
            dropped = None
        p = cls(lkg, rej)
        p.dropped_trial = dropped
        return p

    # ---- queries -----------------------------------------------------
    def rotation(self):
        return [c for c in self.cur["car"] if c not in self.quarantined]

    def mode(self):
        if self.cur["mode"] == "auto" or not self.rotation():
            return "auto"
        return "rr"

    def cycle_len(self):
        return 1 if self.mode() == "auto" else len(self.rotation())

    # ---- inputs ------------------------------------------------------
    def offer(self, cfg):
        """A config read from the tag. Returns (action, reason)."""
        top = max(self.cur["rev"], self.lkg["rev"])
        if self.pending:
            top = max(top, self.pending["rev"])
        if cfg["rev"] in self.rejected:
            return "ignore", "rev %d was rolled back before" % cfg["rev"]
        if cfg["rev"] == self.cur["rev"] and cfg["crc"] != self.cur["crc"]:
            return "ignore", "rev %d already used with other content: raise rev" % cfg["rev"]
        if cfg["rev"] <= top:
            return "ignore", "rev %d not newer than %d" % (cfg["rev"], top)
        self.pending = cfg
        if cfg["mode"] == "auto":
            return "apply_now", "mode=auto"
        return "pending", "applies at next cycle"

    def record_slot(self, carrier, registered, uploaded):
        """Outcome of one finished slot. carrier is None in auto mode."""
        events = []
        if uploaded:
            self.any_up = True
        if carrier is None:
            return events
        if registered:
            self.seen_reg.add(carrier)
            if uploaded:
                self.seen_up.add(carrier)
        if registered and uploaded:
            self.streak[carrier] = 0
            return events
        self.failed.add(carrier)
        if not self.trial:
            self.streak[carrier] = self.streak.get(carrier, 0) + 1
            if self.streak[carrier] >= QUARANTINE_AFTER and carrier not in self.quarantined:
                self.quarantined.add(carrier)
                self.q_age[carrier] = 0
                events.append(("quarantine", carrier))
        return events

    def quarantine_now(self, carrier):
        """The network refused the subscriber on this carrier (not a transient reject): skip it
        from the next cycle without waiting for QUARANTINE_AFTER failed slots. It comes back after
        RELEASE_AFTER cycles like any quarantined carrier. During a trial the failed slot rolls
        the config back instead."""
        if carrier is None or self.trial or carrier in self.quarantined:
            return []
        self.quarantined.add(carrier)
        self.q_age[carrier] = 0
        self.streak[carrier] = QUARANTINE_AFTER
        return [("quarantine", carrier)]

    def record_unknown(self, carrier):
        """A slot whose outcome says nothing about the carrier."""
        if carrier is not None:
            self.unknown.add(carrier)

    def boundary(self, now_apply=False):
        """Call at a cycle boundary (or with now_apply=True for an immediate apply).
        Returns (events, changed). changed means rotation or config changed: rebase the schedule."""
        events = []
        changed = False
        if self.trial and not now_apply:
            if self.cur["mode"] == "auto":
                good = self.any_up
            else:
                need = self.cur["car"]
                good = all(c in self.seen_reg and c in self.seen_up for c in need)
            undecided = (self.cur["mode"] != "auto" and not self.failed
                         and self.extended < TRIAL_EXTEND_MAX)
            if good:
                self.lkg = self.cur
                self.trial = False
                events.append(("commit", self.cur["rev"]))
            elif undecided:
                self.extended += 1
                events.append(("extend", self.cur["rev"]))
            else:
                self.rejected.add(self.cur["rev"])
                events.append(("rollback", self.cur["rev"], self.lkg["rev"]))
                self.cur = self.lkg
                self.trial = False
                self._clear_quarantine()
                changed = True
        elif not self.trial:
            for c in list(self.quarantined):
                self.q_age[c] = self.q_age.get(c, 0) + 1
                if self.q_age[c] > RELEASE_AFTER:   # the cycle it was quarantined in does not count
                    self.quarantined.discard(c)
                    self.q_age.pop(c, None)
                    self.streak[c] = 0
                    events.append(("release", c))
        if self.pending and (now_apply or not self.trial):
            p = self.pending
            self.pending = None
            if p["rev"] not in self.rejected and p["rev"] > self.lkg["rev"]:
                self.cur = p
                self.trial = True
                self.extended = 0
                self._clear_quarantine()
                events.append(("apply", p["rev"]))
                changed = True
        rot = tuple(self.rotation())
        if rot != self._last_rot:      # quarantine during the cycle takes effect here
            changed = True
            self._last_rot = rot
        self._reset_cycle()
        return events, changed
