"""cereg_reply() from firmware/main.py. main.py needs the MicroPython board modules, so only
this one function is lifted out of the source and run under CPython."""
import ast, os

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware", "main.py")


def _load():
    tree = ast.parse(open(SRC, encoding="utf-8").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "cereg_reply")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), SRC, "exec"), ns)
    return ns["cereg_reply"]


cereg_reply = _load()


def state(resp):
    r = cereg_reply(resp)
    return r.split(",")[1] if r else "?"


def test_plain_reply_registered_roaming():
    assert cereg_reply("AT+CEREG?\n+CEREG: 3,5,40A7,03948C04,7\n\nOK\n") == "3,5,40A7,03948C04,7"


def test_searching_short_reply():
    assert state("+CEREG: 3,2\n\nOK\n") == "2"


def test_reject_reply_with_cause():
    assert cereg_reply("+CEREG: 3,3,40A7,03C4180B,7,0,15\n\nOK\n") == "3,3,40A7,03C4180B,7,0,15"


def test_urc_before_reply_is_skipped():
    # 12-10 17:31 JST: the URC was taken as the reply and the attempt ended as "none"
    resp = "\n+CEREG: 5,40A7,0395710F,7\n+CEREG: 3,5,40A7,0395710F,7\n\nOK\n"
    assert state(resp) == "5"


def test_urc_after_reply_is_skipped():
    resp = "+CEREG: 3,2\n+CEREG: 5,40A7,0395710F,7\n\nOK\n"
    assert state(resp) == "2"


def test_reject_urc_is_skipped():
    resp = "+CEREG: 3,40A7,03C4180B,7,0,15\n+CEREG: 3,3,40A7,03C4180B,7,0,15\n\nOK\n"
    assert state(resp) == "3"


def test_stat_only_urc_is_skipped():
    assert state("+CEREG: 2\n+CEREG: 3,2\n\nOK\n") == "2"


def test_only_urc_gives_no_reply():
    assert cereg_reply("+CEREG: 5,40A7,0395710F,7\n") is None
    assert state("+CEREG: 5,40A7,0395710F,7\n") == "?"


def test_no_answer():
    assert cereg_reply("") is None
    assert cereg_reply("ERROR\n") is None
