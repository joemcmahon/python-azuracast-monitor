"""Docker healthcheck entry point: exit 0 if the heartbeat is fresh."""
import sys

from heartbeat import main

if __name__ == "__main__":
    sys.exit(main())
