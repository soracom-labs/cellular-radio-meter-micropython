"""harvest_code() from firmware/main.py, lifted out and run under CPython (see test_cereg.py)."""
import ast, os

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware", "main.py")


def _load():
    tree = ast.parse(open(SRC, encoding="utf-8").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "harvest_code")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), SRC, "exec"), ns)
    return ns["harvest_code"]


harvest_code = _load()


def test_harvest_only_group_201():
    assert harvest_code("HTTP/1.1 201 Created", "") == "201"


def test_unified_all_ok_200():
    body = '{"result":"ok","detail":{"SoracomFunnel":{"statusCode":204},"SoracomHarvest":{"statusCode":201}}}'
    assert harvest_code("HTTP/1.1 200 OK", body) == "200"


def test_207_harvest_refused():
    body = ('{"result":"ng","detail":{"SoracomBeam":{"statusCode":200},'
            '"SoracomHarvest":{"statusCode":400,"body":"Invalid custom timestamp value in request"}}}')
    assert harvest_code("HTTP/1.1 207 Multi-Status", body) == "400"


def test_207_other_destination_failed_harvest_ok():
    body = '{"result":"ng","detail":{"SoracomFunnel":{"statusCode":500},"SoracomHarvest":{"statusCode": 201}}}'
    assert harvest_code("HTTP/1.1 207 Multi-Status", body) == "201"


def test_207_harvest_result_missing_or_truncated():
    assert harvest_code("HTTP/1.1 207 Multi-Status", '{"result":"ng","detail":{"SoracomBeam":') == ""
    assert harvest_code("HTTP/1.1 207 Multi-Status", '{"detail":{"SoracomHarvest":{"statusCode":4') == ""


def test_no_config_400_and_non_http():
    assert harvest_code("HTTP/1.1 400 Bad Request", "Subscriber configuration is not found") == "400"
    assert harvest_code("EXC OSError(110)", "") == ""
