"""The number guard: a reply may only carry figures the query produced."""
import pytest

from books import guard, tools
from books.agent import BASIC_NOTE, Reply, _join, chat_footer

OCT = {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"}
NOV = {"group_by": ["outlet"], "start_date": "2026-11-01", "end_date": "2026-11-30"}


@pytest.fixture(scope="module")
def zomato(books):
    return tools.call(books, "aggregator_payouts", OCT)


def test_exact_figures_pass(zomato):
    reply = ("Zomato paid ₹23,00,066.65 in October 2026 across 38 credits. It should have paid ₹24,20,192.77, "
             "so it is short by ₹1,20,126.12. Whitefield's week of 21 to 27 Sep 2026 (₹63,764.27) never arrived.")
    assert guard.check(reply, [zomato]) == []


def test_a_changed_digit_is_caught(zomato):
    assert guard.check("Zomato paid ₹23,00,066.56 in October 2026.", [zomato]) == ["23,00,066.56"]


def test_rounding_is_caught(zomato):
    assert guard.check("Zomato paid about ₹23 lakh in October.", [zomato]) == ["23 lakh"]
    assert guard.check("Zomato paid ₹23,00,067 in October.", [zomato]) == ["23,00,067"]


def test_a_worked_out_percentage_is_caught(zomato):
    assert guard.check("That is 79.76% of October sales.", [zomato]) == ["79.76"]


def test_a_worked_out_sum_is_caught(zomato):
    # 63,764.27 + 55,161.85 is true arithmetic, but the result never states it, so the model may not either
    assert guard.check("Two payouts worth ₹1,18,926.12 never arrived.", [zomato]) == ["1,18,926.12"]


def test_same_figure_written_another_way_passes(zomato):
    assert guard.check("Zomato paid Rs 2300066.65, short by INR 1,20,126.12.", [zomato]) == []


def test_list_numbering_and_small_counts_of_listed_rows_pass(books):
    vendors = tools.call(books, "vendor_payables", {})
    reply = "The top 3 are:\n1. Ashirwad Oil Mills & Sons ₹4,96,146\n2. Om Sai Wholesale Traders Agencies ₹4,18,225.50\n3. Malnad Oil Mills Pvt Ltd ₹3,28,566"
    assert guard.check(reply, [vendors]) == []


def test_ids_copied_from_the_result_pass(books):
    chase = tools.call(books, "money_to_chase", {})
    assert guard.check("Chase Zomato for ZMT189047360927 (₹63,764.27) and invoice NO/CAT/260117 (₹1,10,250).", [chase]) == []


def test_an_amount_the_user_typed_is_not_proof(zomato, books):
    """'Did we cross 25,00,000?' must not make 'yes, 25,00,000' pass: only a day, a small count or a year is taken from the question."""
    assert guard.check("Yes, Zomato paid ₹25,00,000.", [zomato], "did Zomato pay us 25,00,000 in October?") == ["25,00,000"]
    november = tools.call(books, "sales_summary", NOV)
    assert guard.check("Yes, Koramangala crossed 30 lakh in November 2026.", [november], "Did Koramangala cross 30 lakh last month?") == ["30 lakh"]
    assert guard.check("Sales on 2 Oct 2026 are not in this result.", [zomato], "what did we sell on 2 October 2026?") == []


def test_sign_does_not_matter(books):
    variance = tools.call(books, "cash_upi_variance", {})
    assert guard.check("The counters are short by ₹12,370 net.", [variance]) == []


ANSWERS = [
    ("sales_summary", {}), ("sales_summary", {"group_by": ["outlet"], "start_date": "2026-11-01", "end_date": "2026-11-30"}),
    ("sales_summary", {"group_by": ["channel", "month"], "view": "aggregator_costs"}), ("sales_summary", {"group_by": ["weekday"], "view": "payments"}),
    ("aggregator_payouts", OCT), ("aggregator_payouts", {**OCT, "by_outlet": True}), ("aggregator_payouts", {"aggregator": "both"}),
    ("aggregator_payouts", {**OCT, "basis": "order_weeks", "by_outlet": True}),
    ("vendor_payables", {}), ("vendor_payables", {"status": "overdue"}), ("vendor_payables", {"vendor": "Green Valley"}),
    ("vendor_payables", {"status": "due_soon"}), ("cash_after_paying", {}), ("cash_after_paying", {"pay": "all_outstanding"}),
    ("purchases_summary", {}), ("purchases_summary", {"group_by": "vendor"}), ("catering_receivables", {}),
    ("catering_receivables", {"status": "all"}), ("money_to_chase", {}), ("cash_upi_variance", {}),
    ("cash_upi_variance", {"group_by": "cashier"}), ("petty_cash", {}), ("petty_cash", {"group_by": "item", "only_without_bill": True}),
    ("bank_summary", {}), ("bank_summary", {"category": "rent"}), ("bank_summary", {"group_by": "month"}),
    ("open_balances", {}), ("data_quality", {}),
]


@pytest.mark.parametrize("name, args", ANSWERS)
def test_every_computed_answer_passes_its_own_guard(books, name, args):
    """The plain answer built in code is the fallback when the model fails, so it must always be sendable."""
    result = tools.call(books, name, args)
    assert result.headline, "every result needs a plain-language answer"
    assert guard.check(result.as_text() + "\n" + result.footer(), [result], names=tuple(books.outlet_names)) == []


@pytest.mark.parametrize("name, args", ANSWERS)
def test_trimming_a_reply_to_fit_a_message_never_changes_or_splits_a_figure(books, name, args):
    """WhatsApp takes 1,600 characters. A longer reply loses notes first, then the tail of the answer, at a word break."""
    result = tools.call(books, name, args)
    body = result.as_text()
    reply = Reply(text=_join(body, chat_footer([result], False), BASIC_NOTE), body=body, results=[result], note=BASIC_NOTE)
    for limit in (1500, 900, 450):
        fitted = reply.fitted(limit)
        assert len(fitted) <= limit
        assert guard.check(fitted, [result], names=tuple(books.outlet_names)) == []
        assert set(guard.numbers_in(fitted)) <= set(guard.numbers_in(reply.text))
        if not fitted.startswith(body):                                  # the answer itself was shortened
            kept = fitted[:fitted.index("…\n\nReply PDF for the full answer.")]
            assert body.startswith(kept) and body[len(kept)] in " ,;:\n"


# ---------------------------------------------------------------------------------------------------------------------
# A right figure in the wrong place. Each reply below uses only figures the result contains, and each was once sent.

def rejects(reply, results, books, question=""):
    return guard.check(reply, results, question, names=tuple(books.outlet_names))


def test_a_figure_cannot_move_to_another_row(books):
    november = tools.call(books, "sales_summary", NOV)
    assert rejects("Indiranagar did best in November 2026 with net sales of ₹24,01,319.", [november], books) \
        == ["24,01,319 (not the figure for Indiranagar)"]
    assert rejects("Koramangala did best in November 2026 with net sales of ₹24,01,319.", [november], books) == []
    months = tools.call(books, "sales_summary", {"group_by": ["month"]})
    assert rejects("September was the best month at ₹1,63,75,119.", [months], books) == ["1,63,75,119 (not the figure for September)"]
    assert rejects("October was the best month at ₹1,63,75,119, ahead of November at ₹1,45,88,351.", [months], books) == []


def test_a_figure_cannot_move_to_the_other_result(books):
    zomato = tools.call(books, "aggregator_payouts", OCT)
    swiggy = tools.call(books, "aggregator_payouts", {**OCT, "aggregator": "swiggy"})
    assert rejects("Zomato paid ₹23,00,066.65 and Swiggy paid ₹21,57,094.89 in October 2026.", [zomato, swiggy], books) == []
    assert rejects("Zomato paid ₹21,57,094.89 and Swiggy paid ₹23,00,066.65 in October 2026.", [zomato, swiggy], books) \
        == ["21,57,094.89 (not the figure for Zomato)", "23,00,066.65 (not the figure for Swiggy)"]
    assert rejects("• Zomato: ₹21,57,094.89\n• Swiggy: ₹23,00,066.65", [zomato, swiggy], books) != []


def test_a_name_or_month_the_result_does_not_cover_is_caught(books):
    """A follow-up answered from the earlier result: the figures are real, the subject is not."""
    zomato = tools.call(books, "aggregator_payouts", OCT)
    assert rejects("In November 2026 Zomato paid ₹23,00,066.65.", [zomato], books) == ["November (the result is not for that month)"]
    assert rejects("Swiggy paid ₹23,00,066.65 in October 2026.", [zomato], books) == ["Swiggy (the result has nothing for Swiggy)"]
    rent = tools.call(books, "bank_summary", {"category": "salary"})
    assert rejects("Indiranagar paid ₹96,30,000 in salaries.", [rent], books) == ["Indiranagar (the result has nothing for Indiranagar)"]


def test_a_figure_must_be_the_kind_the_reply_says_it_is(books):
    overdue = tools.call(books, "vendor_payables", {"status": "overdue"})
    assert rejects("31 vendors are overdue for ₹18,60,082.70 across 39 bills.", [overdue], books) == []
    assert rejects("3 vendors are overdue for ₹18,60,082.70 across 9 bills.", [overdue], books) \
        == ["3 vendors (not a count of vendors in the result)", "9"]
    assert rejects("31 vendors are overdue across 2 bills.", [overdue], books) == ["2 bills (not a count of bills in the result)"]
    assert rejects("0 vendors are overdue.", [overdue], books) == ["0 vendors (not a count of vendors in the result)"]
    assert rejects("That is about 10% of what you owe, up 12% on last month.", [overdue], books) == ["10", "12% (not a percentage in the result)"]
    assert rejects("₹31 is overdue.", [overdue], books) == ["₹31 (not a rupee amount in the result)"]
    assert rejects("Across all 8 outlets, 31 vendors are overdue.", [overdue], books) == []


def test_a_negative_figure_keeps_its_sign_and_an_estimate_its_label(books):
    variance = tools.call(books, "cash_upi_variance", {})
    assert rejects("The counters have ₹12,370 extra in total.", [variance], books) == ["12,370 (it is negative in the result: say short, down or minus)"]
    assert rejects("The counters are short by ₹12,370 in total.", [variance], books) == []
    assert rejects("Net difference: -₹12,370.", [variance], books) == []
    november = tools.call(books, "sales_summary", NOV)
    assert rejects("Koramangala is up 17.50% on October.", [november], books) == ["17.50 (it is negative in the result: say short, down or minus)"]
    assert rejects("Koramangala is down 17.50% on October.", [november], books) == []
    cash = tools.call(books, "cash_after_paying", {"pay": "overdue"})
    assert rejects("After salaries and rent the balance will be ₹1,32,19,196.24.", [cash], books) == ["1,32,19,196.24 (it is an estimate: say so)"]
    assert rejects("After salaries and rent the balance would be about ₹1,32,19,196.24.", [cash], books) == []


@pytest.mark.parametrize("reply", [
    "Zomato paid Rs.99,99,999 in October 2026.", "Zomato paid INR50000000.", "Zomato paid about 2 crs.", "Zomato ने लगभग 2 करोड़ दिए।",
    "Zomato paid twenty-three lakh.", "Zomato paid:\n45. something", "Zomato paid ₹23L.", "Zomato paid 23.00.066,65.",
])
def test_figures_written_in_ways_the_reader_understands_are_still_read(zomato, books, reply):
    assert rejects(reply, [zomato], books) != []


def test_a_key_figure_of_zero_must_be_said(books):
    """Asked what Zomato has paid for the latest order weeks, the answer is nothing yet. A reply quoting the expected amount is not it."""
    pending = tools.call(books, "aggregator_payouts", {"aggregator": "zomato", "start_date": "2026-11-23", "end_date": "2026-11-30", "basis": "order_weeks"})
    key = [f for f in pending.facts if f.key][0]
    assert key.value == 0
    assert guard.left_out("Zomato has paid ₹4,72,686.87 for these weeks.", [pending]) != []
    assert guard.left_out("Zomato has not paid anything for these weeks yet; ₹4,72,686.87 is expected.", [pending]) == []
    assert guard.left_out("Zomato has paid ₹0 so far against ₹4,72,686.87 expected.", [pending]) == []


LIVE_REPLIES = [   # replies the real model wrote for these results on 15 and 16 Dec 2026: the guard must not start rejecting good ones
    ([("aggregator_payouts", {**OCT, "by_outlet": True})],
     "Zomato ne October mein ₹23,00,066.65 diye, aur woh sales se poori tarah match nahi karte.\n\n"
     "• Zomato net sales for October 2026 the ₹28,83,611.\n• Payouts received hain orders from 21 Sep to 25 Oct 2026, jinke net sales ₹32,27,579 the.\n"
     "• Expected payout deductions ke baad ₹24,20,192.77 hona chahiye tha.\n• Is wajah se amount ₹1,20,126.12 short hai.\n"
     "• Whitefield mein sabse bada gap hai, jiska sales ₹3,78,344 aur payout ₹2,49,870.73 hai."),
    ([("sales_summary", {**NOV, "rank_by": "net"})],
     "पिछले महीने सबसे अच्छा आउटलेट Koramangala था।\n• नेट बिक्री: ₹24,01,319\n• कुल ऑर्डर्स: 4,998\n• नेट बिक्री में हिस्सेदारी: 16.46%\n"
     "• औसत ऑर्डर मूल्य: ₹480.46\n• Oct 2026 की तुलना में बदलाव: -17.50%"),
    ([("vendor_payables", {"status": "overdue"}), ("cash_after_paying", {"pay": "overdue"})],
     "Sabhi overdue vendor bills chukane ke baad bank mein ₹1,73,04,949.25 bachenge.\n• 31 vendors ke ₹18,60,082.70 overdue hain.\n"
     "• Isse bank balance ka 9.71% hissa use hoga.\n• Salary ke liye estimate ₹32,40,000 aur rent ke liye estimate ₹18,45,000 ka kharcha aana hai.\n"
     "• Swiggy aur Zomato se estimate ₹9,99,246.99 aane ki ummeed hai.\n• Inke baad estimated balance ₹1,32,19,196.24 ho jayega.\nPoori list PDF mein hai."),
    ([("aggregator_payouts", OCT)],
     "Zomato paid ₹23,00,066.65 into the bank in October 2026, and it does not match our sales one-to-one.\n• October 2026 sales were ₹28,83,611.\n"
     "• Payouts cover orders from 21 Sep to 25 Oct 2026, where net sales were ₹32,27,579.\n• After deductions, the expected payout is ₹24,20,192.77.\n"
     "• It is short by ₹1,20,126.12."),
    ([("sales_summary", {**NOV, "rank_by": "net"})],
     "The best performing outlet last month was Koramangala.\n• Net sales: ₹24,01,319\n• Orders: 4,998\n• Share of net sales: 16.46%\n• Change vs Oct 2026: -17.50%"),
]


@pytest.mark.parametrize("calls, reply", LIVE_REPLIES)
def test_replies_the_real_model_wrote_still_pass(books, calls, reply):
    results = [tools.call(books, name, args) for name, args in calls]
    assert rejects(reply, results, books) == []
    assert guard.left_out(reply, results) == []


def test_a_reply_with_nothing_computed_behind_it_may_not_talk_money():
    about = "1 Sep 2026 30 Nov 2026 8 outlets"
    assert guard.unbacked("The books cover 1 Sep 2026 to 30 Nov 2026 across 8 outlets, and they do not hold profit.", about) == []
    for said in ("Your profit in October was about ₹12 lakh.", "Roughly thirty lakh rupees.", "Yes, Zomato paid you Rs.99,99,999.", "About 15 of them."):
        assert guard.unbacked(said, about) != [], said


@pytest.mark.parametrize("reply", [
    "", "₹", "%", "₹₹₹ 1,,,2..3 % %", "9" * 400, "1e309 lakh crore", "Top 99 vendors: " + "₹1 " * 500, "0 0.0 -0 −5 ₹-0",
    "Zomato Swiggy Zomato " * 200, "1. 2. 3.\n10) x\n-5%", "२३ लाख ٢٣", "Rs. Rs INR ₹ 23,00,066.65.65", "\x00\n\t\r",
])
def test_the_guard_never_crashes_on_odd_text(zomato, books, reply):
    assert isinstance(rejects(reply, [zomato], books), list) and isinstance(guard.left_out(reply, [zomato]), list)
    assert isinstance(guard.unbacked(reply, "1 Sep 2026"), list)


def test_a_reply_the_guard_cannot_check_is_not_sent(books, monkeypatch):
    import datetime as dt
    from books.agent import Agent
    from books.llm import Choice, ScriptedLLM

    def broken(*args, **kwargs):
        raise RuntimeError("bug in the guard")
    monkeypatch.setattr(guard, "check", broken)
    agent = Agent(books, ScriptedLLM([Choice([("aggregator_payouts", OCT)])], ["Zomato paid ₹99.", "Zomato paid ₹99."]), today=dt.date(2026, 12, 15), worded=True)
    reply = agent.answer("c1", "How much did Zomato pay us in October?")
    assert "₹99." not in reply.text and reply.text.startswith("Zomato paid ₹23,00,066.65 into the bank in October 2026")
