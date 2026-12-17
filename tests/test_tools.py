"""The function list the model chooses from."""
import inspect

import pytest

from books import tools
from books.core import AskError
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


def test_empty_arguments_are_dropped(books):
    result = tools.call(books, "sales_summary", {"outlets": ["BLR01"], "channels": [], "start_date": "", "view": None})
    assert result.params == {"outlets": ["BLR01"]}
    assert tools.call(books, "sales_summary", {"outlets": [""]}).params == {}


@pytest.mark.parametrize("name, args", [
    ("sales_summary", {"made_up": 1}),
    ("vendor_payables", {"outlets": ["Indiranagar"]}),             # bills are raised to a location (bill_to), not filtered by outlet
    ("aggregator_payouts", {"aggregators": ["zomato", "swiggy"]}), # the argument is called aggregator and takes one value
    ("vendor_payables", {"type": "weird"}),
    ("vendor_payables", {"status": "overdue", "type": "outstanding"}),      # status is already given: which one is meant?
    ("sales_summary", {"function_call": {"made_up": 1}}),
    ("vendor_payables", {"as_of": "2026-10-31"}),                  # the function has it, the model is not offered it
    ("money_to_chase", {"client": "Infynet"}),
])
def test_an_argument_the_report_does_not_have_is_refused_not_ignored(books, name, args):
    with pytest.raises(AskError, match="cannot be narrowed by"):
        tools.call(books, name, args)


@pytest.mark.parametrize("name, sent, used", [
    ("vendor_payables", {"type": "overdue", "vendor": "Green Valley"}, {"status": "overdue", "vendor": "Green Valley"}),   # both seen in a live run
    ("vendor_payables", {"function_call": {"vendor": "Green Valley"}}, {"vendor": "Green Valley"}),
    ("aggregator_payouts", {"aggregators": ["Zomato"]}, {"aggregator": "zomato"}),
    ("sales_summary", {"arguments": {"outlets": ["BLR01"]}, "view": "payments"}, {"outlets": ["BLR01"], "view": "payments"}),
])
def test_a_slip_that_can_only_mean_one_thing_is_mended(books, name, sent, used):
    """A value under the wrong name is moved only when it is one of the fixed choices of exactly one argument."""
    assert tools.call(books, name, sent).params == used


def test_pdf_leaves_out_a_question_it_cannot_print(books, monkeypatch):
    """The PDF fonts are Latin-1 only: a question typed in Hindi is left out, not printed as question marks."""
    from books import report

    lines, original = [], report._Doc.para
    monkeypatch.setattr(report._Doc, "para", lambda self, text, *a, **k: (lines.append(text), original(self, text, *a, **k))[1])
    result = tools.call(books, "vendor_payables", {"status": "outstanding"})

    assert report.build_pdf([result], books.company, books.as_of, "कौन से वेंडर का पेमेंट बाकी है?")[:5] == b"%PDF-"
    assert not any(line.startswith("Question:") for line in lines)

    lines.clear()
    report.build_pdf([result], books.company, books.as_of, "Which vendors haven’t we paid, and how much?")
    assert "Question: Which vendors haven’t we paid, and how much?" in lines


@pytest.mark.parametrize("args, cleaned", [
    ({"outlets": 13}, {"outlets": ["13"]}),
    ({"outlets": ["Whitefield", 4]}, {"outlets": ["Whitefield", "4"]}),
    ({"start_date": ["2026-10-01"]}, {"start_date": "2026-10-01"}),
    ({"group_by": "outlet"}, {"group_by": "outlet"}),
])
def test_an_argument_is_put_in_the_form_the_report_takes(args, cleaned):
    assert tools.clean_args("sales_summary", args) == cleaned


@pytest.mark.parametrize("name, args", [
    ("sales_summary", {"outlets": {"name": "Whitefield"}}), ("sales_summary", {"outlets": [["Whitefield"]]}), ("sales_summary", {"channels": True}),
    ("sales_summary", {"start_date": ["2026-10-01", "2026-10-07"]}), ("aggregator_payouts", {"by_outlet": "perhaps"}), ("vendor_payables", {"due_within_days": "soon"}),
])
def test_an_argument_the_report_cannot_read_is_refused_not_passed_on(books, name, args):
    with pytest.raises(AskError, match="cannot be narrowed by"):
        tools.call(books, name, args)
