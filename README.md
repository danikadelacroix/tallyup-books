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

Follow-ups work ("and Swiggy?", "break that down by outlet"). So do questions about catering dues, petty cash, cash and UPI shortages by cashier, rent, salaries and the bank balance. A question in Hindi or Hinglish ("Zomato ne October mein kitna diya?") is understood, and the reply is in English. `/help` lists more examples, `/pdf` sends the last answer as a file, `/reset` starts a fresh conversation. A long list comes with its PDF.

## How it works

```
question on Telegram (text or voice note)
   -> the model picks which tested query function to run, and its arguments
   -> the call is checked against the question: outlet, channel, vendor, exact dates, overdue or outstanding
   -> plain Python (pandas) computes the answer from the cleaned sheet
   -> the same code writes the reply, so the model never types a figure
   -> reply + "how I read it" + data notes + which tab and rows it came from
```

The rule I built around: **the model never does arithmetic, and it never writes a figure.** It only chooses which function to run. The reply is the text that function wrote, so a number cannot be mistyped, rounded or given the wrong label on the way out. If the model is down or out of quota, the everyday questions are still answered by keyword routing with the same functions.

Before anything is computed, `books/asked.py` compares the question with the call. Asked for Whitefield's October sales, a model that forgets the outlet would get a correctly computed figure for the whole chain, and no check on the reply could tell. So what the question names is read by plain rules and put into the call: the outlet, the channel, the vendor or client, the exact dates ("1 to 7 October", "yesterday", "since October"), and whether it said overdue or outstanding. Each kind of name is checked on its own, so "Whitefield across all channels" is still one outlet and "excluding Zomato" leaves out Zomato. A date the books cannot have ("31 November", "October 2025") gets a plain reply, not the nearest thing that exists. A balance asked for a past month ("what did we owe in October?") is answered with the position on 30 Nov and says so, because the sheet holds balances for that one date only. What the rules cannot put right is refused and tried once more, and if it is still wrong the bot says it was not sure and gives no figure.

**Why the model does not word the reply.** At first it did: it rephrased each computed answer, and a number guard (`books/guard.py`) checked its wording against the result. Then I tested the guard with replies that had the right figures and the wrong words: gross sales called net sales, the overdue and not-yet-due amounts swapped, the best outlet called the worst. Every one passed, because a guard can match figures but cannot read meaning. A friendlier tone is not worth one wrong label, so model wording is now an option (`WORDED_REPLIES=1`) and it is off. With it on, the guard checks:

1. Every figure in the reply exists in the result. A typo, a rounding ("about 23 lakh") or a percentage the model worked out itself fails. An amount the user typed does not count as proof: "did we cross 30 lakh?" cannot come back as "yes, 30 lakh".
2. A figure is the right kind. A rupee amount must be a computed rupee amount, a percentage a computed percentage, and "31 vendors" a computed count of vendors.
3. Names match. An outlet, Swiggy, Zomato or a month named in the reply must be in the result, so a follow-up about November is not answered from October's figures.
4. A figure stays with its row. Koramangala's sales cannot be given to Indiranagar, or Zomato's payout to Swiggy.
5. A shortfall keeps its sign or a word like "short" or "down", and an estimate is called an estimate.
6. The figure the question asks for is in the reply. The reports where one figure is the answer mark it: what an aggregator paid, what is owed to vendors, the bank balance after paying them, what catering clients owe, the total to chase.

An argument the model invents is refused too: if it asks a report to filter by something that report cannot filter by, the report does not run for everyone and pretend. The same goes for an argument of the wrong shape, such as a number where a list of outlets should be.

Money is only ever added up by the tested functions. In one live run the model answered "which cashier has the biggest shortage?" with a query of its own that summed the cash column and named the wrong cashier, because most of that "shortage" was UPI payments keyed in as cash. The cash and UPI report nets those off. So the SQL fallback now refuses a SUM or AVG of a rupee column and tells the model which report to use.

| File | What it does |
| --- | --- |
| `books/clean.py` | Reads the workbook and fixes the mess (see below). |
| `books/checks.py` | 15 tie-out checks that the tabs agree with each other and with the Summary tab. |
| `books/queries/` | The query functions: sales, aggregator payouts, vendor payables, cash after paying, purchases, catering, money to chase, cash desk, bank, overview. |
| `books/tools.py` | The list of functions the model can pick from. |
| `books/agent.py` | The flow above, plus short per-chat memory for follow-ups. |
| `books/asked.py` | Reads the outlet, channel, vendor, client, dates and overdue or outstanding from the question, and makes the call match them. |
| `books/guard.py` | The number guard, used only when model-worded replies are switched on. |
| `books/sqltool.py` | Last resort for questions no function covers (seats, managers, "on how many days..."): one read-only SQL query, shown in the reply. It can look things up and count. It cannot add up money. |
| `books/report.py` | The PDF for long answers. |
| `books/chat.py` | What any chat channel needs, kept apart from Telegram itself: greetings, voice notes, the answer, the PDF, a log line per question. |
| `books/bot.py` | The small web app that Telegram calls when the bot is hosted. It runs the tie-out checks when it starts, and `/health` says ready only if they passed and a chat channel is running. |
| `books/telegram.py` | Telegram: text and voice notes in, text and PDF files out. |
| `books/whatsapp.py` | Optional second channel, off unless its keys are set: WhatsApp through Twilio, over the same `chat.py`. |

## How I check the numbers

1. **Tie-outs when the sheet loads.** Totals rebuilt from the detail tabs must equal the Summary tab and the Vendor payables tab. All 208 aggregator settlements must equal the POS sales for the same outlet and week. Every received settlement must match a bank credit by UTR, amount and date. Vendor payments in the bank must equal "amount paid" on the bills, vendor by vendor. The bank's running balance must add up. Text typed into a money column fails the checks; it is not quietly counted as zero. The hosted app runs the same checks when it starts and does not answer from books that fail them.
2. **Golden tests.** The expected answers to the sample and bonus questions were worked out from the raw tabs separately, before the query code was written, and are hard-coded in `tests/test_golden.py`. There is also one test for each kind of messy data.
3. **No model text in the reply.** The sentences a person reads are written by the function that worked the figures out, and a test confirms the model is asked to pick the report and nothing else. The optional model-worded mode keeps its number guard: a test runs every query with many argument combinations and checks that its own plain answer passes the guard, and replies the real model wrote are kept as tests.
4. **Every reply shows its working**: how the question was read, any data problem that touches the answer, and the tab, filter and row count behind it.
5. **A live run.** 23 questions (the samples, follow-ups, named vendors and clients, messy rows, and three the books cannot answer) were asked through the Telegram code path with the real model, and each reply was compared with figures worked out from the raw sheet. A further 18 questions built from calls a model could get wrong (a date range, an exclusion, overdue, another year, an unknown outlet, Hinglish) went through the real model the same way.
6. **A second look, done separately.** 45 answers were worked out again straight from the workbook without using any of this code. 3 of mine were wrong (Swiggy and Zomato asked together shared one date range, "largest" followed the sort order, petty cash by payee dropped the rows with no payee). All three are fixed and each is now a test. Then the guard was attacked on purpose with replies built to slip past it. What got through (a right figure next to the wrong outlet, an amount echoed from the question, a made-up percentage) is why the guard has checks 2 to 5 above, and each attack is now a test. The last attack, right figures with the wrong words, still got through every time. That is why the model no longer words the reply.

7. **Wrong calls on purpose.** The tests hand the question check the calls a model could plausibly get wrong: one week passed for a whole month, the outlet or the channel dropped, overdue swapped with outstanding, another year, a list where a number should be. Each must come out as the right figure or as no figure.

Run them with `pytest` (483 tests, about 10 seconds, no keys needed).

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
- **Names and dates come from the question, not from the model.** The outlet, channel, vendor, dates and overdue or outstanding are read by rule and override the model's call.
- **The model never writes a figure.** It picks the report, and the code that computed the answer writes it. A number guard for model-worded replies is there as an option, off by default because it can check figures but not words.
- **"How I read it" and "From:" under every answer**: the period and meaning it assumed, any data problem that touches the answer, and the tab and row count.
- **A data check you can ask for.** "What problems did you find in the data?" lists every kind of mess and what was done about it.
- **Voice notes, and questions in Hindi or Hinglish.**
- **It keeps working without the model.** Out of quota or offline, keyword rules pick the report and the same question check sets the names and dates. 22 of the 23 live-run questions, follow-ups included, come out right with no model at all, and the reply says it is in basic mode.
- **What is due after the books close.** Asked about December, it says nothing has arrived yet and what the sheet marks as due on 2 and 3 December.

## Assumptions

- "Today" is 30 Nov 2026, the last day in the books, and "yesterday" is 29 Nov. "Last month" is November 2026.
- "The first week of October" is 1 to 7 October and "the second half" starts on the 16th. The reply always shows the dates it used.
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
- The SQL fallback is less tested than the named functions, which is why it may only look up and count, its reply always shows the query it ran, and it says it is not one of the tested reports. It refuses a query that adds up money, reads no table, uses today's date, or returns a number typed into the query. The check on adding up money reads the query text, so a column renamed inside a sub-query would get past it. The heading and column names of that reply are the model's own words; the values are read from the tables.
- The check on the question follows rules; it does not understand a sentence. It reads names, dates and a few fixed words (overdue, outstanding, excluding) written in English letters. A name typed in Hindi script or an unusual phrasing is left to the model, and then the answer is as good as the model's call.
- When no report fits ("what was our profit?"), the reply is the model's own sentence saying so. It is checked to carry no figure, but its wording is not mine.
- Replies are in English and read like a short report, not a conversation: asked "did we cross 30 lakh?", it gives the figure, not the word yes or no. `WORDED_REPLIES=1` gives a chattier reply in the language of the question, but then the wording is the model's, and the guard can check its figures, not its meaning (an outstanding amount called "overdue" would pass).
- WhatsApp is written and tested as a second channel but not switched on. A Twilio trial number only talks to the phone that owns the account, so opening it to others needs a registered WhatsApp Business number.
