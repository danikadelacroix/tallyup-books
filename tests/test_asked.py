"""The calculation must use the filters the question asked for. The number guard cannot see this: a figure for the
whole chain is correctly computed, it is just not the answer about Whitefield."""
import datetime as dt

import pytest

from books import asked, tools
from books.agent import Agent, period_hints
from books.llm import Choice, ScriptedLLM

TODAY = dt.date(2026, 12, 17)
OCT = {"start_date": "2026-10-01", "end_date": "2026-10-31"}
NOV = {"start_date": "2026-11-01", "end_date": "2026-11-30"}


@pytest.fixture(scope="module")
def settle(books):
    hints = period_hints(books, TODAY)
    return lambda question, *calls, before=None: asked.settle(question, list(calls), books, hints, before)


def test_a_dropped_outlet_never_gives_the_figure_for_the_whole_chain(books):
    chain = "Net sales for October 2026 were ₹1,63,75,119."
    llm = ScriptedLLM([Choice([("sales_summary", OCT)])], [chain, chain])
    reply = Agent(books, llm, today=TODAY).answer("c1", "What were Whitefield's sales in October?")
    assert "₹23,29,601" in reply.text and "1,63,75,119" not in reply.text
    assert reply.meta["model_chose"] == [{"name": "sales_summary", "args": OCT}]          # the log shows what the model had asked for


@pytest.mark.parametrize("question, call, filled", [
    ("Whitefield sales in October", ("sales_summary", {}), {"outlets": ["Whitefield"], **OCT}),
    ("Whitefeild sales in October", ("sales_summary", OCT), {"outlets": ["Whitefield"], **OCT}),
    ("Zomato sales for HSR last month", ("sales_summary", {}), {"outlets": ["HSR Layout"], "channels": ["Zomato"], **NOV}),
    ("How much did Zomato pay us in October?", ("aggregator_payouts", {"aggregator": "both", **OCT}), {"aggregator": "zomato", **OCT}),
    ("How much did Zomato pay us in October?", ("bank_summary", OCT), {"category": "zomato_payout", **OCT}),
    ("What do we owe Amma Meat?", ("vendor_payables", {}), {"vendor": "amma meat"}),
    ("What do we owe Ashirwad?", ("vendor_payables", {}), {"vendor": "ashirwad"}),
    ("How much does Infynet owe us?", ("catering_receivables", {}), {"client": "infynet"}),
    ("Is Ramesh short on cash?", ("cash_upi_variance", {}), {"cashier": "Ramesh"}),
    ("What does Whitefield owe its vendors?", ("vendor_payables", {}), {"bill_to": "Whitefield"}),
    ("Sales on 24 October", ("sales_summary", {}), {"start_date": "2026-10-24", "end_date": "2026-10-24"}),
    ("JP Nagar petty cash", ("petty_cash", {"outlets": ["JP Nagar", "Whitefield"], "group_by": "item"}), {"outlets": ["JP Nagar"], "group_by": "item"}),
])
def test_a_dropped_filter_is_filled_in_from_the_question(books, settle, question, call, filled):
    ready, refused = settle(question, call)
    assert (ready, refused) == ([(call[0], filled)], [])
    tools.call(books, *ready[0])                                          # and the report accepts it


@pytest.mark.parametrize("question, call", [
    ("Whitefield sales in October", ("sales_summary", {"outlets": ["Indiranagar"], **OCT})),
    ("Whitefield sales in October", ("sales_summary", {"outlets": ["Whitefield"], **NOV})),
    ("Whitefield sales in October", ("sales_summary", {"outlets": ["Whitefield"], "start_date": "2026-09-01", "end_date": "2026-11-30"})),
    ("Sales on 24 October", ("sales_summary", OCT)),
    ("How much did Zomato pay us in October?", ("aggregator_payouts", {"aggregator": "swiggy", **OCT})),
    ("What do we owe Amma Meat?", ("vendor_payables", {"vendor": "Green Valley"})),
    ("How much did we pay Amma Meat?", ("bank_summary", {})),
    ("How much does Zomato owe us?", ("money_to_chase", {})),
    ("What is the position for Whitefield?", ("open_balances", {})),
    ("Sales excluding Whitefield in October", ("sales_summary", OCT)),
    ("How many seats does Whitefield have?", ("run_sql", {"sql": "SELECT SUM(seats) AS seats FROM outlets"})),
])
def test_a_call_that_contradicts_the_question_is_refused(settle, question, call):
    ready, refused = settle(question, call)
    assert ready == [] and len(refused) == 1


BOTH = ("aggregator_payouts", {"aggregator": "both", **OCT})
@pytest.mark.parametrize("question, calls", [
    ("How does Whitefield compare with the other outlets in October?", [("sales_summary", {"group_by": ["outlet"], **OCT})]),
    ("Compare Zomato and Swiggy payouts in October", [BOTH]),
    ("Does Zomato pay less than Swiggy in October?", [BOTH]),
    ("Whitefield and Indiranagar sales in October", [("sales_summary", {"outlets": ["Whitefield"], **OCT}), ("sales_summary", {"outlets": ["Indiranagar"], **OCT})]),
    ("Was October the best month?", [("sales_summary", {"group_by": ["month"]})]),
    ("How did November do compared with October?", [("sales_summary", NOV)]),
    ("Sales since October", [("sales_summary", {"start_date": "2026-10-01", "end_date": "2026-11-30"})]),
    ("What salaries did we pay for October?", [("bank_summary", {"category": "salary", **NOV})]),
    ("Which outlet did best last month?", [("sales_summary", {"group_by": ["outlet"], "rank_by": "net", **NOV})]),
    ("Sales excluding Whitefield in October", [("sales_summary", {"outlets": ["Koramangala", "Indiranagar"], **OCT})]),
    ("Which vendors are overdue, and what happens to cash if we pay them all this week?", [("vendor_payables", {"status": "overdue"}), ("cash_after_paying", {"pay": "overdue"})]),
    ("How many seats does Koramangala have?", [("run_sql", {"sql": "SELECT seats FROM outlets WHERE outlet = 'Koramangala'"})]),
    ("How did the Marathahalli outlet do?", [("sales_summary", {"outlets": ["Marathahalli"]})]),
    ("Who owes us money that is late?", [("money_to_chase", {})]),
])
def test_a_call_that_fits_the_question_is_left_alone(settle, question, calls):
    assert settle(question, *calls) == (calls, [])


def test_a_short_follow_up_keeps_the_earlier_filters(settle):
    before = [("sales_summary", {"outlets": ["Whitefield"], **OCT})]
    assert settle("and in November?", ("sales_summary", NOV), before=before) == ([("sales_summary", {**NOV, "outlets": ["Whitefield"]})], [])
    assert settle("and Indiranagar?", ("sales_summary", {"outlets": ["Indiranagar"]}), before=before)[0][0][1] == {"outlets": ["Indiranagar"], **OCT}
    assert settle("and overall?", ("sales_summary", OCT), before=before) == ([("sales_summary", OCT)], [])
    assert settle("and by outlet?", ("sales_summary", {"group_by": ["outlet"], **OCT}), before=before)[0][0][1] == {"group_by": ["outlet"], **OCT}


def test_a_new_question_later_in_a_chat_is_checked_as_strictly_as_the_first(settle):
    before = [("sales_summary", {"outlets": ["Whitefield"], **OCT})]
    assert settle("How much did Zomato pay us in October?", BOTH, before=before)[0] == [("aggregator_payouts", {"aggregator": "zomato", **OCT})]


def test_two_outlets_are_shown_one_by_one(settle):
    assert settle("Whitefield and Indiranagar sales in October", ("sales_summary", {}))[0] == [
        ("sales_summary", {"outlets": ["Indiranagar", "Whitefield"], "group_by": ["outlet"], **OCT})]
