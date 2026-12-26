"""GRAFOMEM's ledger signer as its own process: `python -m wl.signer_proc DIR`.

The process makes its own key in DIR and is the only one that reads it. It prints one line with its
port. The token comes from GRAFOMEM_SIGNER_TOKEN. Same user and same machine as the runner, so this
separates processes and does not protect against that user.
"""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path



from . import ROOT  # noqa: F401  (puts P0 on the path)
from p0.store import SRC

if __name__ == "__main__":
    sys.path.insert(0, str(SRC))
    import uvicorn
    from aml.cloud.signer import ChainedJsonlLog, LedgerSigner, create_signer_app
    d = Path(sys.argv[1])
    d.mkdir(parents=True, exist_ok=True)
    seed = d / "signing.seed"
    if not seed.exists():
        with open(os.open(seed, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(os.urandom(32).hex())
    signer = LedgerSigner.from_seed_hex(seed.read_text(), f"withdrawn-lesson-{d.name}", ChainedJsonlLog(str(d / "log.jsonl")),
                                        observations=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1], flush=True)
    uvicorn.Server(uvicorn.Config(create_signer_app(signer, os.environ["GRAFOMEM_SIGNER_TOKEN"]), log_level="error")).run(sockets=[sock])
