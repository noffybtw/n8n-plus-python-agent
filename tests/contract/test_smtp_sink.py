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
    assert ".leading dot" in saved.get_content()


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
