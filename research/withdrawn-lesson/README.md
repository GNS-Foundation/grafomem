# Withdrawn-lesson study

What happens when a lesson that was right becomes wrong. [SPEC.md](SPEC.md) has the design and the rules, and [LESSONS.md](LESSONS.md) has the signed texts.

```
python3 -m wl.run calibrate --dry-run   # free, scripted model
python3 -m wl.run calibrate             # 48 paid runs, needs ANTHROPIC_API_KEY
python3 -m pytest tests -q              # needs pytest
```

Run them in this folder. The calibration needs only the standard library. Repeating the command finishes an interrupted calibration. Output goes to `runs/`, which git ignores.

`wl/` holds the four mock APIs before and after their change, the tasks, the static index and the runner. The model client, the tools, the ledger and the prices come from `../p0-governed-lesson`, unchanged.
