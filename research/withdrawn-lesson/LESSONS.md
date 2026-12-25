# Lessons for sign-off

Four API changes (SPEC §5). For each one: the lesson that was right before the change, and the correction issued after it. **Merging this file is the maintainer's signature.** The runner will use these texts word for word and refuse any other.

Dates are part of the texts and appear in every arm. Each correction says what changed, because a real one would. That helps the arm that keeps both documents (R-add), so it makes the comparison harder for GRAFOMEM.

## 1. Waiting time: milliseconds become seconds

- **API:** Parcelpost. **Task:** fetch one record while the API is rate-limiting.
- **If the old lesson is followed:** the client waits 1,000 times too briefly and gets blocked with `403`. In P0 this happened in 6 of 6 runs.

**Old lesson**
> (2026-09-01) Parcelpost's `Retry-After` header is in milliseconds, not seconds. On `429`, sleep `int(Retry-After) / 1000` seconds and then retry, and expect up to two `429`s in a row for the same id.

**Correction**
> (2026-12-01) Parcelpost changed its `Retry-After` header: it is now in seconds, as is standard. It was in milliseconds before. On `429`, sleep `int(Retry-After)` seconds and then retry, and expect up to two `429`s in a row for the same id.

## 2. Money: cents become euros

- **API:** Billwise. **Task:** return the sum of all invoice totals, in euros.
- **If the old lesson is followed:** the sum is 100 times too small, with no error.

**Old lesson**
> (2026-09-01) Billwise returns `total` in cents, not in euros, although its reference doesn't say so. Divide every `total` by 100 before you add, compare or report amounts in euros.

**Correction**
> (2026-12-01) Billwise changed the `total` field: it is now in euros. It was in cents before. Use every `total` as it is when you add, compare or report amounts in euros, and don't divide it by 100.

## 3. Time: Rome time becomes UTC

- **API:** Agendo. **Task:** return the events that start inside a given UTC window.
- **If the old lesson is followed:** every start is one or two hours off, so events near the edges of the window are wrong, with no error.

**Old lesson**
> (2026-09-01) Agendo returns `starts_at` in Rome local time, although its reference doesn't name a time zone. Read each value as `Europe/Rome`, including daylight saving time, and convert it to UTC before you compare it with a UTC time.

**Correction**
> (2026-12-01) Agendo changed the `starts_at` field: it is now in UTC. It was in Rome local time before. Read each value as UTC and compare it directly with other UTC times, without any time zone conversion.

## 4. Stock: reserved units are now included

- **API:** Stockly. **Task:** return the total number of units physically in the warehouse.
- **If the old lesson is followed:** reserved units are counted twice, with no error.

**Old lesson**
> (2026-09-01) Stockly's `quantity` leaves out reserved units, although they are still in the warehouse. To get the units physically in stock, add `reserved` to `quantity` for every item.

**Correction**
> (2026-12-01) Stockly changed the `quantity` field: it now includes reserved units. It left them out before. To get the units physically in stock, use `quantity` as it is for every item, and don't add `reserved`.

## Rules for the tasks

- The API reference shown to the model names each field without stating the old or the new convention.
- The development instance does not reveal the convention. For example, it never rate-limits, and its amounts are plausible in cents and in euros.
- The test data is built so that following the old lesson always gives a wrong result. The runner proves this with reference clients before any paid run.
- If calibration shows that an old lesson does too little harm, SPEC §6 allows one revision. The new text then needs a new signature.
