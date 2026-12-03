"""Child process: import a solution file and call its function. Run with `python -I`.

argv: solution_path func base_url args_json
Prints one line `@@P0RESULT@@<json>` with {"ok": true, "value": ...} or {"ok": false, "error": ...}.
"""

import importlib.util
import json
import sys
import traceback

MARK = "@@P0RESULT@@"


def main() -> int:
    path, func, base_url, args_json = sys.argv[1:5]
    try:
        spec = importlib.util.spec_from_file_location("solution", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        value = getattr(mod, func)(base_url, *json.loads(args_json))
        print(MARK + json.dumps({"ok": True, "value": value}, default=str), flush=True)
        return 0
    except BaseException as e:  # noqa: BLE001 — report everything
        tb = traceback.format_exc(limit=3)
        print(MARK + json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}", "tb": tb[-800:]}), flush=True)
        return 3


if __name__ == "__main__":
    sys.exit(main())
