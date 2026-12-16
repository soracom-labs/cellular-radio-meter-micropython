"""parse_cpsi_lte() from firmware/main.py, lifted out and run under CPython (see test_cereg.py)."""
import ast, os

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware", "main.py")


def _load():
    tree = ast.parse(open(SRC, encoding="utf-8").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "parse_cpsi_lte")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), SRC, "exec"), ns)
    return ns["parse_cpsi_lte"]


parse = _load()


def test_lte_reply_observed_on_device():
    r = parse("LTE,Online,440-10,0x6320,116811813,55,EUTRAN-BAND28,9510,3,3,8,37,23,-4")
    assert r == {"band": "B28", "eci": 116811813, "pci": 55, "earfcn": 9510, "tac": 0x6320,
                 "dlbw": 3, "ulbw": 3, "sinr": -4, "cpsi_raw": "8,37,23,-4"}


def test_manual_example():
    r = parse("LTE,Online,460-01,0x230A,175499523,318,EUTRAN-BAND3,1650,5,0,21,67,255,19")
    assert (r["band"], r["earfcn"], r["tac"], r["dlbw"], r["ulbw"], r["sinr"]) == ("B3", 1650, 0x230A, 5, 0, 19)


def test_spaces_are_ignored():
    r = parse(" LTE,Online,440-20,0x1,2,3,EUTRAN-BAND1,300,3,3,10,42,27,-4")
    assert r["band"] == "B1" and r["earfcn"] == 300 and r["sinr"] == -4


def test_unreadable_numbers_become_none():
    r = parse("LTE,Online,440-51,zz,x,y,EUTRAN-BAND3,?,?,?,1,2,3,?")
    assert r["tac"] is None and r["eci"] is None and r["earfcn"] is None and r["sinr"] is None


def test_not_lte_or_short():
    assert parse("NO SERVICE, Low Power Mode") == {}
    assert parse("") == {}
    assert parse("LTE,Online,440-10,0x6320,116811813,55,EUTRAN-BAND28") == {}


def test_short_lte_reply_keeps_cell_fields():
    r = parse("LTE,Online,440-10,0x6320,116811813,55,EUTRAN-BAND28,9510")
    assert (r["band"], r["pci"], r["earfcn"], r["dlbw"]) == ("B28", 55, 9510, None)
    assert "sinr" not in r and "cpsi_raw" not in r


def _load_cscon():
    tree = ast.parse(open(SRC, encoding="utf-8").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "parse_cscon")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), SRC, "exec"), ns)
    return ns["parse_cscon"]


cscon = _load_cscon()


def test_cscon_idle_connected_and_unreadable():
    assert cscon("0,0") == 0
    assert cscon(" 0,1") == 1
    assert cscon("0") is None and cscon("") is None and cscon("0,2") is None
