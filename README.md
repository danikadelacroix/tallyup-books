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

Follow-ups work ("and Swiggy?", "break that down by outlet"). So do questions about catering dues, petty cash, cash and UPI shortages by cashier, rent, salaries and the bank balance. A question in Hindi or Hinglish ("Zomato ne October mein kitna diya?") is answered in the same language. `/help` lists more examples, `/pdf` sends the last answer as a file, `/reset` starts a fresh conversation. A long list comes with its PDF.

## How it works

```
question on Telegram (text or voice note)
   -> the model picks which tested query function to run, and its arguments
   -> the call is checked against the question: same outlet, vendor, month
   -> plain Python (pandas) computes the answer from the cleaned sheet
   -> the model words the reply from that result only
   -> a number guard checks the reply against the result
   -> reply + "how I read it" + data notes + which tab and rows it came from
```

The rule I built around: **the model never does arithmetic.** It only chooses which function to run and phrases the result. Its wording is then checked against what the function produced, and a reply that fails is written once more, or thrown away and replaced by the plain computed answer. If the model is down or out of quota, the everyday questions are still answered by keyword routing with the same functions.

Before anything is computed, `books/asked.py` compares the question with the call. Asked for Whitefield's October sales, a model that forgets the outlet would get a correctly computed figure for the whole chain, and no check on the reply could tell. So a dropped filter is filled in from the question, a call for a different outlet, vendor or month is refused and tried again, and if it is still wrong the bot says it was not sure instead of giving a figure.

What the guard then checks in the reply, in `books/guard.py`:

1. Every figure in the reply exists in the result. A typo, a rounding ("about 23 lakh") or a percentage the model worked out itself fails. An amount the user typed does not count as proof: "did we cross 30 lakh?" cannot come back as "yes, 30 lakh".
2. A figure is the right kind. A rupee amount must be a computed rupee amount, a percentage a computed percentage, and "31 vendors" a computed count of vendors.
3. Names match. An outlet, Swiggy, Zomato or a month named in the reply must be in the result, so a follow-up about November is not answered from October's figures.
4. A figure stays with its row. Koramangala's sales cannot be given to Indiranagar, or Zomato's payout to Swiggy.
5. A shortfall keeps its sign or a word like "short" or "down", and an estimate is called an estimate.
6. The figure the question asks for is in the reply. The reports where one figure is the answer mark it: what an aggregator paid, what is owed to vendors, the bank balance after paying them, what catering clients owe, the total to chase.

An argument the model invents is refused too: if it asks a report to filter by something that report cannot filter by, the report does not run for everyone and pretend.

Money is only ever added up by the tested functions. In one live run the model answered "which cashier has the biggest shortage?" with a query of its own that summed the cash column and named the wrong cashier, because most of that "shortage" was UPI payments keyed in as cash. The cash and UPI report nets those off. So the SQL fallback now refuses a SUM or AVG of a rupee column and tells the model which report to use.

| File | What it does |
| --- | --- |
| `books/clean.py` | Reads the workbook and fixes the mess (see below). |
| `books/checks.py` | 14 tie-out checks that the tabs agree with each other and with the Summary tab. |
| `books/queries/` | The query functions: sales, aggregator payouts, vendor payables, cash after paying, purchases, catering, money to chase, cash desk, bank, overview. |
| `books/tools.py` | The list of functions the model can pick from. |
| `books/agent.py` | The flow above, plus short per-chat memory for follow-ups. |
| `books/asked.py` | Checks that the call uses the outlet, vendor, client and period the question names. |
| `books/guard.py` | The number guard. |
| `books/sqltool.py` | Last resort for questions no function covers (seats, managers, "on how many days..."): one read-only SQL query, shown in the reply. It can look things up and count. It cannot add up money. |
| `books/report.py` | The PDF for long answers. |
| `books/chat.py` | What any chat channel needs, kept apart from Telegram itself: greetings, voice notes, the checked answer, the PDF, a log line per question. |
| `books/bot.py` | The small web app that Telegram calls when the bot is hosted. |
| `books/telegram.py` | Telegram: text and voice notes in, text and PDF files out. |
| `books/whatsapp.py` | Optional second channel, off unless its keys are set: WhatsApp through Twilio, over the same `chat.py`. |

## How I check the numbers

1. **Tie-outs when the sheet loads.** Totals rebuilt from the detail tabs must equal the Summary tab and the Vendor payables tab. All 208 aggregator settlements must equal the POS sales for the same outlet and week. Every received settlement must match a bank credit by UTR, amount and date. Vendor payments in the bank must equal "amount paid" on the bills, vendor by vendor. The bank's running balance must add up.
2. **Golden tests.** The expected answers to the sample and bonus questions were worked out from the raw tabs separately, before the query code was written, and are hard-coded in `tests/test_golden.py`. There is also one test for each kind of messy data.
3. **The number guard** on every reply, described above. A test runs every query with many argument combinations and checks that its own plain answer passes the guard, and replies the real model wrote are kept as tests so a stricter guard does not start rejecting good ones.
4. **Every reply shows its working**: how the question was read, any data problem that touches the answer, and the tab, filter and row count behind it.
5. **A live run.** 23 questions (the samples, follow-ups, named vendors and clients, messy rows, and three the books cannot answer) were asked through the Telegram code path with the real model, and each reply was compared with figures worked out from the raw sheet.
6. **A second look, done separately.** 45 answers were worked out again straight from the workbook without using any of this code. 3 of mine were wrong (Swiggy and Zomato asked together shared one date range, "largest" followed the sort order, petty cash by payee dropped the rows with no payee). All three are fixed and each is now a test. Then the guard was attacked on purpose with replies built to slip past it. What got through (a right figure next to the wrong outlet, an amount echoed from the question, a made-up percentage) is why the guard has checks 2 to 5 above, and each attack is now a test.

Run them with `pytest` (354 tests, about 5 seconds, no keys needed).

## Messy data I found, and what I do about it

- 40 of 150 invoice dates are typed as text in three different formats. Read as day-first; confirmed because invoice date + credit days equals the due date on every bill.
- The vendor name on 49 bills is spelt differently from the vendor master, and "Green Valley" is five different vendors. Matched on Vendor ID, never on name.
- Outlets appear as names, codes (BLR01), misspellings (Kormangala), Swiggy and Zomato restaurant IDs, card and UPI merchant IDs, and cashier names on cash deposits. All mapped through the Outlets tab.
- Vendor names in bank narrations are cut at 22 characters and 10 paid bills carry no payment reference. Every vendor payment is still traced to its bills.
- Weekly aggregator settlements cross month ends and arrive 3 to 4 days later, so "paid in October" and "October sales" are different sets of orders. The answer shows both and the bridge between them.
- Three catering invoices are marked "Part paid" but are past their due date. They are counted as overdue, and the reply says so.
- One catering invoice is dated 1 Dec 2026, the day after the books close. The Summary tab counts it, so I do too, and the reply points it out.
- 11 petty cash entries have nothing under "Paid to". They are kept in the totals and shown as their own line.

Ask the bot "what problems did you find in the data?" for the full list.

## What I added on my own

- **Money to chase.** One list of late aggregator payouts and late catering invoices, with a follow-up message drafted for each.
- **The bridge between payouts and sales.** A month's payout never equals the month's sales, so the answer shows the order days each payout covers, the charges taken, and how the two figures reconcile.
- **The number guard**, so a wrong figure is stopped before it is sent, not found afterwards.
- **"How I read it" and "From:" under every answer**: the period and meaning it assumed, any data problem that touches the answer, and the tab and row count.
- **A data check you can ask for.** "What problems did you find in the data?" lists every kind of mess and what was done about it.
- **Voice notes, Hindi and Hinglish.**
- **It keeps working without the model.** Out of quota or offline, the everyday questions are still answered, and the reply says it is in basic mode.
- **What is due after the books close.** Asked about December, it says nothing has arrived yet and what the sheet marks as due on 2 and 3 December.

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
- The SQL fallback is less tested than the named functions, which is why it may only look up and count, its reply always shows the query it ran, and it says it is not one of the tested reports. It refuses a query that adds up money, reads no table, uses today's date, or returns a number typed into the query. The check on adding up money reads the query text, so a column renamed inside a sub-query would get past it.
- The check on the question reads names and months written in English letters, so a name typed in Hindi script is left to the model. It also does not judge words like "overdue".
- The guard checks figures, their kind and the names next to them. It does not understand meaning: a right figure described with the wrong word (an outstanding amount called "overdue") would still pass. The "how I read it" line under each answer is there for that.
- WhatsApp is written and tested as a second channel but not switched on. A Twilio trial number only talks to the phone that owns the account, so opening it to others needs a registered WhatsApp Business number.
