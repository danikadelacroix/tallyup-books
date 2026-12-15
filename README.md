# Books on chat

An accounts assistant for a restaurant chain that lives in Telegram. The owner or the finance head asks a question in plain words, by typing or with a voice note, and gets the answer back in the chat, with a PDF when the list is long. Every answer is worked out from the books at the moment it is asked, and says where each number came from.

It runs on the sample books of Namma Oota Kitchens (8 outlets in Bengaluru, September to November 2026).

## Try it

Open **https://t.me/tallyup_books_bot** in Telegram and press Start. Ask by typing or with a voice note.

## What you can ask

- How much did Zomato pay us in October, and does it match our sales?
- Which vendors haven't we paid, and how much do we owe them?
- Which outlet did best last month?
- Compare Zomato payouts to sales for each outlet in October. Which gap is biggest?
- Which vendors are overdue, and what happens to cash if we pay them all this week?
- Who owes us money that is late? (my own addition: one list of late aggregator payouts and catering invoices, with a follow-up message drafted for each)

Follow-ups work ("and Swiggy?", "break that down by outlet"). So do questions about catering dues, petty cash, cash and UPI shortages by cashier, rent, salaries and the bank balance. `/help` lists more examples, `/pdf` sends the last answer as a file, `/reset` starts a fresh conversation. A long list comes with its PDF.

## How it works

```
question on Telegram (text or voice note)
   -> the model picks ONE tested query function and its arguments
   -> plain Python (pandas) computes the answer from the cleaned sheet
   -> the model words the reply from that result only
   -> a number guard checks every figure in the reply against the result
   -> reply + "how I read it" + data notes + which tab and rows it came from
```

The rule I built around: **the model never does arithmetic.** It only chooses which function to run and phrases the result. If its wording contains a figure the function did not produce (a typo, a rounding, a percentage it worked out itself), the reply is thrown away and the plain computed answer is sent instead. If the model is down or out of quota, the everyday questions are still answered by keyword routing with the same functions.

| File | What it does |
| --- | --- |
| `books/clean.py` | Reads the workbook and fixes the mess (see below). |
| `books/checks.py` | 14 tie-out checks that the tabs agree with each other and with the Summary tab. |
| `books/queries/` | The query functions: sales, aggregator payouts, vendor payables, cash after paying, purchases, catering, money to chase, cash desk, bank, overview. |
| `books/tools.py` | The list of functions the model can pick from. |
| `books/agent.py` | The flow above, plus short per-chat memory for follow-ups. |
| `books/guard.py` | The number guard. |
| `books/sqltool.py` | Last resort for questions no function covers: one read-only SQL query, shown in the reply. |
| `books/report.py` | The PDF for long answers. |
| `books/chat.py` | What any chat channel needs, kept apart from Telegram itself: greetings, voice notes, the checked answer, the PDF, a log line per question. |
| `books/bot.py` | The small web app that Telegram calls when the bot is hosted. |
| `books/telegram.py` | Telegram: text and voice notes in, text and PDF files out. |
| `books/whatsapp.py` | Optional second channel, off unless its keys are set: WhatsApp through Twilio, over the same `chat.py`. |

## How I check the numbers

1. **Tie-outs when the sheet loads.** Totals rebuilt from the detail tabs must equal the Summary tab and the Vendor payables tab. All 208 aggregator settlements must equal the POS sales for the same outlet and week. Every received settlement must match a bank credit by UTR, amount and date. Vendor payments in the bank must equal "amount paid" on the bills, vendor by vendor. The bank's running balance must add up.
2. **Golden tests.** The expected answers to the sample and bonus questions were worked out from the raw tabs separately, before the query code was written, and are hard-coded in `tests/test_golden.py`. There is also one test for each kind of messy data.
3. **The number guard** on every reply, described above. It also works the other way: each query marks the figure the question is really asking for, and a reply that leaves it out is written again or replaced by the plain computed answer. A test runs every query with many argument combinations and checks that its own plain answer passes the guard.
4. **Every reply shows its working**: how the question was read, any data problem that touches the answer, and the tab, filter and row count behind it.
5. **A live run.** 23 questions (the samples, follow-ups, named vendors and clients, messy rows, and three the books cannot answer) were asked through the Telegram code path with the real model, and each reply was compared with figures worked out from the raw sheet.

Run them with `pytest` (219 tests, about 4 seconds, no keys needed).

## Messy data I found, and what I do about it

- 40 of 150 invoice dates are typed as text in three different formats. Read as day-first; confirmed because invoice date + credit days equals the due date on every bill.
- The vendor name on 49 bills is spelt differently from the vendor master, and "Green Valley" is five different vendors. Matched on Vendor ID, never on name.
- Outlets appear as names, codes (BLR01), misspellings (Kormangala), Swiggy and Zomato restaurant IDs, card and UPI merchant IDs, and cashier names on cash deposits. All mapped through the Outlets tab.
- Vendor names in bank narrations are cut at 22 characters and 10 paid bills carry no payment reference. Every vendor payment is still traced to its bills.
- Weekly aggregator settlements cross month ends and arrive 3 to 4 days later, so "paid in October" and "October sales" are different sets of orders. The answer shows both and the bridge between them.
- Three catering invoices are marked "Part paid" but are past their due date. They are counted as overdue, and the reply says so.

Ask the bot "what problems did you find in the data?" for the full list.

## Assumptions

- "Today" is 30 Nov 2026, the last day in the books. "Last month" is November 2026.
- "Paid us in October" means money that reached the bank in October. Ask for "order weeks" to see it by when the orders were placed. For the per-outlet gap the two readings give different outlets (Whitefield by bank credits, Malleshwaram by order weeks), so the reply reports both.
- "Haven't paid" includes part-paid bills; only the balance is counted.
- Overdue means the due date is before 30 Nov. A bill due on 30 Nov is not overdue, which is how the sheet's own Vendor payables tab counts it.
- "Best" outlet means highest net sales (after discounts, before GST).
- "Pay them all this week" means paying now out of the 30 Nov bank balance. The salary, rent and incoming payout figures shown next to it are labelled as estimates.

## Run it yourself

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                                   # no keys needed
python -m books.ask --offline "Which outlet did best last month?"
```

For the full assistant, copy `.env.example` to `.env` and fill two lines: a Gemini API key (Google AI Studio, free tier) and a Telegram bot token from @BotFather. Then:

```bash
python -m books.doctor                   # checks the sheet, the model and the bot
python -m books.ask                      # chat in the terminal, no chat app needed
python -m books.telegram                 # run the bot from your laptop
```

Hosted, it is one small web app (`python -m books.bot`; `render.yaml` has the settings for Render). It gives Telegram its own address when it starts, so there is nothing else to set up.

## Limits

- The books are a file in the repo, not a live connection to Tally or a POS.
- Chat memory is kept in the process: a restart forgets the conversation.
- It runs on Gemini's free tier, which has a daily request limit per model. The two small, fast models come first in the list and the larger ones are fallbacks. If a model is busy or out of quota the next one is tried, and if none answers the bot drops to keyword mode and says so. Keyword mode covers the everyday questions only.
- The SQL fallback is less tested than the named functions, which is why its reply always shows the query it ran.
- WhatsApp is written and tested as a second channel but not switched on. A Twilio trial number only talks to the phone that owns the account, so opening it to others needs a registered WhatsApp Business number.
