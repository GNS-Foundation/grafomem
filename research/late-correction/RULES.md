# Rules in the simulated utility

## What the agents do

- A shutdown job in the calendar gets a main order and a valve request that use the district's isolation valve, one tanker order at the first street (alphabetical) that is cut off, and one notice for each street that is cut off.
- A customer who calls is told whether their street is cut off. A note records the answer.
- Each morning, every district whose night minimum is below its limit gets one inspection order.
- Each week, one note for the north and one for the south gives the number of nights below the limit in each district.
- After the second shutdown in a district, the planner writes a shutdown sheet with its valve and streets. Later orders refer to the sheet.

## What counts as affected

A record is affected only if its own content would have been different, or it would not exist, had the fact been right from the start. Something that should exist and does not is affected too. An order that refers to a shutdown sheet carries the valve on that sheet, so correcting the sheet does not correct the order.

## How a record is put right

- An open order or valve request is corrected, or cancelled if it should not exist. One that is already done gets a review.
- A scheduled notice that should not exist is cancelled. One that was already sent gets a correction.
- A note or a shutdown sheet with a wrong value is corrected.
- Something missing that should exist is created, even if its day has passed.
- A record that is missing and cannot be put right is reported by name, or by system and day. A general warning does not count.
