"""Makes `python -m superflow` work."""

import sys

if __name__ == "__main__":
    if sys.version_info < (3, 11):  # noqa: UP036 - bin/superflow may find an older Python than pip would accept.
        sys.exit("SuperFlow needs Python 3.11 or newer. Ubuntu 24.04 and later have it.")
    from .cli import main

    sys.exit(main())
