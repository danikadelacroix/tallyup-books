"""The number guard: a reply may only carry figures the query produced."""
import pytest

from books import guard, tools
from books.agent import BASIC_NOTE, Reply, _join, chat_footer

OCT = {"aggregator": "zomato", "start_date": "2026-10-01", "end_date": "2026-10-31"}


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


def test_figures_the_user_typed_are_allowed(zomato):
    assert guard.check("You asked about a target of ₹25,00,000; Zomato paid ₹23,00,066.65.", [zomato], "did we cross 25,00,000?") == []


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
    assert guard.check(result.as_text() + "\n" + result.footer(), [result]) == []


@pytest.mark.parametrize("name, args", ANSWERS)
def test_trimming_a_reply_to_fit_a_message_never_changes_or_splits_a_figure(books, name, args):
    """WhatsApp takes 1,600 characters. A longer reply loses notes first, then the tail of the answer, at a word break."""
    result = tools.call(books, name, args)
    body = result.as_text()
    reply = Reply(text=_join(body, chat_footer([result], False), BASIC_NOTE), body=body, results=[result], note=BASIC_NOTE)
    for limit in (1500, 900, 450):
        fitted = reply.fitted(limit)
        assert len(fitted) <= limit
        assert guard.check(fitted, [result]) == []
        assert set(guard.numbers_in(fitted)) <= set(guard.numbers_in(reply.text))
        if not fitted.startswith(body):                                  # the answer itself was shortened
            kept = fitted[:fitted.index("…\n\nReply PDF for the full answer.")]
            assert body.startswith(kept) and body[len(kept)] in " ,;:\n"
