# Carrier round-robin meter (P1, v4.4). Runs standalone from main.py, with rrcfg.py beside it.
# Every slot: fix one carrier with AT+COPS=1,2,"PLMN",7 using a tiered backoff, measure every
# SAMPLE s with AT (PPP down), and at the slot change upload to Harvest Data / Files.
# v4: remote config from the SIM tag "rr_cfg" (metadata service, read once per upload),
# trial + rollback of new configs, carrier quarantine, hard rate limits, watchdog,
# schedule resume after a reset, no default end (measurement never stops on its own).
# v4.1: sample records carry "type": "sample", and cereg/eci/pci are numbers (flat rows for SQL);
# settings are read before they are set: AT+COPS=0 (boot, upload fallback, auto mode),
# AT+IFC and the AT+CEREG mode are sent only when the modem holds a different value;
# boot logs the SIM state (AT+CPIN?) and the registration found before anything is set,
# and fixes the attach APN/auth (AT+CGDCONT/AT+CGAUTH) only when they differ.
# A tier rest starts with AT+COPS=2 so the modem stops attaching on its own; no_service samples
# keep the raw AT+CESQ / AT+CPSI? answers.
# v4.2: the AT+CEREG? reply is told apart from unsolicited +CEREG lines read in the same answer
# (a URC taken as the reply made a finished registration look like no outcome); a poll with no
# reply line is not an outcome; an attempt in progress waits up to 180 s (the AT+COPS wait).
# v4.3: reject causes decide what a retry may do: a SIM reject (#3/#6/#7/#8) stops attempts on
# every carrier for SIM_RECHECK_S, then the SIM is re-initialised and tried once; a PLMN reject
# (#11/#14) quarantines that carrier at once; other causes keep the tiered backoff. Registered
# without an IP address counts as registered (measure on, no re-attach). 0-5 s random delay
# before the modem is powered at boot.
# v4.4: data goes to the Unified Endpoint (uni.soracom.io) instead of harvest.soracom.io; the
# same JSON body, batch write and custom timestamp work there. A 207 reply (another destination
# on the group failed) is judged by the Harvest Data code inside it (harvest_code()).
# v4.4: sample records carry "sinr", the <RSSNR> field of AT+CPSI? (serving-cell reference signal
# SNR; the SIMCom manual gives no unit, the values read as dB). cpsi_raw keeps the raw fields.
# v4.5: sample records also carry "earfcn", "tac", "dlbw"/"ulbw" (the bandwidth fields of
# AT+CPSI? as the modem reports them), "rrc" (AT+CSCON?: 0 idle, 1 connected) and "rev" (the
# config revision the sample was taken under), so samples can be compared per channel and per
# test condition. parse_cpsi_lte() / parse_cscon() do the parsing.
import time
print("BOOT WAIT 10s (Ctrl-C to stop)")
time.sleep(10)
import machine
from machine import WDT, Timer

# ---- watchdog first: fed by a timer while the main loop shows signs of life -------------
HB_STALE_MS = 15 * 60 * 1000
HB = [time.ticks_ms()]
def hb(): HB[0] = time.ticks_ms()
wdt = WDT(timeout=8000)
def _feed(_t):
    if time.ticks_diff(time.ticks_ms(), HB[0]) < HB_STALE_MS:
        wdt.feed()
_wdt_timer = Timer(period=2000, mode=Timer.PERIODIC, callback=_feed)

try:
    import microcat1, socket, json, gc, os, random
    from machine import UART, ADC, Pin
    import rrcfg
except Exception as _ex:      # broken install: keep retrying instead of sitting in the REPL
    print("IMPORT FAIL", repr(_ex)); time.sleep(30); machine.reset()

VERSION = "v4.5"
CUR_REV = [None]   # config rev in force, stamped on samples
CFG_FILE = "cfg.json"
RUN_FILE = "run.json"
BOOT_FILE = "boots.json"
OUTCOME_MAX = 180           # an attempt in progress (CEREG 2) is not interrupted for up to this
                            # (beyond one 3GPP attach cycle, 5 x T3410 + 4 x T3411 = 115 s, and equal to
                            # the AT+COPS wait), nor past the slot deadline
JITTER = 0.1
LOG_MAX_BYTES = 32 * 1024
BATCH_MAX = 200
CLOCK_JUMP_S = 120
random.seed(int.from_bytes(os.urandom(4), "little"))

LOG = []
_log_bytes = [0]
def log(*a):
    s = "%s %s" % (now_iso(), " ".join(str(x) for x in a))
    print(s); LOG.append(s); _log_bytes[0] += len(s) + 1
    while _log_bytes[0] > LOG_MAX_BYTES and LOG:
        _log_bytes[0] -= len(LOG.pop(0)) + 1

def log_clear():
    LOG.clear(); _log_bytes[0] = 0

def cap_batch(b):
    return b[-BATCH_MAX:] if len(b) > BATCH_MAX else b

m = None
u = None
def modem_init():
    global m, u
    m = microcat1.modem()
    m.active(True)   # power on (GPIO reset on boot cuts the modem SMPS) or reset if already on
    u = UART(1, 115200, flow=0, timeout=50)

_base = None  # (epoch_s, ticks_ms) from network time
JUMP = [0]      # seconds the clock jumped by (0 = none)
def epoch():
    if _base is None: return 0
    return _base[0] + time.ticks_diff(time.ticks_ms(), _base[1]) // 1000

_last_ts = [0]
def ts():
    # unique, monotonic epoch ms (Harvest Data drops entries with identical timestamps)
    if _base is None: return 0
    t = _base[0] * 1000 + time.ticks_diff(time.ticks_ms(), _base[1])
    if t <= _last_ts[0]: t = _last_ts[0] + 1
    _last_ts[0] = t
    return t

def now_iso():
    e = epoch()
    if not e: return "t+%d" % (time.ticks_ms() // 1000)
    t = time.gmtime(e - (946684800 if time.gmtime(0)[0] == 2000 else 0) + 9 * 3600)
    return "%02d-%02d %02d:%02d:%02d" % (t[1], t[2], t[3], t[4], t[5])

FLOW = [0]
def at(c, w=3000, done=(b"\r\nOK\r\n", b"ERROR")):
    hb()
    u.init(115200, flow=FLOW[0], timeout=50)   # never use CTS on our side: writes must not block
    while u.any(): u.read()
    u.write(c + "\r\n"); b = b""; t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < w:
        d = u.read()
        if d:
            b += d
            if any(x in b for x in done): break
        else:
            time.sleep_ms(20)
    try:
        return b.decode("utf-8", "ignore").replace("\r", "")
    except Exception:
        return bytes(x for x in b if x < 0x80).decode().replace("\r", "")

def field(resp, head):
    for line in resp.split("\n"):
        if line.startswith(head): return line[len(head):].strip()
    return None

def cereg_reply(resp):
    """The reply line of AT+CEREG?, skipping unsolicited +CEREG lines that arrived in the
    same read. A URC has no leading <n> (one field fewer): taken as the reply, it puts the
    TAC where the state belongs, and a finished registration looked like no outcome.
    Reply: n,stat[,tac,ci,act[,cause_type,cause]] = 2, 5 or 7 fields."""
    rep = None
    for line in resp.split("\n"):
        if line.startswith("+CEREG:"):
            f = line[7:].strip()
            if f.count(",") in (1, 4, 6): rep = f
    return rep

def sync_time():
    """Network time from the modem. A plausible year only (the modem's own default clock
    must never be taken). A jump against our running clock is flagged for a schedule rebase."""
    global _base
    c = field(at("AT+CCLK?"), "+CCLK:")
    try:
        c = c.strip('"'); d, t = c.split(",")
        yy, mo, dd = [int(x) for x in d.split("/")]
        if yy < 24 or yy > 40: return False
        hh, mi, ss = [int(x) for x in t[:8].split(":")]
        e = time.mktime((2000 + yy, mo, dd, hh, mi, ss, 0, 0))
        if time.gmtime(0)[0] == 2000: e += 946684800
        before = epoch()
        _base = (e, time.ticks_ms())
        if before and abs(e - before) > CLOCK_JUMP_S:
            JUMP[0] = e - before; log("CLOCK_JUMP", e - before, "s")
        return True
    except Exception:
        return False

def reg_state():
    st = cereg_full()
    try: return st.split(",")[1]
    except Exception: return "?"

def on_plmn(plmn):
    """registered AND on the requested network (a stale registration elsewhere does not count)"""
    if reg_state() not in ("1", "5"): return False
    return ('"%s"' % plmn) in (field(at("AT+COPS?"), "+COPS:") or "")

def wait_reg(timeout_s):
    t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < timeout_s * 1000:
        s = reg_state()
        if s in ("1", "5"): return True, time.ticks_diff(time.ticks_ms(), t)
        time.sleep(2)
    return False, time.ticks_diff(time.ticks_ms(), t)

# ---- hard cap on attach requests (ticks based: immune to clock jumps) --------------------
ATT_TICKS = []
def _att_prune():
    now = time.ticks_ms()
    while ATT_TICKS and time.ticks_diff(now, ATT_TICKS[0]) >= 3600 * 1000: ATT_TICKS.pop(0)
def attempt_slot_free():
    _att_prune(); return len(ATT_TICKS) < rrcfg.MAX_ATTEMPTS_PER_HOUR
def note_attach():
    _att_prune(); ATT_TICKS.append(time.ticks_ms())

def cops_auto(wait_s):
    note_attach()        # counted, never blocked: auto selection is the way back to the network
    at("AT+COPS=0", 180000); return wait_reg(wait_s)[0]

SIM_HOLD = [0]   # epoch until which a SIM reject holds every attempt (0 = none)

def hold_sim(cause):
    """A SIM reject: no attach on any carrier until SIM_RECHECK_S (+-JITTER) has passed."""
    d = int(rrcfg.SIM_RECHECK_S * (1 + JITTER * (2 * random.getrandbits(16) / 65535 - 1)))
    SIM_HOLD[0] = epoch() + d
    log("SIM_REJECT cause", cause, "no attempts on any carrier for", d, "s")

def sim_held():
    """True while a SIM reject holds every attempt. When the hold is over the SIM is
    re-initialised once (AT+CFUN=0 -> 1, which the modem treats like a power cycle) so that
    a SIM made active again in the meantime can attach without a visit to the device."""
    if not SIM_HOLD[0]: return False
    if epoch() < SIM_HOLD[0]: return True
    SIM_HOLD[0] = 0
    log("SIM hold over: re-initialising the SIM to try again")
    note_attach(); at("AT+CFUN=0", 15000); time.sleep(1); at("AT+CFUN=1", 15000); wait_sim(10)
    return False

def boot_reject():
    """EMM cause of a reject left from the attach at boot, or None. Mode 3 is set only when
    the modem is in another mode (read before set); the cause shows in the reply either way."""
    st = cereg_full()
    if st.split(",")[0].strip() != "3":
        at("AT+CEREG=3"); st = cereg_full()
    return rrcfg.reject_cause(st)

def ensure_auto(wait_s):
    """Read before set. A modem already in automatic mode keeps its cached network;
    AT+COPS=0 is sent only when a manual selection (or an unreadable mode) is left over.
    The state found is logged as is (registration and the network the modem is on)."""
    cops = field(at("AT+COPS?"), "+COPS:") or ""
    mode = cops.split(",")[0].strip()
    st = reg_state()
    if mode == "0":
        log("COPS already auto", cops, "CEREG", st)
        return wait_reg(wait_s)[0]
    log("COPS mode", mode or "?", "-> auto", cops, "CEREG", st)
    return cops_auto(wait_s)

APN, PPP_USER, PPP_KEY = "soracom.io", "sora", "sora"   # CHAP (CGAUTH type 2)

def _cid1(cmd):
    """The CID 1 line of AT+CGDCONT? / AT+CGAUTH? without its header, or ''."""
    head = cmd[2:-1] + ": 1,"
    for line in at(cmd).split("\n"):
        if line.startswith(head): return line[len(head) - 2:].strip()
    return ""

def ensure_pdp():
    """Read before set: the attach APN and its auth, compared the way microcat1 connect()
    compares them (so connect() finds nothing to change later). A config left by another
    SIM would otherwise block the attach, and with it network time and the first upload,
    which is the only other place that fixes it. Written with the radio off, as the
    library does; nothing is sent when both already match."""
    ctx = _cid1("AT+CGDCONT?"); f = ctx.split(",")
    ctx_ok = len(f) > 2 and f[1].strip() == '"IP"' and f[2].strip() == '"%s"' % APN
    auth = _cid1("AT+CGAUTH?"); a = auth.split(",")
    auth_ok = (len(a) > 3 and a[1].strip() == "2" and a[2].strip() == '"%s"' % PPP_USER
               and a[3].strip() == '"%s"' % PPP_KEY)
    if ctx_ok and auth_ok:
        log("PDP kept APN", APN); return False
    log("PDP fix", "ctx" if not ctx_ok else "", "auth" if not auth_ok else "", "was", ctx or "-")
    note_attach()        # CFUN=1 below attaches again
    at("AT+CFUN=4", 15000)
    if not ctx_ok: at('AT+CGDCONT=1,"IP","%s"' % APN)
    if not auth_ok: at("AT+CGAUTH=1,2,%s,%s" % (PPP_KEY, PPP_USER))   # library order: key, user
    at("AT+CFUN=1", 15000)
    wait_sim(10)
    return True

def wait_sim(timeout_s=10):
    """Boot diagnostics only (read, never set): SIM state until READY or timeout_s."""
    t = time.ticks_ms(); st = "?"
    while True:
        r = at("AT+CPIN?", 5000)
        st = field(r, "+CPIN:") or (r.strip().split("\n")[-1][-40:] if r.strip() else "no answer")
        if st == "READY" or time.ticks_diff(time.ticks_ms(), t) >= timeout_s * 1000: break
        time.sleep_ms(500)
    log("SIM", st, "after", time.ticks_diff(time.ticks_ms(), t), "ms")
    return st

def vsys():
    a = ADC(Pin(43)); a.read_u16()
    return round(sum(a.read_u16() for _ in range(8)) / 8 * 3.3 / 65535 * 3, 3)

def num(s):
    """Integer field of a modem response, or None (keeps the Harvest/SQL column numeric)."""
    try: return int(s)
    except Exception: return None

def sample(target):
    r = {"time": ts(), "type": "sample", "target": target}
    st = reg_state(); r["cereg"] = num(st)
    imsi = ""
    for line in at("AT+CIMI").split("\n"):
        if line.strip().isdigit(): imsi = line.strip()
    r["imsi4"] = imsi[-4:]
    if st not in ("1", "5"):
        r["status"] = "no_service"
        # raw only (kept out of rsrp/band so per-carrier figures stay registered-only)
        r["cesq_raw"] = field(at("AT+CESQ"), "+CESQ:") or ""
        r["cpsi_raw"] = (field(at("AT+CPSI?"), "+CPSI:") or "")[:80]
        r["vsys"] = vsys(); return r
    cops = field(at("AT+COPS?"), "+COPS:") or ""
    p = cops.split(",")
    r["plmn"] = p[2].strip('"') if len(p) > 2 else None
    cesq = (field(at("AT+CESQ"), "+CESQ:") or "").split(",")
    try:
        rq, rp = int(cesq[4]), int(cesq[5])
        r["rsrp"] = rp - 141 if rp != 255 else None
        r["rsrq"] = rq * 0.5 - 20 if rq != 255 else None
    except Exception:
        pass
    try:
        csq = int((field(at("AT+CSQ"), "+CSQ:") or "99").split(",")[0])
        r["rssi"] = -113 + 2 * csq if csq != 99 else None
    except Exception:
        pass
    r.update(parse_cpsi_lte(field(at("AT+CPSI?"), "+CPSI:") or ""))
    r["rrc"] = parse_cscon(field(at("AT+CSCON?"), "+CSCON:") or "")
    r["vsys"] = vsys()
    if CUR_REV[0] is not None: r["rev"] = CUR_REV[0]
    return r

def parse_cscon(s):
    """RRC state of an AT+CSCON? reply (3GPP TS 27.007: <n>,<mode>): 0 idle, 1 connected,
    None when unreadable."""
    f = [x.strip() for x in s.split(",")]
    if len(f) < 2 or f[1] not in ("0", "1"):
        return None
    return int(f[1])

def parse_cpsi_lte(s):
    """Serving-cell fields of an LTE AT+CPSI? reply (SIM767XX manual 4.2.6):
    LTE,<op mode>,<MCC>-<MNC>,<TAC hex>,<SCellID>,<PCellID>,<band>,<earfcn>,<dlbw>,<ulbw>,
    <RSRQ>,<RSRP>,<RSSI>,<RSSNR>. Numbers stay numbers (None when unreadable or missing); a short
    reply still gives what it has, and sinr/cpsi_raw need all 14 fields. {} when it is not LTE."""
    cp = [x.strip() for x in s.split(",")]
    if len(cp) < 8 or cp[0] != "LTE":
        return {}
    def n(i, base=10):
        if i >= len(cp): return None
        v = cp[i][2:] if base == 16 and cp[i][:2] in ("0x", "0X") else cp[i]
        try: return int(v, base)
        except Exception: return None
    r = {"band": cp[6].replace("EUTRAN-BAND", "B"), "eci": n(4), "pci": n(5), "earfcn": n(7),
         "tac": n(3, 16), "dlbw": n(8), "ulbw": n(9)}
    if len(cp) >= 14:
        r["sinr"] = n(13); r["cpsi_raw"] = ",".join(cp[10:14])
    return r

def cereg_full():
    return cereg_reply(at("AT+CEREG?", 1500)) or ""

def attempt(plmn, interval, clear, deadline):
    """One attach attempt. A rejected tracking area can stay on the UE's forbidden list
    (3GPP TS 24.301), so with clear=True the radio is cycled first to let the modem try it
    again. Returns (result, cereg, ms)."""
    note_attach()
    t = time.ticks_ms()
    if clear:   # radio off/on only: clears the forbidden-TA list without re-initialising the SIM
        at("AT+CFUN=4", 15000); time.sleep(1); at("AT+CFUN=1", 15000)
    pre = cereg_full()  # AT+CEREG? returns the last value: only a change counts as news
    if pre.split(",")[0].strip() != "3":   # reject cause fields; CFUN/boot may leave it at 0
        at("AT+CEREG=3"); pre = cereg_full()   # re-read: the format depends on the mode
    at('AT+COPS=1,2,"%s",7' % plmn, 180000)
    res, st, s = "none", "", "?"
    while True:
        el = time.ticks_diff(time.ticks_ms(), t)
        st = cereg_full(); v = st.split(",")
        s = v[1].strip() if len(v) > 1 else "?"
        if s in ("1", "5"):
            if ('"%s"' % plmn) in (field(at("AT+COPS?"), "+COPS:") or ""):
                res = "reg"; break
            res = "wrong_net"          # still on the previous network: keep waiting
        if s == "3" and len(v) > 2 and v[2].strip() and st != pre: res = "reject"; break
        # "?" = no reply line this poll (timeout, garbled read): not an outcome, poll again
        if el >= interval * 1000 and (s not in ("2", "?") or el >= OUTCOME_MAX * 1000 or epoch() >= deadline): break
        time.sleep(1)
    if res == "none" and s == "3": res = "stale"    # rejected earlier, nothing new reached the network
    while time.ticks_diff(time.ticks_ms(), t) < interval * 1000 and res != "reg":
        time.sleep(1)       # keep the spacing even when the reject came fast
    return res, st, time.ticks_diff(time.ticks_ms(), t)

def wait_ip(timeout_s):
    """connection complete = registered AND the default bearer has an IP address"""
    t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < timeout_s * 1000:
        a = (field(at("AT+CGPADDR=1"), "+CGPADDR:") or "").split(",")
        if len(a) > 1 and "." in a[1]: return a[1].strip()
        time.sleep(2)
    return None

def ping(host="pong.soracom.io", n=3):
    """final reachability check before measuring: +CPING: 3,sent,recv,lost,min,max,avg"""
    r = at('AT+CPING="%s",1,%d,64,1000,10000,255' % (host, n), 40000, done=(b"+CPING: 3", b"ERROR"))
    f = (field(r, "+CPING: 3,") or "").split(",")
    try:
        out = {"ping_sent": int(f[0]), "ping_recv": int(f[1]), "ping_avg_ms": int(f[5])}
    except Exception:
        out = {"ping_sent": n, "ping_recv": 0, "ping_err": r.strip()[-60:]}
    log("PING", host, out)
    return out

def rest_until(end, name, plmn, batch, sample_s, watch=True):
    """Rest without attempts. Keeps recording the state. With watch=True it stops early if
    the modem registers on the requested network by itself; after AT+COPS=2 (tier rest)
    the modem does not try, so there is nothing to watch."""
    nxt = epoch()
    while epoch() < end:
        if watch and on_plmn(plmn): return True
        if epoch() >= nxt:
            r = sample(name); r["phase"] = "rest"; batch.append(r); log("SAMPLE", r)
            nxt = epoch() + sample_s
        time.sleep(5)
    return False

def select_carrier(name, plmn, deadline, batch, cfg):
    """Returns (registered, attempts, stop). Never starts an attempt that cannot finish by the
    deadline. stop is None, or "plmn" / "sim" when a reject cause says retrying is pointless
    (this carrier / every carrier). Registered without an IP address still counts as registered:
    the radio is what is measured, and the bearer is the upload's problem, not the radio's."""
    if sim_held(): return False, 0, "sim"
    tiers = cfg["tiers"]
    t = time.ticks_ms(); n = 0; tier = 0; clear = False; ok = False; stop = None; ip = None
    while epoch() < deadline and not ok and not stop:
        cnt, interval, rest = tiers[min(tier, len(tiers) - 1)]
        for _ in range(cnt):
            left = deadline - epoch()
            if left < rrcfg.TIER_INTERVAL[0] + 5: break
            if not attempt_slot_free():
                log("RATE_CAP", rrcfg.MAX_ATTEMPTS_PER_HOUR, "attach/h reached")
                ok = rest_until(min(epoch() + 60, deadline), name, plmn, batch, cfg["sample"])
                if ok: break
                continue
            n += 1
            iv = interval * (1 + JITTER * (2 * random.getrandbits(16) / 65535 - 1))
            iv = min(iv, left - 5)
            res, st, ms = attempt(plmn, iv, clear, deadline)
            ev = {"time": ts(), "type": "attempt", "target": name, "n": n, "tier": tier + 1,
                  "clear": clear, "interval": round(iv, 1), "result": res, "cereg": st, "ms": ms}
            if res == "reject": ev["ceer"] = (field(at("AT+CEER"), "+CEER:") or "")
            if res in ("reject", "stale"):
                cause = rrcfg.reject_cause(st); cls = rrcfg.reject_class(cause)
                ev["cause"] = cause
                if cls != "retry": ev["stop"] = cls; stop = cls
            batch.append(ev); log("ATTEMPT", ev)
            if res == "reg":
                ip = wait_ip(30)
                ev["ip_ok"] = bool(ip); ok = True
                if not ip: log("NO_IP after registration: measuring on, no re-attach this slot")
                break
            if stop == "sim": hold_sim(ev["cause"]); break
            if stop == "plmn":
                log("PLMN_REJECT cause", ev["cause"], "no more attempts on", name); break
            # Cycle the radio before the next attempt after any failure: a forbidden tracking
            # area left from an earlier attach can block registration without a new reject.
            clear = True
        if ok or stop or deadline - epoch() < rrcfg.TIER_INTERVAL[0] + 5: break
        # Deregister for the rest: with a manual selection left the modem keeps attaching on its
        # own (3GPP timers), which the rest is meant to stop. The next attempt selects again.
        at("AT+COPS=2", 30000)
        log("REST", rest, "s after tier", tier + 1, "deregistered (COPS=2)")
        ok = rest_until(min(epoch() + rest, deadline), name, plmn, batch, cfg["sample"], watch=False)
        tier += 1
    ev = {"time": ts(), "type": "switch", "target": name, "plmn_req": plmn, "registered": ok,
          "attempts": n, "sec": time.ticks_diff(time.ticks_ms(), t) // 1000}
    if stop: ev["stop"] = stop
    if ok: ev["ip"] = bool(ip)
    if ok and ip: ev.update(ping())
    batch.append(ev); log("SWITCH", ev)
    return ok, n, stop

def http(method, host, path, body=None, ctype="application/json", want_body=False, cap=2048):
    ai = socket.getaddrinfo(host, 80)[0][-1]
    s = socket.socket(); s.settimeout(20)
    try:
        s.connect(ai)
        req = "%s %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n" % (method, path, host)
        if body is not None:
            if isinstance(body, str): body = body.encode()
            req += "Content-Type: %s\r\nContent-Length: %d\r\n" % (ctype, len(body))
        for data in (req.encode() + b"\r\n", body or b""):   # no joined copy of a large body
            mv = memoryview(data); sent = 0; zero = 0
            while sent < len(data):
                n = s.send(mv[sent:])
                if n: sent += n; zero = 0
                else:
                    zero += 1
                    if zero > 50: raise OSError("send stalled")
                    time.sleep_ms(100)
        resp = b""; closed = False
        while True:
            try: c = s.recv(512)
            except OSError: break
            if not c: closed = True; break
            resp += c
            if len(resp) > cap: break
    finally:
        s.close()
    status = resp.split(b"\r\n")[0].decode("utf-8", "ignore")
    if not want_body: return status
    parts = resp.split(b"\r\n\r\n", 1)
    head = parts[0].decode("utf-8", "ignore").lower()
    raw = parts[1] if len(parts) > 1 else b""
    complete = False
    if "chunked" in head:
        out = b""
        while raw:
            i = raw.find(b"\r\n")
            if i < 0: break
            try: size = int(raw[:i].decode().strip() or "x", 16)
            except ValueError: break
            if size == 0: complete = True; break
            if len(raw) < i + 2 + size: break
            out += raw[i + 2:i + 2 + size]; raw = raw[i + 2 + size + 2:]
        raw = out
    else:
        has_len = False
        for line in head.split("\r\n"):
            if line.startswith("content-length:"):
                has_len = True
                try: complete = int(line[15:].strip()) == len(raw)
                except ValueError: pass
        if not has_len: complete = closed     # body ends when the server closes
    return status, raw.decode("utf-8", "ignore"), complete

def fetch_cfg():
    """Read the rr_cfg tag. Returns (status, text or None). Never raises."""
    try:
        st, body, complete = http("GET", "metadata.soracom.io", "/v1/subscriber.tags.rr_cfg",
                                  want_body=True, cap=rrcfg.MAX_LEN + 1024)
        if " 404 " in st + " ": return "missing", None
        if " 200 " not in st + " ": return "http " + st[9:12], None
        if not complete: return "truncated", None
        return "ok", body.strip()
    except Exception as e:
        return "exc " + repr(e)[:40], None

def harvest_code(status, body):
    """HTTP code of the Harvest Data write, as a 3-char string ("" when unknown). Unified
    Endpoint answers 207 when any destination enabled on the group failed, so a 2xx alone does
    not mean Harvest Data stored the data; its own code is then in detail.SoracomHarvest. An
    unknown code keeps the data for the next upload: resending is safe because Harvest Data
    overwrites a record with the same timestamp."""
    code = status[9:12] if status.startswith("HTTP/") else ""
    if code != "207": return code
    i = body.find('"SoracomHarvest"')
    if i < 0: return ""
    j = body.find('"statusCode"', i)
    if j < 0: return ""
    j = body.find(":", j) + 1
    while j < len(body) and body[j] == " ": j += 1
    c = body[j:j + 3]
    return c if len(c) == 3 and c.isdigit() else ""

HARVEST_CHUNK = 50
def _send(batch):
    """Post in chunks. Returns (reachable, unsent). A chunk refused with 4xx is dropped
    (resending it would fail forever); network errors and 5xx keep it for the next upload."""
    unsent = []; reachable = True
    for i in range(0, len(batch), HARVEST_CHUNK):
        part = batch[i:i + HARVEST_CHUNK]
        try:
            st, body, _ = http("POST", "uni.soracom.io", "/", json.dumps({"data": part}),
                               want_body=True)
        except Exception as e:
            st = "EXC " + repr(e)[:40]; body = ""
        code = harvest_code(st, body)
        log("HARVEST", st, len(part), "entries", "harvest=" + (code or "?"))
        if code.startswith("2"): continue
        if code.startswith("4"):
            log("HARVEST_DROP", len(part), "entries refused"); continue
        reachable = False; unsent += part
    return reachable, unsent

def upload(batch):
    """Returns (ok, ok_on_carrier, fetched, keep). The fallback to COPS=0 is fixed behaviour:
    whatever the config, every slot ends with an upload attempt. A failed batch is kept
    (capped) for the next upload."""
    fetched = ("skipped", None); ok = False; ok_car = False; unsent = batch
    if sim_held():       # no network will take the SIM: keep the data for after the hold
        log("UPLOAD skipped: SIM rejected, hold until", SIM_HOLD[0])
        return ok, ok_car, fetched, cap_batch(unsent)
    for fallback in (False, True):
        if not fallback and reg_state() not in ("1", "5"): continue
        if fallback:
            log("UPLOAD fallback to auto"); ensure_auto(120)
        t = time.ticks_ms()
        try:
            m.connect(APN, PPP_USER, PPP_KEY, security=microcat1.SEC_CHAP, retries=120)
            log("PPP", m.isconnected(), time.ticks_diff(time.ticks_ms(), t), "ms")
            unsent.append({"time": ts(), "type": "upload", "fallback": fallback,
                           "ppp_ms": time.ticks_diff(time.ticks_ms(), t), "free": gc.mem_free()})
            ok, unsent = _send(unsent)
            if fetched[0] != "ok":
                fetched = fetch_cfg()
                log("CONFIG_FETCH", fetched[0], rrcfg.crc(fetched[1]) if fetched[1] else "")
            name = "/radio-meter/rr/%d.log" % epoch()
            st2 = http("PUT", "harvest-files.soracom.io", name, "\n".join(LOG) + "\n", "text/plain")
            log("FILES", st2, name)
            if st2.startswith("HTTP/1.1 2"): log_clear()
        except Exception as e:
            log("UPLOAD_EXC", repr(e))
        finally:
            try: m.disconnect()
            except Exception as e: log("DISC_EXC", repr(e))
        if ok:
            ok_car = not fallback
            break
    gc.collect()
    return ok, ok_car, fetched, cap_batch(unsent)

# ---- persistence: write a temp file, then rename over the old one ------------------------
def save_json(name, obj):
    try:
        tmp = name + ".tmp"
        with open(tmp, "w") as f: f.write(json.dumps(obj))
        try: os.rename(tmp, name)
        except OSError:
            try: os.remove(name)
            except OSError: pass
            os.rename(tmp, name)
    except Exception as e:
        log("SAVE_EXC", name, repr(e))

def load_json(name):
    for n in (name, name + ".tmp"):
        try:
            with open(n) as f:
                d = json.loads(f.read())
            if isinstance(d, dict): return d
        except Exception:
            pass
    return None

def modem_boot():
    for i in range(40):
        if "OK" in at("AT", 500): break
        time.sleep(1)
    at("ATE1")
    ifc = (field(at("AT+IFC?"), "+IFC:") or "").replace(" ", "")
    if ifc != "2,2": at("AT+IFC=2,2")      # read before set
    FLOW[0] = UART.RTS
    log("MODEM AT", "OK" in at("AT"), "after", i + 1, "IFC", ifc or "?", "kept" if ifc == "2,2" else "-> 2,2")

class Run:
    """The schedule: slot k of the run starts at start + k*slot and uses rot[k % len(rot)]."""
    def __init__(self, P, start, run_end):
        self.cfg = P.cur; self.start = start; self.run_end = run_end
        self.rot = P.rotation() if P.mode() == "rr" else []
        self.slot_s = self.cfg["slot"] * 60
    def save(self):
        save_json(RUN_FILE, {"start": self.start, "run_end": self.run_end, "rev": self.cfg["rev"],
                             "crc": self.cfg["crc"], "rot": self.rot})
    def mode(self, e):
        if not self.rot: return "auto"
        if self.run_end and e >= self.run_end: return "auto"
        return "rr"
    def slot(self, e): return max(0, (e - self.start) // self.slot_s)
    def cycle(self, k): return k // max(1, len(self.rot))
    def deadline(self, k): return self.start + (k + 1) * self.slot_s - 20

def new_run(P, start, keep_end=None):
    d = P.cur["dur"]
    end = keep_end if keep_end is not None else (start + d * 3600 if d else 0)
    r = Run(P, start, end); r.save(); return r

def boot_backoff():
    """Exponential delay when the device keeps rebooting before a successful upload."""
    b = load_json(BOOT_FILE) or {}
    try: n = int(b.get("n", 0)) + 1
    except Exception: n = 1
    save_json(BOOT_FILE, {"n": n})
    if n > 3:
        d = min(60 * 2 ** (n - 4), 1800)
        log("BOOT_BACKOFF", n, "boots without upload, waiting", d, "s")
        t = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t) < d * 1000:
            hb(); time.sleep(5)
    return n

def main():
    d = random.getrandbits(16) % 5001   # 0-5 s: devices powered up together do not attach together
    log("BOOT jitter", d, "ms"); time.sleep_ms(d)
    modem_init()
    log("BOOT rr-meter", VERSION)
    nboot = boot_backoff()
    modem_boot()
    sim = wait_sim(10)        # diagnostics: a SIM that is not ready explains a failed attach
    ensure_pdp()              # APN/auth left by another SIM would block the attach
    ensure_auto(180)          # auto first: need network time before fixing a carrier
    t0 = time.ticks_ms(); last_cops = t0; limit_s = 30 * 60; sim_rej = None
    while not sync_time():
        if sim_rej is None:   # a SIM reject: no reselection, and the reset (SIM re-init) waits longer
            c = boot_reject()
            if rrcfg.reject_class(c) == "sim":
                sim_rej = c; limit_s = rrcfg.SIM_RECHECK_S
                log("SIM_REJECT cause", c, "at boot: no reselection, reset in", limit_s, "s")
        if time.ticks_diff(time.ticks_ms(), t0) > limit_s * 1000:
            log("NO_TIME for", limit_s, "s, reset"); time.sleep(5); machine.reset()
        if sim_rej is None and time.ticks_diff(time.ticks_ms(), last_cops) > 5 * 60 * 1000:
            cops_auto(120); last_cops = time.ticks_ms()
        time.sleep(5)
    log("TIME synced", epoch())
    JUMP[0] = 0

    P = rrcfg.Policy.from_dict(load_json(CFG_FILE) or {})
    batch = [{"time": ts(), "type": "boot", "version": VERSION, "rev": P.cur["rev"],
              "crc": P.cur["crc"], "boots": nboot, "sim": sim}]
    log("CONFIG lkg rev", P.cur["rev"], P.cur["crc"], "rejected", sorted(P.rejected))

    def cfg_event(kind, **kw):
        ev = {"time": ts(), "type": "config", "event": kind}
        ev.update(kw); batch.append(ev); log("CONFIG", ev)

    if P.dropped_trial is not None:
        cfg_event("rollback", rev=P.dropped_trial, to=P.cur["rev"], reason="trial cut by reboot")
        save_json(CFG_FILE, P.to_dict())
    e = epoch()
    saved = load_json(RUN_FILE) or {}
    try:
        resume = (saved.get("rev") == P.cur["rev"] and saved.get("crc") == P.cur["crc"]
                  and saved.get("rot") == P.rotation() and 0 < e - int(saved["start"]) < 30 * 86400)
        R = Run(P, int(saved["start"]), int(saved.get("run_end") or 0)) if resume else None
    except Exception:
        resume = False; R = None
    if R:
        log("RESUME schedule from", R.start, "slot", R.slot(e))
    else:
        R = new_run(P, e + 5)
    batch[0]["resume"] = resume

    last_ignored = [None]
    def handle_fetch(fetched):
        """Offer a fetched tag to the policy. Returns True if it must be applied right now."""
        st, text = fetched
        if st != "ok": return False
        c, why = rrcfg.parse(text)
        if c is None:
            cfg_event("reject", reason=why, crc=rrcfg.crc(text)); return False
        act, why = P.offer(c)
        if act == "ignore":
            if c["crc"] != P.cur["crc"] and c["crc"] != last_ignored[0]:
                last_ignored[0] = c["crc"]; cfg_event("ignore", rev=c["rev"], reason=why)
            return False
        cfg_event(act, rev=c["rev"], crc=c["crc"])
        return act == "apply_now"

    def apply_boundary(now_apply):
        """Returns (changed, new_config) where new_config = applied or rolled back."""
        evs, changed = P.boundary(now_apply)
        for ev in evs:
            if ev[0] == "rollback": cfg_event("rollback", rev=ev[1], to=ev[2])
            elif ev[0] in ("quarantine", "release"): cfg_event(ev[0], carrier=ev[1])
            else: cfg_event(ev[0], rev=ev[1])
        if evs: save_json(CFG_FILE, P.to_dict())       # also marks a trial in progress
        return changed, any(ev[0] in ("apply", "rollback") for ev in evs)

    def quarantine_now(name):
        """A PLMN reject: the carrier leaves the rotation from the next cycle (released later)."""
        for ev in P.quarantine_now(name): cfg_event(ev[0], carrier=ev[1])

    cur = None; prev_name = None; prev_reg = False; prev_counted = False
    first_upload = True; done_logged = False; auto_set = False
    next_sample = epoch()

    while True:
        hb(); CUR_REV[0] = P.cur["rev"]
        if JUMP[0]:
            d = JUMP[0]; JUMP[0] = 0
            R = new_run(P, epoch() + 5, (R.run_end + d) if R.run_end else 0)  # same end, corrected
            cur = None; auto_set = False
            done_logged = bool(R.run_end and epoch() >= R.run_end)
            log("REBASE after clock jump, rot", R.rot)
        e = epoch()
        mode = R.mode(e)
        if R.run_end and e >= R.run_end and not done_logged:
            done_logged = True
            batch.append({"time": ts(), "type": "done"}); log("DONE: run_end reached, auto mode, measuring on")
        k = R.slot(e)
        if cur is not None and k < cur: k = cur     # a small backward clock step: stay in the slot
        if cur != k:
            if cur is not None:
                ok_up, ok_car, fetched, batch = upload(batch)
                if ok_up: save_json(BOOT_FILE, {"n": 0})
                if prev_name is None:
                    P.record_slot(None, True, ok_up)
                elif not prev_counted or (prev_reg and not ok_up):
                    P.record_unknown(prev_name)   # partial slot, or no upload worked anywhere
                else:
                    for ev in P.record_slot(prev_name, prev_reg, ok_car):
                        cfg_event(ev[0], carrier=ev[1])
                now_apply = handle_fetch(fetched)
                e = epoch(); k = max(R.slot(e), cur); mode = R.mode(e)  # upload may take minutes
                at_cycle = mode == "auto" or R.cycle(k) != R.cycle(cur)
                if now_apply or at_cycle:
                    changed, new_cfg = apply_boundary(now_apply and not at_cycle)
                    if changed:
                        R = new_run(P, epoch(), None if new_cfg else R.run_end)
                        done_logged = bool(R.run_end and epoch() >= R.run_end)
                        auto_set = False
                        log("REBASE rev", P.cur["rev"], "rot", R.rot, "slot", R.slot_s, "end", R.run_end)
                        e = epoch(); k = R.slot(e); mode = R.mode(e)
            cur = k
            if mode == "rr":
                prev_name = R.rot[k % len(R.rot)]
                partial = epoch() - (R.start + k * R.slot_s) > R.slot_s // 2
                prev_reg, nat, stop = select_carrier(prev_name, rrcfg.CARRIER_PLMN[prev_name],
                                                     R.deadline(k), batch, R.cfg)
                if stop == "plmn": quarantine_now(prev_name)
                # a SIM reject says nothing about the carrier or the config: the slot is unknown
                prev_counted = (nat > 0 or prev_reg) and not partial and stop != "sim"
                auto_set = False
            else:
                prev_name = None; prev_reg = True; prev_counted = True
            next_sample = epoch()
        if mode == "auto" and not auto_set and not sim_held():   # also when run_end falls inside a slot
            ensure_auto(120); auto_set = True; log("AUTO mode")
        if epoch() >= next_sample:
            r = sample(prev_name if mode == "rr" else "auto"); batch.append(r); log("SAMPLE", r)
            batch = cap_batch(batch)
            if (r.get("status") == "no_service" and mode == "rr" and not SIM_HOLD[0]
                    and prev_name not in P.quarantined
                    and R.deadline(k) - epoch() >= rrcfg.TIER_INTERVAL[0] + 5):
                rr, nat, stop = select_carrier(prev_name, rrcfg.CARRIER_PLMN[prev_name],
                                               R.deadline(k), batch, R.cfg)
                prev_reg = rr or prev_reg
                if stop == "plmn": quarantine_now(prev_name)
                if stop == "sim": prev_counted = False
            next_sample += R.cfg["sample"]
            if next_sample < epoch(): next_sample = epoch() + R.cfg["sample"]
            if first_upload:
                first_upload = False
                ok_up, ok_car, fetched, batch = upload(batch)
                if ok_up: save_json(BOOT_FILE, {"n": 0})
                if handle_fetch(fetched) or P.pending:
                    changed, new_cfg = apply_boundary(True)   # boot is a clean point to apply
                    if changed:
                        R = new_run(P, epoch() + 5); cur = None; auto_set = False
                        done_logged = False
                        log("REBASE at boot rev", P.cur["rev"], "rot", R.rot)
            sync_time()
        gc.collect()
        time.sleep(5)

try:
    main()
except Exception as ex:
    try: log("FATAL", repr(ex))
    except Exception: print("FATAL", repr(ex))
    time.sleep(30)
    machine.reset()
