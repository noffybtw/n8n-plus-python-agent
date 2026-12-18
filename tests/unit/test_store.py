from __future__ import annotations

import string
import threading

from hypothesis import example, given, settings
from hypothesis import strategies as st

from lead_agent.store import LeadStore, lead_hash


def test_lead_hash_is_sha256_hex_of_email_and_message():
    h = lead_hash("a@example.com", "hello")
    assert len(h) == 64 and set(h) <= set(string.hexdigits.lower())
    assert h == lead_hash("a@example.com", "hello")


def test_lead_hash_ignores_case_and_spacing_but_not_content():
    base = lead_hash("Maya.Lindqvist@example.com", "Book a demo,  please.")
    assert base == lead_hash(" maya.lindqvist@EXAMPLE.com ", "book a DEMO, please. ")
    assert base != lead_hash("maya.lindqvist@example.com", "Book a demo later, please.")
    assert base != lead_hash("maya.lindqvist@example.org", "Book a demo, please.")


words = st.lists(st.text(alphabet="abcdefXYZ.,!", min_size=1, max_size=12), min_size=1, max_size=30)
ZERO_WIDTH_SPACE, SOFT_HYPHEN = chr(0x200B), chr(0x00AD)
# Unicode category Cf: invisible in a form, dropped before NFKC
FORMAT_CHARS = [ZERO_WIDTH_SPACE, SOFT_HYPHEN, chr(0x200C), chr(0x200D), chr(0x2060), chr(0xFEFF)]


@settings(max_examples=60, deadline=None)
@given(
    words=words,
    gaps=st.lists(st.sampled_from([" ", "  ", "\t", "\n"]), min_size=30),
    hidden=st.lists(st.sampled_from(["", *FORMAT_CHARS]), min_size=30),
)
@example(words=["a" * 12] * 30, gaps=["\n"] * 30, hidden=[""] * 30)
@example(words=["order"] * 3, gaps=[" "] * 30, hidden=[ZERO_WIDTH_SPACE] * 30)
@example(words=["order"] * 3, gaps=[" "] * 30, hidden=[SOFT_HYPHEN] * 30)
def test_any_respacing_or_recasing_of_a_message_gives_the_same_hash(words, gaps, hidden):
    plain = " ".join(words)
    spaced = "".join(w[:2] + hidden[i] + w[2:] + gaps[i] for i, w in enumerate(words))
    assert lead_hash("x@example.net", plain) == lead_hash("X@Example.NET", spaced.upper())


def test_zero_width_space_and_soft_hyphen_do_not_make_a_second_lead():
    base = lead_hash("maya.lindqvist@example.com", "Cafe order, please call")
    for ch in (ZERO_WIDTH_SPACE, SOFT_HYPHEN):
        assert lead_hash("maya.lindqvist@example.com", f"Cafe or{ch}der, please call") == base
        assert lead_hash(f"maya.lind{ch}qvist@example.com", "Cafe order, please call") == base


def test_claim_once_then_duplicate():
    store = LeadStore()
    assert store.claim("h1") is True
    assert store.claim("h1") is False
    store.finish("h1", {"score": 70})
    assert store.claim("h1") is False and store.status("h1") == "done"


def test_a_failed_claim_can_be_claimed_again_once():
    store = LeadStore()
    assert store.claim("h2")
    store.fail("h2")
    assert store.claim("h2") is True
    assert store.claim("h2") is False


def test_concurrent_claims_of_one_lead_give_exactly_one_owner():
    store = LeadStore()
    won: list[bool] = []
    barrier = threading.Barrier(8)

    def go():
        barrier.wait()
        won.append(store.claim("same"))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(won) == [False] * 7 + [True]


def test_the_store_survives_a_restart_on_a_file(tmp_path):
    path = tmp_path / "leads.sqlite3"
    first = LeadStore(path)
    first.claim("h3")
    first.finish("h3", {"score": 1})
    assert LeadStore(path).claim("h3") is False
