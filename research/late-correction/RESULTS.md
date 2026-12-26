# Late correction lab: result

26 December 2026

When a wrong fact in the memory of AI agents is corrected weeks later, do you need recorded links from memory to action to find what it caused? In our simulated water utility, no. A plain script found every affected action from ordinary records, so we stopped and built no product.

## What we tested

All data is invented. In each of 12 histories, scripted agents work for four weeks with one wrong fact: which valve isolates a district, which streets a shutdown cuts off, or when low night pressure needs an inspection. They create about 146 work orders, valve requests, customer notices and notes. Then the fact is corrected.

We generated each history twice, with the wrong fact and with the right one. The differences are the affected actions, including those that should have happened and did not. This gives an exact answer key.

The script reads the company’s tables, the agents’ logs, the corrected fact and the written rules the agents follow. It works out what should exist, compares it with what does, and repairs the difference. It uses no AI model, no answer key and no recorded links from memory to action.

## What we found

| Records | Affected actions | Put right | Named as missing | Not noticed | Other actions wrongly changed |
| --- | --- | --- | --- | --- | --- |
| Complete | 130 | 130 | 0 | 0 | 0 of 1,659 |
| 15% of log entries and 10% of company records deleted | 127 | 121 | 6 | 0 | 0 of 1,659 |

Three more affected actions were deleted from both the logs and the company’s tables. We count them apart.

Recorded links cannot find more than everything, so in this setting they could only save work. With complete logs, an ordinary log already shows which memory each affected action used.

## What this does not show

- **Agents that use judgment.** Our agents follow fixed rules, and everything that triggers them is recorded. The script depends on both.
- **Unknown errors.** We wrote the script knowing the three kinds of wrong fact in advance.
- **AI models.** We had planned to test a strong model on the same records, at a cost. We stopped before that, because the free check had already answered whether the links were needed. No model was run, so we make no claim about one.
- **Real companies.** The records are clean and share common job numbers. Real ones often do not.

## What we take from it

Before adding special memory technology for this problem, keep three ordinary things: full logs of what the agents read and did, written rules for what they should do, and a regular comparison between the two and the company’s systems.

## Check it yourself

The generator, the answer key, the script and the tests are published with this page. They need only Python 3.11 or later, cost nothing to run, and give the same histories every time.
