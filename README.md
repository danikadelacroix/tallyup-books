# Books on Chat

Books on Chat is a Telegram assistant for Namma Oota Kitchens, a sample restaurant chain with eight Bengaluru outlets. Ask by text or voice about sales, Swiggy and Zomato payouts, vendor bills, catering receivables, or cash. The bot calculates each answer from the September–November 2026 workbook and cites the source tabs and filters.

## Try it

Open [the Telegram bot](https://t.me/tallyup_books_bot), press **Start**, and ask a question.

Watch [the demo video](https://drive.google.com/file/d/1ESGEbbgYKLeO7rRcOweNSD_u1j9kWM4f/view?usp=sharing) to see it answer seven questions, including a voice note.

- How much did Zomato pay us in October, and does it match our sales?
- Which vendors haven’t we paid, and how much do we owe them?
- Which outlet did best last month?
- Compare Zomato payouts with sales for each outlet in October. Which gap is biggest?
- Which vendors are overdue, and what happens to cash if we pay them all this week?
- Who owes us money that is late?

Try a follow-up like “And Swiggy?” after the Zomato question. Send `/help` for examples, `/pdf` for the last report, or `/reset` to clear the conversation. Long reports include a PDF. The default replies are in English, and the model can also interpret Hindi and Hinglish questions.

## How it works

1. Gemini selects a report and its arguments. The app checks explicit dates, entities, exclusions, and payment status before running the report.
2. Python calculates the result from cleaned workbook rows and formats the financial answer. Each report includes its interpretation, sources, and relevant data notes.
3. Telegram delivers the reply and any PDF. When a model call fails, basic mode handles common questions with the same reports. It asks for clarification when it cannot resolve a request.

**Money to Chase** combines missing or short aggregator settlements with overdue catering invoices and drafts one payment reminder per counterparty. The payout report also explains how deductions and the settlement calendar affect the difference between POS sales and bank receipts.

## How I verified the numbers

- The hosted app runs 15 workbook checks at startup. These compare computed totals with the Summary and Vendor payables tabs, match weekly aggregator sales against the POS, match received payouts by UTR, amount, and date, and validate the running bank balance.
- Golden tests compare sample and bonus answers against figures calculated separately from the raw workbook. Routing tests cover a week passed as a month, dropped filters, invalid dates, and overdue balances confused with outstanding totals.
- The workbook import reads mixed invoice dates day-first, joins vendors by vendor ID, and maps outlet aliases and merchant IDs to the outlet master. Invalid nonblank money values fail validation.
- October Zomato receipts reconcile to **₹23,00,066.65 across 38 bank credits**, against **₹24,20,192.77 expected**. The **₹1,20,126.12 shortfall** is calculated on those settlement statements. The calendar-month sales comparison is shown separately.

## Reporting assumptions

- The workbook closes on **30 November 2026**. Relative dates use the workbook cutoff. Vendor balances reflect that snapshot, and the reply labels it when a historical balance is requested.
- “Best outlet” means highest net sales, after discounts and before GST. “Paid in October” refers to bank receipt dates. Ask for “order weeks” to see the corresponding sales periods.
- Outstanding includes unpaid balances on part-paid bills. Bills due on the cutoff date become overdue after that date. A cash scenario starts from the closing bank balance and labels any projections as estimates.

## Run locally

Use Python 3.12. The committed sample workbook is included.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest
python -m books.ask --offline "Which outlet did best last month?"
```

For live routing and Telegram, copy `.env.example` to `.env` and set `GEMINI_API_KEY` and `TELEGRAM_BOT_TOKEN`. Run `python -m books.doctor` to check the setup. Use `python -m books.ask` for a terminal chat or `python -m books.telegram` for local polling. Polling uses the same bot token as its webhook, so use a separate token for local testing if the hosted bot is active.

The hosted app uses [the Render configuration](render.yaml). It exposes `/health` to report readiness. Optional WhatsApp settings are listed in `.env.example`.

## Limits

The dataset is a fixed workbook, and follow-up state resets when the app restarts. Basic mode covers a subset of questions. The SQL fallback is intended for simple reference lookups and counts. The tested report functions handle financial totals. `WORDED_REPLIES=1` enables optional model phrasing, which can still mislabel a valid figure, so the default uses code-generated financial replies.

## AI usage

I used **Claude Code** as a coding assistant while developing this project. I checked the financial results against the original workbook and used reconciliation and regression tests to verify the calculations and routing. In the running app, **Gemini** handles question interpretation and voice transcription. The report functions compute the figures from the workbook.
