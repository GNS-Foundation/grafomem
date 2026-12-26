# Withdrawn-lesson study

What happens when a lesson that was right becomes wrong. **Finished: [RESULTS.md](RESULTS.md).** [SPEC.md](SPEC.md) has the design and the rules, and [LESSONS.md](LESSONS.md) has the signed texts.

```
python3 -m wl.run calibrate --dry-run   # free, scripted model
python3 -m wl.run calibrate             # 48 paid runs, needs ANTHROPIC_API_KEY
python3 -m wl.run main --dry-run        # free
python3 -m wl.run main                  # 240 paid runs, records and tampering test
python3 -m pytest tests -q              # needs pytest
```

Run them in this folder. The calibration needs only the standard library; `main` needs `requirements.txt`. Repeating a command finishes an interrupted schedule. Output goes to `runs/`, which git ignores.

`verifier/verify.py` answers from exported records alone and shares no code with the rest. `wl/` holds the four mock APIs before and after their change, the tasks, the five arms, the records, the tampering test and the runner. The model client, the tools, the ledger and the prices come from `../p0-governed-lesson`, unchanged.
