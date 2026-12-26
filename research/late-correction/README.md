# Late correction lab

When a wrong fact in the agents' memory is corrected weeks later, are recorded links from memory to action needed to find what it caused? **Finished: [RESULTS.md](RESULTS.md).** The rules of the simulated utility are in [RULES.md](RULES.md). All data is invented.

```
python3 -m lc               # checks the lab and prints the numbers in RESULTS.md
python3 -m pytest tests -q  # needs pytest
```

Run them in this folder. They are free and use no network. In `lc/`, `history.py` generates the 12 histories and the answer key, `office.py` holds the records and the repair tools, `reconcile.py` is the script that was tested, and `score.py` does the scoring. `histories.sha256` fixes the content of every history.
