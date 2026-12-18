"""The SMTP sink over a real socket on 127.0.0.1 (the only tests that open one)."""

from __future__ import annotations

import email
import email.policy
import smtplib
import socket
import threading

import pytest

from fakes.smtp_sink import SinkServer


@pytest.fixture
def sink(tmp_path):
    server = SinkServer(("127.0.0.1", 0), tmp_path / "drafts")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def talk(port: int, lines: list[str]) -> list[str]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        f = s.makefile("rwb")

        def reply() -> str:
            line = text = f.readline().decode()
            while line[3:4] == "-":  # a multi-line reply: keep reading to its last line
                line = f.readline().decode()
                text += line
            return text.strip()

        replies = [reply()]
        for line in lines:
            f.write(line.encode() + b"\r\n")
            f.flush()
            replies.append(reply())
        return replies


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_a_message_sent_with_smtplib_is_saved_as_one_eml(sink):
    port = sink.server_address[1]
    msg = email.message.EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "sales.desk@example.com", "a@example.org", "Re: hi"
    msg.set_content("line one\n.leading dot\nend\n")
    with smtplib.SMTP("127.0.0.1", port, timeout=5) as client:
        client.ehlo("test")
        client.send_message(msg)
    files = sorted(sink.out_dir.glob("*.eml"))
    assert [f.name for f in files] == ["0001.eml"]
    saved = email.message_from_bytes(files[0].read_bytes(), policy=email.policy.default)
    assert saved["To"] == "a@example.org" and saved["Subject"] == "Re: hi"
    body = saved.get_content()
    assert "\n.leading dot" in body and "..leading" not in body  # unstuffed at the line start


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_the_command_order_is_enforced_and_unknown_commands_are_refused(sink):
    replies = talk(
        sink.server_address[1],
        ["HELO t", "RCPT TO:<a@example.org>", "DATA", "AUTH PLAIN x", "STARTTLS", "NOOP", "QUIT"],
    )
    assert replies[0].startswith("220")
    assert [r[:3] for r in replies[1:]] == ["250", "503", "503", "502", "502", "250", "221"]
    assert not list(sink.out_dir.glob("*.eml"))


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_rset_drops_the_envelope(sink):
    replies = talk(
        sink.server_address[1],
        ["EHLO t", "MAIL FROM:<x@example.com>", "RSET", "RCPT TO:<a@example.org>", "QUIT"],
    )
    assert replies[1].startswith("250-smtp-sink")
    assert [r[:3] for r in replies[2:]] == ["250", "250", "503", "221"]


def session(port: int, body: bytes) -> tuple[list[str], list[str]]:
    """HELO, MAIL, RCPT, DATA, the raw body, then NOOP and QUIT: the reply codes after DATA."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        f = s.makefile("rwb")
        got = [f.readline()]
        for cmd in (b"HELO t", b"MAIL FROM:<a@example.com>", b"RCPT TO:<b@example.org>", b"DATA"):
            f.write(cmd + b"\r\n")
            f.flush()
            got.append(f.readline())
        f.write(body + b"NOOP\r\nQUIT\r\n")
        f.flush()
        got += [f.readline(), f.readline(), f.readline()]
        return [g[:3].decode() for g in got[:5]], [g[:3].decode() for g in got[5:]]


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_a_line_over_1000_octets_is_refused_whole_and_its_rest_is_never_a_command(sink):
    # the review's repro S1: the 2049th byte of a long line starts ".\r\n"
    body = b"Subject: x\r\n\r\n" + b"a" * 2048 + b".\r\nafter the split\r\n.\r\n"
    before, after = session(sink.server_address[1], body)
    assert before == ["220", "250", "250", "250", "354"]
    assert after == ["500", "250", "221"]  # line too long after the lone dot, then NOOP, QUIT
    assert not list(sink.out_dir.glob("*.eml"))


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_a_line_of_exactly_1000_octets_is_kept_and_a_long_command_drops_the_envelope(sink):
    line = b"b" * 998 + b"\r\n"
    before, after = session(sink.server_address[1], b"Subject: y\r\n\r\n" + line + b".\r\n")
    assert after == ["250", "250", "221"]
    [saved] = sorted(sink.out_dir.glob("*.eml"))
    assert line in saved.read_bytes()
    replies = talk(
        sink.server_address[1], ["MAIL FROM:<x@example.com>", "X" * 1200, "RCPT TO:<a@example.org>"]
    )
    assert [r[:3] for r in replies[1:]] == ["250", "500", "503"]
