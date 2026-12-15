"""The function list the model chooses from."""
import inspect

from books import tools
from books.report import build_pdf


def test_every_declared_argument_exists_on_the_function():
    for name, (function, description, properties) in tools.TOOLS.items():
        accepted = set(inspect.signature(function).parameters) - {"books"}
        assert set(properties) <= accepted, name
        assert len(description) > 40, name


def test_declarations_are_plain_json_schema():
    for d in tools.declarations():
        assert set(d) == {"name", "description", "parameters"} and d["parameters"]["type"] == "object"
        for prop in d["parameters"]["properties"].values():
            assert prop["type"] in ("string", "integer", "boolean", "array")
            if prop["type"] == "array":
                assert prop["items"] == {"type": "string"}


def test_every_function_runs_with_no_arguments_and_makes_a_pdf(books):
    for name in tools.TOOLS:
        if name == "run_sql":
            continue                              # needs a query; covered in test_sqltool.py
        result = tools.call(books, name, {})
        assert result.headline and result.sources, name
        assert build_pdf([result], books.company, books.as_of, "question")[:5] == b"%PDF-", name


def test_sloppy_arguments_are_cleaned(books):
    result = tools.call(books, "sales_summary", {"outlets": ["BLR01"], "made_up": 1, "channels": [], "start_date": ""})
    assert result.params == {"outlets": ["BLR01"]}
