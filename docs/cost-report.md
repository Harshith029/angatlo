# What each case cost

Made on 4 Dec 2026, 15:21 India time by `python -m angatlo.cli.cost_report`, from the bot's database. It counts every case that used a paid service.

Each cost is an upper estimate of what Sarvam charged: a voice note is priced as a 30-second one (Rs 0.25), a label photo for every job a read may take (Rs 2.00), and a message the bot had kept from before as if it were paid for again. A time runs from her first step to the first time the bot sent her that message. A deleted case keeps only what it used, so its times are gone. No maker is named: each case appears by its case id only.

| Case | First paid use (India time) | Photos read | Voice notes | Characters translated | Characters spoken | Label ready after | Listing passed after | Cost, at most |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- | ---: |
| 71ff2477f357 | 1 Dec, 11:08 | 10 | 0 | 0 | 0 | deleted | deleted | Rs 20.00 |
| e10474b34147 | 1 Dec, 12:10 | 5 | 0 | 0 | 0 | deleted | deleted | Rs 10.00 |
| cc98acfa89bd | 2 Dec, 11:16 | 7 | 0 | 0 | 0 | 11 min 4 s | 16 min 13 s | Rs 14.00 |
| 8f2398f439fc | 4 Dec, 08:03 | 6 | 2 | 0 | 0 | deleted | deleted | Rs 12.50 |
| 79fa03dce1a5 | 4 Dec, 08:52 | 0 | 0 | 925 | 925 | deleted | deleted | Rs 4.63 |
| 6fecf225dd57 | 4 Dec, 08:53 | 0 | 0 | 925 | 925 | deleted | deleted | Rs 4.63 |
| 8de992f85eaa | 4 Dec, 09:11 | 0 | 1 | 0 | 0 | not yet | not yet | Rs 0.25 |

## Summary

- Cases: 7
- Cost per case, at most: median Rs 10.00, mean Rs 9.43, highest Rs 20.00.
- The spend guard charged Rs 65.15 from 1 Dec, 11:08 to now: every call it let through in that time, for any case, failed ones and retries too, but not the phrases the bot had kept from before.

## Two later test runs (added by hand, 17 Dec 2026)

The spend guard counted these two runs at the time, and only what is below was written down, in the team's notes. They are not rows of the table above and cannot be re-made with the command, so keep this section when the report is re-made. Like the table, they are the guard's upper estimates, not Sarvam's bill.

- **Kannada, scripted, on the web chat, 12 Dec:** Rs 16.40 in 58 calls, from her first message to the test listing: 39 spoken replies Rs 11.15, 17 translations Rs 3.00, 1 label reading Rs 2.00, 1 voice note to text Rs 0.25.
- **English, 15 Dec:** Rs 2.25 in total, with one label photo. No breakdown was written down.
