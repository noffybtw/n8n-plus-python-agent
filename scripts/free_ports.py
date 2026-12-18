"""free_ports.py N: print N distinct free TCP ports on 127.0.0.1, picked by binding port 0.

All N sockets are held open until every port is known, so the N ports differ; another process
can still take one before it is used (the window is the start-up of the run).
"""

from __future__ import annotations

import socket
import sys


def free_ports(n: int) -> list[int]:
    socks = []
    try:
        for _ in range(n):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            socks.append(s)
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


if __name__ == "__main__":
    print(" ".join(str(p) for p in free_ports(int(sys.argv[1]))))
