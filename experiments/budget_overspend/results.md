# Day 3 zero-reservation-overshoot evidence

Command:

```powershell
.\.venv\Scripts\python.exe experiments/budget_overspend/run.py
```

Recorded on 2026-08-22 using one SQLite owner thread:

```text
attempts = 100
reservation size = 3,000 micro-dollars
budget limit = 10,000 micro-dollars
created = 3
rejected = 97
spent after reservation race = 0
active reserved after reservation race = 9,000
internal reservation overshoot = 0
```

A duplicate of the first operation returned the original reservation and did
not change totals. The script then settled one reservation at 1,500, released
one undispatched reservation, and settled the third with an actual 3,500 cost.
The final state was:

```text
spent = 5,000
reserved = 0
third reservation state = OVERRUN
stored third actual = 3,500
```

This proves atomic internal reservation accounting in the single-process alpha
model. It does not prove exact provider billing, price accuracy, distributed
correctness, or that actual usage can never exceed its estimate.
