"""A local SMTP sink on the standard library only (`smtpd` is gone in Python 3.12).

Answers EHLO/HELO, MAIL, RCPT, DATA, RSET, NOOP and QUIT; no AUTH, no STARTTLS, no relaying.
Every message that completes DATA is saved unchanged (dot-unstuffed) as NNNN.eml in the out dir:
that file is the reply draft. Anything else gets 502; a message over MAX_BYTES gets 552.
Run: python -m fakes.smtp_sink --port <port> --out <dir>
"""

from __future__ import annotations

import argparse
import socketserver
import threading
from pathlib import Path

MAX_BYTES = 1024 * 1024
MAX_LINE = 2048
NAME = "smtp-sink"


class SinkServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], out_dir: Path):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.save_lock = threading.Lock()
        super().__init__(address, SinkHandler)

    def save(self, data: bytes) -> Path:
        with self.save_lock:
            n = len(list(self.out_dir.glob("*.eml"))) + 1
            while True:
                path = self.out_dir / f"{n:04d}.eml"
                try:
                    with path.open("xb") as fh:
                        fh.write(data)
                    return path
                except FileExistsError:
                    n += 1


class SinkHandler(socketserver.StreamRequestHandler):
    server: SinkServer

    def reply(self, text: str) -> None:
        self.wfile.write(text.encode("ascii") + b"\r\n")
        self.wfile.flush()

    def handle(self) -> None:
        sender: str | None = None
        rcpts: list[str] = []
        self.reply(f"220 {NAME} ready")
        while True:
            line = self.rfile.readline(MAX_LINE)
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip("\r\n")
            verb, _, arg = text.partition(" ")
            verb = verb.upper()
            if verb == "EHLO":
                self.reply(f"250-{NAME}\r\n250 8BITMIME")
            elif verb == "HELO":
                self.reply(f"250 {NAME}")
            elif verb == "MAIL" and arg.upper().startswith("FROM:"):
                sender, rcpts = arg[5:].strip(), []
                self.reply("250 OK")
            elif verb == "RCPT" and arg.upper().startswith("TO:"):
                if sender is None:
                    self.reply("503 MAIL first")
                    continue
                rcpts.append(arg[3:].strip())
                self.reply("250 OK")
            elif verb == "DATA":
                if not rcpts:
                    self.reply("503 RCPT first")
                    continue
                self.reply("354 End data with <CR><LF>.<CR><LF>")
                data = self.read_data()
                if data is None:
                    return
                if len(data) > MAX_BYTES:
                    self.reply("552 message too big")
                else:
                    path = self.server.save(data)
                    self.reply(f"250 OK saved {path.name}")
                sender, rcpts = None, []
            elif verb == "RSET":
                sender, rcpts = None, []
                self.reply("250 OK")
            elif verb == "NOOP":
                self.reply("250 OK")
            elif verb == "QUIT":
                self.reply("221 bye")
                return
            else:
                self.reply("502 command not implemented")

    def read_data(self) -> bytes | None:
        """Lines up to the lone dot; a leading dot of a line is removed (RFC 5321 4.5.2)."""
        chunks: list[bytes] = []
        size = 0
        while True:
            line = self.rfile.readline(MAX_LINE)
            if not line:
                return None
            if line in (b".\r\n", b".\n"):
                return b"".join(chunks)
            if line.startswith(b"."):
                line = line[1:]
            size += len(line)
            if size <= MAX_BYTES + 1:
                chunks.append(line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fakes.smtp_sink")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    with SinkServer((args.host, args.port), args.out) as server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
