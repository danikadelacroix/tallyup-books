"""The agent end to end, with a scripted stand-in for the model so the tests need no key and no network."""
import datetime as dt

import pytest

from books import basic
from books.agent import CANNOT, Agent, period_hints
from books.llm import Choice, LLMError, ScriptedLLM

TODAY = dt.date(2026, 12, 15)
ZOMATO_OCT = ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"})
GOOD = "Zomato paid ₹23,00,066.65 into the bank in October 2026. It is short by ₹1,20,126.12 against what it owed."


def make(books, choices=None, texts=None, heard="", worded=True):
    llm = ScriptedLLM(choices, texts, heard)
    return Agent(books, llm, today=TODAY, worded=worded), llm


def test_a_question_becomes_a_checked_reply_with_sources(books):
    agent, _ = make(books, [Choice([ZOMATO_OCT])], [GOOD])
    reply = agent.answer("c1", "How much did Zomato pay us in October, and does it match our sales?")
    assert reply.text.startswith(GOOD)
    assert "How I read it:" in reply.text and "From: Aggregator payouts (Zomato, payout date in October 2026, 40 rows)" in reply.text
    assert reply.meta["guard"] == "passed" and reply.meta["calls"][0]["name"] == "aggregator_payouts"


def test_a_wrong_figure_from_the_model_is_never_sent(books):
    wrong = "Zomato paid ₹23,00,660.65 in October 2026."
    agent, llm = make(books, [Choice([ZOMATO_OCT])], [wrong, GOOD])
    reply = agent.answer("c1", "How much did Zomato pay us in October?")
    assert "23,00,660.65" not in reply.text and reply.text.startswith(GOOD)
    assert reply.meta["guard"] == "passed on second try"
    assert "23,00,660.65" in llm.seen[-1]["prompt"]                   # the model was told which figure was wrong


def test_two_bad_drafts_fall_back_to_the_computed_answer(books):
    agent, _ = make(books, [Choice([ZOMATO_OCT])], ["Zomato paid about ₹23 lakh.", "Zomato paid ₹23,00,067."])
    reply = agent.answer("c1", "How much did Zomato pay us in October?")
    assert reply.text.startswith("Zomato paid ₹23,00,066.65 into the bank in October 2026: 38 credits")
    assert "23 lakh" not in reply.text and "23,00,067" not in reply.text
    assert reply.meta["guard"].startswith("failed twice")


OVERDUE_AND_CASH = [("vendor_payables", {"status": "overdue"}), ("cash_after_paying", {"pay": "overdue"})]
HALF = "31 vendors are overdue for ₹18,60,082.70 across 39 bills. The bank balance today is ₹1,91,65,031.95."
WHOLE = "31 vendors are overdue for ₹18,60,082.70. Paying them all takes the bank from ₹1,91,65,031.95 to ₹1,73,04,949.25."


def test_a_reply_that_skips_the_figure_asked_for_is_written_again(books):
    """Every figure in HALF is true, but it never says what happens to cash, which is the question."""
    agent, llm = make(books, [Choice(OVERDUE_AND_CASH)], [HALF, WHOLE])
    reply = agent.answer("c1", "Which vendors are overdue, and what happens to cash if we pay them all this week?")
    assert reply.text.startswith(WHOLE) and reply.meta["guard"] == "passed on second try"
    assert "Bank balance after paying them: ₹1,73,04,949.25" in llm.seen[-1]["prompt"]      # the model was told what it left out


def test_two_replies_that_skip_it_fall_back_to_the_computed_answer(books):
    agent, _ = make(books, [Choice(OVERDUE_AND_CASH)], [HALF, HALF])
    reply = agent.answer("c1", "Which vendors are overdue, and what happens to cash if we pay them all this week?")
    assert "₹1,73,04,949.25" in reply.text and "₹18,60,082.70" in reply.text
    assert reply.meta["guard"].startswith("failed twice")


def test_every_query_states_its_own_key_figure(books):
    """The plain computed answer is what is sent when the model fails, so it must itself pass the key-figure check."""
    from books import guard, tools
    for name, args in [("vendor_payables", {}), ("vendor_payables", {"status": "overdue"}), ("vendor_payables", {"vendor": "Green Valley"}),
                       ("cash_after_paying", {"pay": "overdue"}), ("cash_after_paying", {"pay": "all_outstanding"}),
                       ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"}),
                       ("aggregator_payouts", {"aggregator": "both", "by_outlet": True}),
                       ("catering_receivables", {}), ("catering_receivables", {"client": "Infynet"}), ("money_to_chase", {})]:
        result = tools.call(books, name, args)
        assert any(f.key for f in result.facts), name
        assert guard.left_out(result.as_text(8, True), [result]) == [], (name, args)


def test_model_down_while_wording_still_answers(books):
    agent, _ = make(books, [Choice([ZOMATO_OCT])], [LLMError("quota")])
    reply = agent.answer("c1", "How much did Zomato pay us in October?")
    assert "₹23,00,066.65" in reply.text and "₹1,20,126.12" in reply.text


@pytest.mark.parametrize("question, must_contain", [
    ("How much did Zomato pay us in October, and does it match our sales?", ["₹23,00,066.65", "₹28,83,611", "₹1,20,126.12"]),
    ("Which vendors haven't we paid, and how much do we owe them?", ["41 vendors", "₹42,11,215.50"]),
    ("Which outlet did best last month?", ["Koramangala", "₹24,01,319", "November 2026"]),
    ("Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?", ["Whitefield", "₹1,28,473.27"]),
    ("Which vendors are overdue, and what happens to cash if we pay them all this week?", ["₹18,60,082.70", "₹1,73,04,949.25"]),
])
def test_model_down_completely_the_everyday_questions_still_work(books, question, must_contain):
    agent, _ = make(books)                                           # nothing scripted: every model call fails
    reply = agent.answer("c1", question)
    assert reply.meta["mode"] == "basic"
    for text in must_contain:
        assert text in reply.text
    assert "Basic mode" in reply.text


def test_follow_up_sees_the_earlier_question_and_arguments(books):
    swiggy = ("aggregator_payouts", {"aggregator": "swiggy", "start_date": "2026-10-01", "end_date": "2026-10-31"})
    agent, llm = make(books, [Choice([ZOMATO_OCT]), Choice([swiggy])], [GOOD, "Swiggy paid ₹21,57,094.89 in October 2026."])
    agent.answer("c1", "How much did Zomato pay us in October?")
    reply = agent.answer("c1", "and Swiggy?")
    prompt = [call["prompt"] for call in llm.seen if call["job"] == "choose"][-1]
    assert "User: How much did Zomato pay us in October?" in prompt
    assert '"aggregator": "zomato"' in prompt and '"start_date": "2026-10-01"' in prompt
    assert prompt.endswith("New message from the user:\nand Swiggy?")
    assert "₹21,57,094.89" in reply.text
    other_chat = Agent(books, ScriptedLLM([Choice([swiggy])], ["Swiggy paid ₹21,57,094.89 in October 2026."]), agent.memory, TODAY, worded=True)
    other_chat.answer("c2", "and Swiggy?")
    assert other_chat.llm.seen[0]["prompt"] == "and Swiggy?"         # another chat does not see this one's history


def test_reset_forgets_the_conversation(books):
    agent, llm = make(books, [Choice([ZOMATO_OCT]), Choice([ZOMATO_OCT])], [GOOD, GOOD])
    agent.answer("c1", "How much did Zomato pay us in October?")
    agent.forget("c1")
    agent.answer("c1", "and Swiggy?")
    assert [c for c in llm.seen if c["job"] == "choose"][1]["prompt"].startswith("and Swiggy?")       # no earlier turns above it


def test_question_the_books_cannot_answer(books):
    said = "The books don't have cost of food sold or stock, so I can't work out profit. I can show sales, purchases, salaries and rent."
    agent, _ = make(books, [Choice([], said)])
    reply = agent.answer("c1", "What was our profit in October?")
    assert reply.text == said and reply.meta["calls"] == []


def test_a_figure_with_no_computation_behind_it_is_blocked(books):
    agent, _ = make(books, [Choice([], "Your profit in October was about ₹12,50,000.")])
    reply = agent.answer("c1", "What was our profit in October?")
    assert reply.text == CANNOT and "12,50,000" not in reply.text
    assert reply.meta["guard"].startswith("blocked")


def test_unknown_outlet_is_explained_not_guessed(books):
    bad = ("sales_summary", {"outlets": ["Marathahalli"]})
    agent, llm = make(books, [Choice([bad])])
    reply = agent.answer("c1", "How did Marathahalli do?")
    assert reply.text == ("I don't know an outlet called 'Marathahalli'. The outlets are: Koramangala, Indiranagar, HSR Layout, Whitefield, "
                          "Jayanagar, JP Nagar, Malleshwaram, Electronic City.")
    assert len(llm.seen) == 1 and reply.results == []                 # said straight away: the model is not asked to guess another outlet
    agent, _ = make(books, [Choice([("sales_summary", {})])])         # and when the model drops the name it does not become the chain total
    assert agent.answer("c1", "What were sales at Marathahalli in October?").text.startswith("I don't know an outlet called 'Marathahalli'")


def test_month_outside_the_books_says_so(books):
    december = ("sales_summary", {"start_date": "2026-12-01", "end_date": "2026-12-31"})
    agent, _ = make(books, [Choice([december]), LLMError("down")])
    reply = agent.answer("c1", "What were sales in December?")
    assert "The books only cover 1 Sep 2026 to 30 Nov 2026" in reply.text


def test_long_lists_come_with_a_pdf(books):
    agent, _ = make(books, [Choice([("vendor_payables", {})]), Choice([("sales_summary", {"group_by": ["outlet"]})]), Choice([("sales_summary", {})])],
                    ["You owe 41 vendors ₹42,11,215.50. The full list is in the attached PDF.", "Koramangala leads.", "Net sales ₹4,55,42,119."])
    assert agent.answer("c1", "Which vendors haven't we paid?").wants_pdf is True          # 41 rows
    assert agent.answer("c1", "sales by outlet").wants_pdf is False                        # 8 rows fit in chat
    assert agent.answer("c1", "total sales as a pdf please").wants_pdf is True             # asked for a file


def test_voice_note_reply_says_what_was_heard(books):
    agent, _ = make(books, [Choice([ZOMATO_OCT])], [GOOD], heard="How much did Zomato pay us in October?")
    question = agent.hear(b"fake-ogg-bytes")
    reply = agent.answer("c1", question, heard=True)
    assert reply.text.startswith('Heard: "How much did Zomato pay us in October?"')
    assert make(books, heard="UNCLEAR")[0].hear(b"x") == ""


def test_last_month_is_worked_out_in_code(books):
    assert period_hints(books, dt.date(2026, 12, 15))["last_month"] == ("2026-11-01", "2026-11-30")
    assert period_hints(books, dt.date(2026, 11, 10))["last_month"] == ("2026-10-01", "2026-10-31")
    assert period_hints(books, dt.date(2027, 3, 1))["last_month"] == ("2026-11-01", "2026-11-30")     # outside the books: latest full month
    assert period_hints(books, dt.date(2026, 12, 15))["last_week"] == ("2026-11-23", "2026-11-29")


# --------------------------------------------------------------------------------------------------------------------- loopholes

def test_an_amount_typed_in_the_question_cannot_come_back_as_an_answer(books):
    """With no report run there is nothing to check against. The amount in the question used to make the same amount in the reply pass."""
    for said in ("Yes, Koramangala crossed 30 lakh last month.", "Yes, you made ₹30,00,000.", "Roughly thirty lakh rupees.", "About 12 of them."):
        agent, _ = make(books, [Choice([], said)])
        reply = agent.answer("c1", "Did Koramangala cross 30 lakh (₹30,00,000) last month? Today is the 12th.")
        assert reply.text == CANNOT and reply.meta["guard"].startswith("blocked"), said
    agent, _ = make(books, [Choice([], "The books cover 1 Sep 2026 to 30 Nov 2026 for all 8 outlets.")])
    assert agent.answer("c1", "what period do you have?").text.startswith("The books cover 1 Sep 2026 to 30 Nov 2026")


def test_a_follow_up_about_another_month_is_not_answered_from_the_earlier_result(books):
    """'And in November?' answered by running October again: the dates are put right from the question before anything is computed."""
    november = ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-11-01", "end_date": "2026-11-30"})
    right = "Zomato paid ₹18,81,799.09 into the bank in November 2026."
    agent, llm = make(books, [Choice([ZOMATO_OCT]), Choice([ZOMATO_OCT]), Choice([november])], [GOOD, right])
    agent.answer("c1", "How much did Zomato pay us in October?")
    assert agent.answer("c1", "and in November?").text.startswith(right)
    agent, _ = make(books, [Choice([ZOMATO_OCT])] * 3, [GOOD])           # the model repeats October: November still runs
    agent.answer("c1", "How much did Zomato pay us in October?")
    reply = agent.answer("c1", "and in November?")
    assert reply.text.startswith("Zomato paid ₹18,81,799.09 into the bank in November 2026") and "23,00,066.65" not in reply.text


def test_a_figure_given_to_the_wrong_outlet_is_never_sent(books):
    november = ("sales_summary", {"group_by": ["outlet"], "start_date": "2026-11-01", "end_date": "2026-11-30"})
    wrong = "Indiranagar did best in November 2026 with net sales of ₹24,01,319."
    right = "Koramangala did best in November 2026 with net sales of ₹24,01,319."
    agent, _ = make(books, [Choice([november])], [wrong, right])
    reply = agent.answer("c1", "Which outlet did best last month?")
    assert reply.text.startswith(right) and reply.meta["guard"] == "passed on second try"


HINTS = {"year": 2026, "last_month": ("2026-11-01", "2026-11-30"), "last_week": ("2026-11-23", "2026-11-29")}
OUTLETS = ["Koramangala", "Indiranagar", "HSR Layout", "Whitefield", "Jayanagar", "JP Nagar", "Malleshwaram", "Electronic City"]


def test_basic_mode_keeps_the_outlet_named_in_the_question():
    assert basic.guess("Koramangala sales in October", HINTS, OUTLETS) == [
        ("sales_summary", {"start_date": "2026-10-01", "end_date": "2026-10-31", "outlets": ["Koramangala"]})]
    assert basic.guess("compare Koramangala and Indiranagar sales last month", HINTS, OUTLETS) == [
        ("sales_summary", {"start_date": "2026-11-01", "end_date": "2026-11-30", "group_by": ["outlet"], "outlets": ["Koramangala", "Indiranagar"]})]
    assert basic.guess("What problems did you find in the data?", HINTS, OUTLETS) == [("data_quality", {})]
    assert basic.guess("how much rent do we pay for HSR?", HINTS, OUTLETS) == [("bank_summary", {"category": "rent", "outlets": ["HSR Layout"]})]
    assert basic.guess("Zomato payouts for E-City and JP Nagar last month", HINTS, OUTLETS)[0][1]["outlets"] == ["JP Nagar", "Electronic City"]


def test_basic_mode_does_not_answer_for_everyone_when_it_cannot_narrow_to_the_outlet():
    assert basic.guess("which vendors does Whitefield owe?", HINTS, OUTLETS) == []
    assert basic.guess("which vendors do we owe?", HINTS, OUTLETS) == [("vendor_payables", {"status": "outstanding"})]


def test_basic_mode_reads_two_months_as_the_range_between_them():
    assert basic.guess("sales from September to November", HINTS, OUTLETS) == [
        ("sales_summary", {"start_date": "2026-09-01", "end_date": "2026-11-30", "group_by": ["month"]})]
    assert basic.guess("petty cash in oct and nov", HINTS, OUTLETS) == [("petty_cash", {"start_date": "2026-10-01", "end_date": "2026-11-30"})]


def test_model_down_an_outlet_question_is_answered_for_that_outlet_only(books):
    agent, _ = make(books)
    reply = agent.answer("c1", "How much did Koramangala sell in November?")
    assert "₹24,01,319" in reply.text and "₹1,45,88,351" not in reply.text and "Basic mode" in reply.text


def test_garbled_arguments_twice_still_get_the_right_report(books):
    """Seen in a live run: the model sent an argument that does not exist, twice."""
    garbled = Choice([("vendor_payables", {"kind": "owed"})])
    agent, _ = make(books, [garbled, garbled], ["You owe the five Green Valley vendors ₹4,18,147.60."])
    reply = agent.answer("c1", "What do we owe the Green Valley vendors?")
    assert reply.text.startswith("You owe the five Green Valley vendors ₹4,18,147.60.")


# --- the default: the reply is the computed text, and the model never writes it

OCTOBER = {"start_date": "2026-10-01", "end_date": "2026-10-31"}
NOVEMBER = {"start_date": "2026-11-01", "end_date": "2026-11-30"}
RIGHT_FIGURES_WRONG_WORDS = [
    ("What were sales in October?", ("sales_summary", OCTOBER),
     "Net sales for October 2026 were ₹1,74,98,579."),                                                      # that is the gross figure
    ("What do we owe Amma Meat?", ("vendor_payables", {"vendor": "Amma Meat"}),
     "You owe Amma Meat ₹2,32,970. ₹59,180 of it is overdue and ₹1,73,790 is not yet due."),                # the two are swapped
    ("Which vendors haven't we paid?", ("vendor_payables", {}),
     "₹42,11,215.50 is overdue to your vendors as of 30 Nov 2026."),                                        # outstanding, not overdue
    ("Which outlet did best last month?", ("sales_summary", {"group_by": ["outlet"], **NOVEMBER}),
     "Koramangala was your worst outlet in November 2026 with net sales of ₹24,01,319."),                   # it was the best
    ("How much did Zomato pay us in October?", ZOMATO_OCT,
     "Zomato paid ₹28,83,611 into the bank in October 2026, against sales of ₹23,00,066.65."),              # sales and payout swapped
    ("Did Koramangala cross 30 lakh in November?", ("sales_summary", {"outlets": ["Koramangala"], **NOVEMBER}),
     "Yes, Koramangala crossed that mark in November 2026 with net sales of ₹24,01,319."),                  # it did not
]


@pytest.mark.parametrize("question, call, wrong", RIGHT_FIGURES_WRONG_WORDS)
def test_the_model_does_not_write_the_reply(books, question, call, wrong):
    """A number guard can match figures, not meaning: each of these passes it. So by default the model is never asked to word a reply."""
    agent, _ = make(books, [Choice([call])], [wrong], worded=True)
    assert agent.answer("c1", question).text.startswith(wrong)                 # with the option on, it is sent as written
    agent, llm = make(books, [Choice([call])], [wrong], worded=False)
    reply = agent.answer("c1", question)
    assert wrong not in reply.text
    assert reply.body.startswith(reply.results[0].as_text(8, reply.wants_pdf))                  # the text the query function wrote
    assert [seen["job"] for seen in llm.seen] == ["choose"]                    # the model picked the report and did nothing else
    assert reply.meta["mode"] == "model" and reply.note == ""                  # not basic mode: follow-ups and odd questions still work


def test_a_follow_up_works_when_the_reply_is_the_computed_text(books):
    swiggy = ("aggregator_payouts", {"aggregator": "swiggy", **OCTOBER})
    agent, llm = make(books, [Choice([ZOMATO_OCT]), Choice([swiggy])], worded=False)
    assert agent.answer("c1", "How much did Zomato pay us in October?").text.startswith("Zomato paid ₹23,00,066.65 into the bank in October 2026")
    assert agent.answer("c1", "and Swiggy?").text.startswith("Swiggy paid ₹21,57,094.89 into the bank in October 2026")
    assert "Zomato paid ₹23,00,066.65" in [c for c in llm.seen if c["job"] == "choose"][1]["prompt"]       # the earlier answer is remembered


def test_model_wording_is_off_unless_switched_on(monkeypatch):
    from books.config import Settings
    monkeypatch.delenv("WORDED_REPLIES", raising=False)
    assert Settings.load().worded_replies is False and Agent.__init__.__defaults__[-1] is False
    monkeypatch.setenv("WORDED_REPLIES", "1")
    assert Settings.load().worded_replies is True


def test_a_two_part_answer_does_not_print_the_same_list_twice(books):
    calls = [("vendor_payables", {"status": "overdue"}), ("cash_after_paying", {"pay": "overdue"})]
    agent, _ = make(books, [Choice(calls)], worded=False)
    reply = agent.answer("c1", "Which vendors are overdue, and what happens to cash if we pay them all this week?")
    assert reply.body.count("By vendor:") == 1 and reply.body.count("Amma Meat Suppliers Pvt Ltd: Outstanding") == 1
    assert "31 vendors are overdue for ₹18,60,082.70" in reply.body and "to ₹1,73,04,949.25" in reply.body


def test_a_one_line_lookup_is_not_repeated_as_a_list(books):
    lookup = ("run_sql", {"sql": "SELECT seats, manager FROM outlets WHERE outlet = 'Koramangala'", "what": "Koramangala seats and manager"})
    agent, _ = make(books, [Choice([lookup])], worded=False)
    assert agent.answer("c1", "How many seats does Koramangala have and who manages it?").body == "Koramangala seats and manager: seats 90, manager Prakash Shetty."
    amma = ("vendor_payables", {"vendor": "Amma Meat"})                         # a one-row list that adds something is kept
    agent, _ = make(books, [Choice([amma])], worded=False)
    assert "Days overdue 5 days" in agent.answer("c1", "What do we owe Amma Meat?").body


def test_a_pdf_that_comes_with_a_short_answer_is_mentioned(books):
    rent = ("bank_summary", {"category": "rent", **NOVEMBER})                    # one line in chat, nine bank entries in the PDF
    agent, _ = make(books, [Choice([rent])], worded=False)
    reply = agent.answer("c1", "What did we pay in rent in November?")
    assert reply.wants_pdf and reply.body.startswith("Rent paid out in November 2026: ₹18,45,000 across 9 bank entries.")
    assert reply.body.endswith("The full detail is in the PDF.")


# --- the model is down: the keyword rules pick the report, and the question check still sets the dates and names

@pytest.mark.parametrize("question, said", [
    ("Sales in October 2025?", ["The books only cover 1 Sep 2026 to 30 Nov 2026, so there is nothing for October 2025."]),
    ("Sales in January 2027?", ["so there is nothing for January 2027"]),
    ("Sales on 31 November?", ["November has 30 days, so there is no 31 November."]),
    ("Sales on 2026-10-01?", ["Net sales for 1 Oct 2026: ₹4,29,667"]),
    ("Sales on 1 October 2026?", ["Net sales for 1 Oct 2026: ₹4,29,667"]),
    ("Sales from 1 to 7 October?", ["Net sales for 1 to 7 Oct 2026: ₹37,96,230"]),
    ("Sales on 10 October by outlet?", ["Net sales for 10 Oct 2026: ₹5,62,554"]),
    ("Sales in the last week of October", ["Net sales for 25 to 31 Oct 2026: ₹37,52,775"]),
    ("Sales yesterday?", ["Net sales for 29 Nov 2026: ₹5,83,449"]),
    ("Sales at Marathahalli?", ["I don't know an outlet called 'Marathahalli'"]),
    ("October salaries?", ["Salaries paid out in October 2026: ₹32,40,000"]),
    ("Rent and salaries in October?", ["Rent paid out in October 2026: ₹18,45,000", "Salaries paid out in October 2026: ₹32,40,000"]),
    ("Zomato sales in October?", ["Net sales for October 2026 (Zomato): ₹28,83,611"]),
    ("Whitefield sales excluding Zomato in October", ["₹19,51,257"]),
    ("Which vendors are overdue?", ["31 vendors are overdue for ₹18,60,082.70"]),
])
def test_model_down_an_everyday_question_is_answered_as_it_was_asked(books, question, said):
    reply = make(books)[0].answer("c1", question)
    assert reply.meta["mode"] == "basic" and all(s in reply.text for s in said)
    assert "1,63,75,119" not in reply.text and "4,55,42,119" not in reply.text          # never the whole month or all the data instead


@pytest.mark.parametrize("first, then, said, call", [
    ("How much did Zomato pay us in October?", "And Swiggy?", "Swiggy paid ₹21,57,094.89 into the bank in October 2026",
     ("aggregator_payouts", {"aggregator": "swiggy", "start_date": "2026-10-01", "end_date": "2026-10-31"})),
    ("How much did Zomato pay us in October?", "Break that down by outlet", "By outlet, Whitefield has the biggest gap between October 2026 sales and payouts",
     ("aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31", "by_outlet": True})),
    ("How much did Swiggy pay us in October?", "And November?", "Swiggy paid ₹21,17,388.93 into the bank in November 2026",
     ("aggregator_payouts", {"aggregator": "swiggy", "start_date": "2026-11-01", "end_date": "2026-11-30"})),
    ("Whitefield sales in October", "And Indiranagar?", "Net sales for October 2026 (Indiranagar): ₹27,33,391",
     ("sales_summary", {"start_date": "2026-10-01", "end_date": "2026-10-31", "outlets": ["Indiranagar"]})),
    ("Whitefield sales in October", "and by channel?", "Net sales for October 2026 (Whitefield): ₹23,29,601",
     ("sales_summary", {"start_date": "2026-10-01", "end_date": "2026-10-31", "outlets": ["Whitefield"], "group_by": ["channel"]})),
    ("Which vendors are overdue?", "And if we pay them all?", "Paying all overdue vendor bills takes ₹18,60,082.70", ("cash_after_paying", {"pay": "overdue"})),
    ("Whitefield sales in October", "and which vendors are overdue?", "31 vendors are overdue for ₹18,60,082.70", ("vendor_payables", {"status": "overdue"})),
])
def test_model_down_a_follow_up_builds_on_the_answer_before(books, first, then, said, call):
    agent, _ = make(books)
    agent.answer("c1", first)
    reply = agent.answer("c1", then)
    assert said in reply.text and [(c["name"], c["args"]) for c in reply.meta["calls"]] == [call]


def test_model_down_a_follow_up_the_report_cannot_split_that_way_is_not_answered_with_something_else(books):
    agent, _ = make(books)
    agent.answer("c1", "Which vendors are overdue?")
    assert agent.answer("c1", "Break that down by cashier").results == []


def test_basic_mode_tells_a_sales_question_about_zomato_from_a_payout_question():
    assert basic.guess("Zomato sales in October?", HINTS, OUTLETS)[0][0] == "sales_summary"
    assert basic.guess("How much did Zomato pay us in October?", HINTS, OUTLETS)[0][0] == "aggregator_payouts"
    assert basic.guess("Is Swiggy short on any payout?", HINTS, OUTLETS)[0][0] == "aggregator_payouts"
    assert basic.guess("October salaries?", HINTS, OUTLETS) == [("bank_summary", {"start_date": "2026-10-01", "end_date": "2026-10-31", "category": "salary"})]


def test_why_a_report_could_not_run_is_said_in_the_codes_words_not_the_models(books):
    past = ("sales_summary", {"start_date": "2025-10-01", "end_date": "2025-10-31"})
    invented = "I only have 2026. Would you like October 2026 instead? It was a strong month."
    agent, _ = make(books, [Choice([past]), Choice([], invented)], worded=False)
    assert agent.answer("c1", "Sales in October 2025?").text == "The books only cover 1 Sep 2026 to 30 Nov 2026, so there is nothing for October 2025."


def test_a_malformed_call_from_the_model_never_reaches_the_person_as_jargon(books):
    bad = ("sales_summary", {"group_by": 5, "outlets": 13})
    reply = make(books, [Choice([bad]), Choice([bad])])[0].answer("c1", "Whitefield sales in October")
    assert reply.text.startswith("Net sales for October 2026 (Whitefield): ₹23,29,601") and "group_by" not in reply.text
