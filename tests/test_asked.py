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
    return lambda question, *calls, before=None: tuple(asked.settle(question, list(calls), books, hints, before))[:2]


@pytest.fixture(scope="module")
def notes(books):
    hints = period_hints(books, TODAY)
    return lambda question, *calls: asked.settle(question, list(calls), books, hints).notes


def test_a_dropped_outlet_never_gives_the_figure_for_the_whole_chain(books):
    chain = "Net sales for October 2026 were ₹1,63,75,119."
    llm = ScriptedLLM([Choice([("sales_summary", OCT)])], [chain, chain])
    reply = Agent(books, llm, today=TODAY, worded=True).answer("c1", "What were Whitefield's sales in October?")
    assert "₹23,29,601" in reply.text and "1,63,75,119" not in reply.text
    assert reply.meta["model_chose"] == [{"name": "sales_summary", "args": OCT}]          # the log shows what the model had asked for


@pytest.mark.parametrize("question, call, filled", [
    ("Whitefield sales in October", ("sales_summary", {}), {"outlets": ["Whitefield"], **OCT}),
    ("Whitefeild sales in October", ("sales_summary", OCT), {"outlets": ["Whitefield"], **OCT}),
    ("White field sales in October", ("sales_summary", {}), {"outlets": ["Whitefield"], **OCT}),    # a name split by a voice note
    ("Sales at White Field in October", ("sales_summary", OCT), {"outlets": ["Whitefield"], **OCT}),
    ("Indira nagar sales in October", ("sales_summary", OCT), {"outlets": ["Indiranagar"], **OCT}),
    ("Kora mangala sales in October", ("sales_summary", OCT), {"outlets": ["Koramangala"], **OCT}),
    ("J P Nagar sales in October", ("sales_summary", OCT), {"outlets": ["JP Nagar"], **OCT}),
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
    # a call that names something else is put right too: the question is the authority
    ("Whitefield sales in October", ("sales_summary", {"outlets": ["Indiranagar"], **OCT}), {"outlets": ["Whitefield"], **OCT}),
    ("Whitefield sales in October", ("sales_summary", {"outlets": ["Whitefield"], **NOV}), {"outlets": ["Whitefield"], **OCT}),
    ("How much did Zomato pay us in October?", ("aggregator_payouts", {"aggregator": "swiggy", **OCT}), {"aggregator": "zomato", **OCT}),
    ("What do we owe Amma Meat?", ("vendor_payables", {"vendor": "Green Valley"}), {"vendor": "amma meat"}),
])
def test_a_dropped_or_wrong_filter_is_put_right_from_the_question(books, settle, question, call, filled):
    ready, refused = settle(question, call)
    assert (ready, refused) == ([(call[0], filled)], [])
    tools.call(books, *ready[0])                                          # and the report accepts it


def day(d: str) -> dict:
    return {"start_date": d, "end_date": d}


def dates(first: str, last: str) -> dict:
    return {"start_date": first, "end_date": last}


@pytest.mark.parametrize("question, given, run", [
    ("How much did Zomato pay in October?", dates("2026-10-01", "2026-10-07"), OCT),          # a week is not the month
    ("Which outlet did best in October?", dates("2026-10-01", "2026-10-07"), OCT),
    ("Whitefield sales in October", dates("2026-09-01", "2026-11-30"), OCT),
    ("Sales on 24 October", OCT, day("2026-10-24")),
    ("Sales on 2026-10-01", {}, day("2026-10-01")),
    ("Sales on 01/10/2026", {}, day("2026-10-01")),
    ("Sales on Oct 26", OCT, day("2026-10-26")),
    ("Sales from 1 to 7 October", OCT, dates("2026-10-01", "2026-10-07")),
    ("Sales 1-7 Oct", {}, dates("2026-10-01", "2026-10-07")),
    ("sales between 1st and 7th of october", OCT, dates("2026-10-01", "2026-10-07")),
    ("What did Swiggy charge us from 15 Oct to 15 Nov?", OCT, dates("2026-10-15", "2026-11-15")),
    ("Sales in the first week of October", OCT, dates("2026-10-01", "2026-10-07")),
    ("Sales in the last week of October", OCT, dates("2026-10-25", "2026-10-31")),
    ("Sales in the second half of November", NOV, dates("2026-11-16", "2026-11-30")),
    ("Sales yesterday", {}, day("2026-11-29")),                                               # the books end on 30 Nov 2026
    ("What are today's sales?", {}, day("2026-11-30")),
    ("Sales last week", {}, dates("2026-11-23", "2026-11-29")),
    ("Sales in the last 7 days", {}, dates("2026-11-24", "2026-11-30")),
    ("Sales since October", OCT, dates("2026-10-01", "2026-11-30")),
    ("Sales until 15 October", OCT, dates("2026-09-01", "2026-10-15")),
    ("Sales before October", OCT, dates("2026-09-01", "2026-09-30")),
    ("Sales after 15 November", NOV, dates("2026-11-16", "2026-11-30")),
    ("Sales in October 2025", OCT, dates("2025-10-01", "2025-10-31")),                        # a year the books do not have
    ("Sales in January 2027", {}, dates("2027-01-01", "2027-01-31")),
    ("Zomato payout in Oct'26", NOV, OCT),
    ("pichhle mahine ki sales kitni thi", {}, NOV),
])
def test_the_dates_that_run_are_the_dates_in_the_question(settle, question, given, run):
    ready, refused = settle(question, ("sales_summary", dict(given)))
    assert refused == [] and {k: ready[0][1][k] for k in ("start_date", "end_date")} == run


@pytest.mark.parametrize("question", ["Sales in October 2025", "Sales in January 2027", "Sales in May"])
def test_a_period_outside_the_books_is_said_so_not_answered_for_another_year(books, settle, question):
    ready, _ = settle(question, ("sales_summary", OCT))
    with pytest.raises(tools.AskError, match="The books only cover 1 Sep 2026 to 30 Nov 2026"):
        tools.call(books, *ready[0])


@pytest.mark.parametrize("question, reason", [("Sales on 31 November", "November has 30 days"), ("Sales on 30 Feb", "February has 28 days")])
def test_a_date_that_does_not_exist_is_not_read_as_another_one(settle, question, reason):
    ready, refused = settle(question, ("sales_summary", NOV))
    assert ready == [] and reason in refused[0] and isinstance(refused[0], asked.ForOwner)


@pytest.mark.parametrize("question, call", [
    ("Was October the best month?", ("sales_summary", {"group_by": ["month"]})),                                  # needs every month
    ("How did October compare with the month before?", ("sales_summary", {"group_by": ["month"], **dates("2026-09-01", "2026-10-31")})),
    ("Did sales grow in November?", ("sales_summary", {"group_by": ["month"]})),
    ("Sales in the week of 10 October", ("sales_summary", dates("2026-10-05", "2026-10-11"))),
    ("What was the bank balance at the end of October?", ("bank_summary", OCT)),
    ("What salaries did we pay for October?", ("bank_summary", {"category": "salary", **NOV})),                    # paid the month after
    ("Sales since October", ("sales_summary", dates("2026-10-01", "2026-11-30"))),
    ("Sales in 2026", ("sales_summary", {})),
])
def test_a_period_the_rules_cannot_pin_down_is_left_to_the_call(settle, question, call):
    assert settle(question, call) == ([call], [])


def test_part_of_a_month_is_never_answered_with_the_whole_month(settle):
    ready, refused = settle("Sales in the first fortnight of October", ("sales_summary", OCT))
    assert ready == [] and "part of October 2026" in refused[0]
    ready, refused = settle("Sales in the week of 10 October", ("sales_summary", dates("2026-09-01", "2026-11-30")))
    assert ready == [] and len(refused) == 1


def test_two_months_named_are_both_shown(settle):
    both = dates("2026-10-01", "2026-11-30")
    assert settle("How did November do compared with October?", ("sales_summary", NOV))[0] == [("sales_summary", {**both, "group_by": ["month"]})]
    two = [("sales_summary", OCT), ("sales_summary", NOV)]
    assert settle("How did November do compared with October?", *two) == (two, [])               # one call a month is fine as it is


# --- each kind of name is checked on its own: a word about channels does not switch off the outlet

@pytest.mark.parametrize("question, call, run", [
    ("Whitefield sales across all channels in October?", {**OCT}, {"outlets": ["Whitefield"], **OCT}),
    ("Whitefield sales by channel in October", {"group_by": ["channel"], **OCT}, {"group_by": ["channel"], "outlets": ["Whitefield"], **OCT}),
    ("Zomato sales for each outlet in October?", {"group_by": ["outlet"], **OCT}, {"group_by": ["outlet"], "channels": ["Zomato"], **OCT}),
    ("Sales for both outlets, Whitefield and Indiranagar, in October", {**OCT}, {"outlets": ["Indiranagar", "Whitefield"], "group_by": ["outlet"], **OCT}),
    ("How does Whitefield compare with the other outlets in October?", {"group_by": ["outlet"], **OCT}, {"group_by": ["outlet"], **OCT}),
    ("Which outlet did best last month?", {"group_by": ["outlet"], "rank_by": "net", **NOV}, {"group_by": ["outlet"], "rank_by": "net", **NOV}),
])
def test_all_of_one_kind_does_not_drop_a_filter_of_another_kind(settle, question, call, run):
    assert settle(question, ("sales_summary", call)) == ([("sales_summary", run)], [])


EVERY_OTHER = ["Koramangala", "Indiranagar", "HSR Layout", "Jayanagar", "JP Nagar", "Malleshwaram", "Electronic City"]
NOT_ZOMATO = ["Dine-in", "Takeaway", "Swiggy", "Catering"]
@pytest.mark.parametrize("question, call, run", [
    ("Sales for Whitefield excluding Zomato in October.", {"outlets": ["Whitefield"], "channels": NOT_ZOMATO, **OCT}, {"outlets": ["Whitefield"], "channels": NOT_ZOMATO, **OCT}),
    ("Sales for Whitefield excluding Zomato in October.", {**OCT}, {"outlets": ["Whitefield"], "channels": NOT_ZOMATO, **OCT}),
    ("Sales for Whitefield excluding Zomato in October.", {"channels": ["Zomato"], **OCT}, {"outlets": ["Whitefield"], "channels": NOT_ZOMATO, **OCT}),
    ("Sales excluding Whitefield in October", {**OCT}, {"outlets": EVERY_OTHER, **OCT}),
    ("Sales excluding Whitefield in October", {"outlets": ["Koramangala", "Indiranagar"], **OCT}, {"outlets": ["Koramangala", "Indiranagar"], **OCT}),
    ("Sales excluding Zomato and Swiggy in October", {**OCT}, {"channels": ["Dine-in", "Takeaway", "Catering"], **OCT}),
])
def test_what_the_question_leaves_out_is_left_out(settle, question, call, run):
    assert settle(question, ("sales_summary", call)) == ([("sales_summary", run)], [])


def test_a_report_that_cannot_leave_a_name_out_does_not_run_for_everyone(settle):
    ready, refused = settle("What do we owe vendors other than Amma Meat?", ("vendor_payables", {}))
    assert ready == [] and len(refused) == 1


# --- overdue is not outstanding

@pytest.mark.parametrize("question, call, run", [
    ("Which vendors are overdue?", ("vendor_payables", {}), {"status": "overdue"}),
    ("How much do we owe that is overdue?", ("vendor_payables", {"status": "outstanding"}), {"status": "overdue"}),
    ("How much do we owe vendors?", ("vendor_payables", {"status": "overdue"}), {}),
    ("Which bills are not yet due?", ("vendor_payables", {}), {"status": "not_yet_due"}),
    ("What is outstanding to vendors, and how much of it is overdue?", ("vendor_payables", {}), {}),        # asks for both: the full report has both
    ("Which catering clients are late?", ("catering_receivables", {}), {"status": "past_due"}),
    ("What do catering clients owe us?", ("catering_receivables", {"status": "past_due"}), {}),
    ("If we pay all overdue vendor bills, what is left in the bank?", ("cash_after_paying", {"pay": "all_outstanding"}), {"pay": "overdue"}),
    ("If we clear everything we owe, what is left in the bank?", ("cash_after_paying", {"pay": "overdue"}), {"pay": "all_outstanding"}),
])
def test_overdue_and_outstanding_follow_the_word_in_the_question(books, settle, question, call, run):
    assert settle(question, call) == ([(call[0], run)], [])
    tools.call(books, call[0], run)


def test_a_balance_asked_for_a_past_month_says_it_is_todays_position(books, notes):
    said = notes("What did we owe vendors in October?", ("vendor_payables", {}))[0]
    assert "as they stood on 30 Nov 2026" in said and "not as it was in October 2026" in said
    assert notes("What do we owe vendors?", ("vendor_payables", {})) == {}
    reply = Agent(books, ScriptedLLM([Choice([("vendor_payables", {})])]), today=TODAY).answer("c1", "What did we owe vendors in October?")
    assert reply.body.startswith("The books hold these balances as they stood on 30 Nov 2026 only.")


# --- names the books do not have, and several things asked at once

@pytest.mark.parametrize("question", ["Sales at Marathahalli?", "How did the Marathahalli outlet do?", "What were sales at our Yelahanka branch in October?"])
def test_an_outlet_the_books_do_not_have_is_said_so(settle, question):
    ready, refused = settle(question, ("sales_summary", {}))
    assert ready == [] and refused[0].startswith("I don't know an outlet called") and isinstance(refused[0], asked.ForOwner)


@pytest.mark.parametrize("question", [
    "Sales at Koramangala", "How were sales at Diwali?", "Sales outlet wise for October", "What was the Best outlet in November?", "Sales at HSR in October",
    "What do we owe at Amma Meat Suppliers?", "How are we doing at the Central Kitchen?", "Total outlet sales in October", "At Present what do we owe?"])
def test_an_ordinary_word_is_not_taken_for_an_unknown_outlet(books, question):
    assert asked.read(question, books, period_hints(books, TODAY)).problem == ""


def test_each_bank_type_asked_for_gets_its_own_figure(settle):
    rent, salary = ("bank_summary", {"category": "rent", **OCT}), ("bank_summary", {"category": "salary", **OCT})
    assert settle("Rent and salaries in October?", rent) == ([rent, salary], [])
    assert settle("Rent and salaries in October?", ("bank_summary", {**OCT})) == ([rent, salary], [])
    assert settle("Rent and salaries in October?", rent, salary) == ([rent, salary], [])
    assert settle("How much rent did we pay in October?", rent) == ([rent], [])


@pytest.mark.parametrize("args", [{"outlets": 13}, {"outlets": {"name": "Whitefield"}}, {"group_by": 5}, {"start_date": ["2026-10-01", "2026-10-07"]},
                                  {"outlets": [["Whitefield"]]}, {"channels": True}, {"outlets": None, "start_date": 20261001}])
def test_arguments_of_the_wrong_shape_never_crash_and_never_widen_the_answer(books, settle, args):
    ready, refused = settle("Whitefield sales in October", ("sales_summary", args))
    for name, fixed in ready:
        assert fixed["outlets"] == ["Whitefield"] and (fixed["start_date"], fixed["end_date"]) == (OCT["start_date"], OCT["end_date"])
    reply = Agent(books, ScriptedLLM([Choice([("sales_summary", args)]), Choice([("sales_summary", args)])]), today=TODAY).answer("c1", "Whitefield sales in October")
    assert "1,63,75,119" not in reply.text and ("₹23,29,601" in reply.text or "have not given a figure" in reply.text)


def test_a_slip_inside_the_check_itself_gives_no_figure(books, monkeypatch):
    monkeypatch.setattr(asked, "read", lambda *a: 1 / 0)
    ready, refused, _ = asked.settle("Whitefield sales in October", [("sales_summary", {})], books, period_hints(books, TODAY))
    assert ready == [] and len(refused) == 1


@pytest.mark.parametrize("question, call", [
    ("How much did we pay Amma Meat?", ("bank_summary", {})),
    ("How much do Zomato and Infynet owe us?", ("money_to_chase", {})),
    ("What is the position for Whitefield?", ("open_balances", {})),
    ("How many seats does Whitefield have?", ("run_sql", {"sql": "SELECT SUM(seats) AS seats FROM outlets"})),
])
def test_a_report_that_cannot_answer_for_the_name_asked_is_refused(settle, question, call):
    ready, refused = settle(question, call)
    assert ready == [] and len(refused) == 1 and not isinstance(refused[0], asked.ForOwner)


BOTH = ("aggregator_payouts", {"aggregator": "both", **OCT})
@pytest.mark.parametrize("question, calls", [
    ("Compare Zomato and Swiggy payouts in October", [BOTH]),
    ("Does Zomato pay less than Swiggy in October?", [BOTH]),
    ("Whitefield and Indiranagar sales in October", [("sales_summary", {"outlets": ["Whitefield"], **OCT}), ("sales_summary", {"outlets": ["Indiranagar"], **OCT})]),
    ("Which vendors are overdue, and what happens to cash if we pay them all this week?", [("vendor_payables", {"status": "overdue"}), ("cash_after_paying", {"pay": "overdue"})]),
    ("How many seats does Koramangala have?", [("run_sql", {"sql": "SELECT seats FROM outlets WHERE outlet = 'Koramangala'"})]),
    ("Who owes us money that is late?", [("money_to_chase", {})]),
])
def test_a_call_that_fits_the_question_is_left_alone(settle, question, calls):
    assert settle(question, *calls) == (calls, [])


def test_asked_about_one_name_the_all_in_one_report_gives_way_to_the_report_for_that_name(books, settle):
    assert settle("How much does Infynet owe us?", ("money_to_chase", {})) == ([("catering_receivables", {"client": "infynet"})], [])
    assert settle("How much does Zomato owe us?", ("money_to_chase", {})) == ([("aggregator_payouts", {"aggregator": "zomato"})], [])
    assert settle("Who owes us money that is late?", ("money_to_chase", {})) == ([("money_to_chase", {})], [])


def test_a_period_outside_the_books_is_said_so_even_when_no_report_was_chosen(settle):
    assert settle("What were sales in December?") == ([], ["The books only cover 1 Sep 2026 to 30 Nov 2026, so there is nothing for December 2026."])
    assert settle("What was our profit in October?") == ([], [])                    # inside the books: nothing to add


def test_what_we_owed_is_a_balance_not_what_we_bought(settle, notes):
    bought = ("purchases_summary", {"group_by": "vendor", **OCT})
    assert settle("What did we owe vendors in October?", bought) == ([("vendor_payables", {})], [])
    assert "as they stood on 30 Nov 2026" in notes("What did we owe vendors in October?", bought)[0]
    assert settle("What did we buy from vendors in October?", bought) == ([bought], [])
    assert settle("How much of what we bought in October is still unpaid?", bought) == ([bought], [])       # names both: left to the call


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


@pytest.mark.parametrize("question, figure", [
    ("White field sales from 1 to 7 October, excluding Zomato.", "₹4,27,019"),
    ("Indira nagar sales in October", "₹27,33,391"),
])
def test_an_outlet_name_split_in_two_is_still_that_outlet_without_the_model(books, question, figure):
    reply = Agent(books, ScriptedLLM(), today=TODAY).answer("split", question)
    assert figure in reply.text


def test_ordinary_words_are_not_taken_for_an_outlet(books):
    from books.basic import _outlets
    names = books.outlet_names
    for question in ("what were sales in october", "which outlet did best last month", "white and green field sales", "e city sales"):
        found = _outlets(f" {question} ", names)
        assert found == (["Electronic City"] if question.startswith("e city") else []), question
