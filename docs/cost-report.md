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
