"""A local SMTP sink on the standard library only (`smtpd` is gone in Python 3.12).

Answers EHLO/HELO, MAIL, RCPT, DATA, RSET, NOOP and QUIT; no AUTH, no STARTTLS, no relaying.
Every message that completes DATA is saved unchanged (dot-unstuffed) as NNNN.eml in the out dir:
that file is the reply draft. Anything else gets 502; a message over MAX_BYTES gets 552. Lines
are read whole: a line over MAX_LINE octets (RFC 5321 4.5.3.1.6: 1000 with CRLF) gets
`500 line too long` and drops the transaction (inside DATA: the reply comes after the lone dot,
nothing is saved), so the rest of a long line is never read as a command or as the end of DATA.
Run: python -m fakes.smtp_sink --port <port> --out <dir>
"""

from __future__ import annotations

import argparse
import socketserver
import threading
from pathlib import Path

MAX_BYTES = 1024 * 1024
MAX_LINE = 1000  # octets, CRLF included
NAME = "smtp-sink"
LINE_TOO_LONG = b"<line too long>"  # a marker object, compared by identity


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

    def read_line(self) -> tuple[bytes, bool]:
        """One whole line and whether it was too long (its rest is read and dropped)."""
        line = self.rfile.readline(MAX_LINE + 1)
        if len(line) <= MAX_LINE:
            return line, False
        rest = line
        while rest and not rest.endswith(b"\n"):
            rest = self.rfile.readline(MAX_LINE + 1)
        return line[:MAX_LINE], True

    def handle(self) -> None:
        sender: str | None = None
        rcpts: list[str] = []
        self.reply(f"220 {NAME} ready")
        while True:
            line, too_long = self.read_line()
            if not line:
                return
            if too_long:
                sender, rcpts = None, []
                self.reply("500 line too long")
                continue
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
                if data is LINE_TOO_LONG:
                    self.reply("500 line too long")
                elif len(data) > MAX_BYTES:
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
        """Whole lines up to the lone dot; the leading dot of a line is removed (RFC 5321
        4.5.2). LINE_TOO_LONG when a line was over MAX_LINE (read to the dot, nothing kept)."""
        chunks: list[bytes] = []
        size = 0
        too_long = False
        while True:
            line, cut = self.read_line()
            if not line:
                return None
            too_long = too_long or cut
            if not cut and line in (b".\r\n", b".\n"):
                return LINE_TOO_LONG if too_long else b"".join(chunks)
            if too_long:
                continue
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
