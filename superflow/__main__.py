"""Makes `python -m superflow` work."""

import os
import sys

if __name__ == "__main__":
    if sys.version_info < (3, 11):  # noqa: UP036 - bin/superflow may find an older Python than pip would accept.
        sys.exit("SuperFlow needs Python 3.11 or newer. Ubuntu 24.04 and later have it.")
    from .paths import parts_dir

    if (parts := parts_dir()).is_dir():  # Optional parts of the downloaded app, also for the speech engine's process.
        sys.path.append(str(parts))
        os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [os.environ.get("PYTHONPATH"), str(parts)]))
    from .cli import main

    sys.exit(main())
