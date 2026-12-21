"""The request scheduler: one pause per egress, one request at a time per egress, requests served in the order they came."""

import threading
import time

import pytest

from bdnex.scheduler import AllFailed, FetchStopped, Scheduler


def test_a_request_returns_what_the_egress_answers_and_the_egress_rests_afterwards():
    s = Scheduler()
    assert s.run(lambda e: b"page " + e.encode(), ["a"], (5, 5)) == b"page a"
    assert s.ready["a"] > time.monotonic() + 3 and s.served == {"a": 1} and not s.busy


def test_the_second_request_to_an_egress_waits_for_its_pause():
    s = Scheduler()
    s.run(lambda e: b"", ["a"], (0.3, 0.3))
    started = time.monotonic()
    s.run(lambda e: b"", ["a"], (0, 0))
    assert 0.2 < time.monotonic() - started < 1.5


def test_an_egress_takes_one_request_at_a_time_and_the_others_work_beside_it():
    s = Scheduler()
    inside, most = [0], [0]
    lock = threading.Lock()

    def send(egress):
        with lock:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.05)
        with lock:
            inside[0] -= 1
        return b""

    for egresses, expected in ((["a"], 1), (["a", "b", "c"], 3)):
        most[0] = 0
        threads = [threading.Thread(target=s.run, args=(send, egresses, (0, 0))) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert most[0] == expected


def test_requests_are_served_in_the_order_they_came():
    s = Scheduler()
    order = []
    release = threading.Event()
    first = threading.Thread(target=s.run, args=(lambda e: release.wait(5) and b"", ["a"], (0, 0)))
    first.start()
    while "a" not in s.busy:
        time.sleep(0.005)
    threads = []
    for n in range(4):
        t = threading.Thread(target=s.run, args=(lambda e, n=n: order.append(n) or b"", ["a"], (0, 0)))
        t.start()
        threads.append(t)
        while s.waiting() < n + 1:  # (each one is in line before the next arrives)
            time.sleep(0.005)
    release.set()
    [t.join() for t in threads + [first]]
    assert order == [0, 1, 2, 3]


def test_a_failing_egress_is_marked_down_and_the_next_one_is_tried():
    s = Scheduler()

    def send(egress):
        if egress == "bad":
            raise ConnectionError("refused")
        return b"ok"

    assert s.run(send, ["bad", "good"], (0, 0), failover=(ConnectionError,)) == b"ok"
    assert "bad" in s.down and "good" not in s.down


def test_when_every_egress_fails_the_reasons_are_given():
    s = Scheduler()
    with pytest.raises(AllFailed) as err:
        s.run(lambda e: (_ for _ in ()).throw(ConnectionError(f"no {e}")), ["a", "b"], (0, 0), failover=(ConnectionError,))
    assert err.value.problems == ["a: no a", "b: no b"]


def test_a_final_error_stops_at_once_and_marks_nothing_down():
    s = Scheduler()
    asked = []

    def send(egress):
        asked.append(egress)
        raise LookupError("not there")

    with pytest.raises(LookupError):
        s.run(send, ["a", "b"], (0, 0), final=(LookupError,), failover=(Exception,))
    assert len(asked) == 1 and not s.down and not s.busy


def test_an_error_nobody_expected_is_the_callers_and_the_egress_is_given_back():
    s = Scheduler()
    with pytest.raises(KeyError):
        s.run(lambda e: (_ for _ in ()).throw(KeyError("x")), ["a"], (0, 0))
    assert not s.busy and not s.down


def test_a_stop_ends_the_wait_for_the_pause_and_the_wait_for_a_free_egress():
    s = Scheduler()
    s.run(lambda e: b"", ["a"], (60, 60))
    stopped = threading.Event()
    threading.Timer(0.1, stopped.set).start()
    started = time.monotonic()
    with pytest.raises(FetchStopped):
        s.run(lambda e: b"never", ["a"], (0, 0), stopped)
    assert time.monotonic() - started < 3 and not s.busy


def test_a_request_that_gave_up_does_not_stay_in_line():
    s = Scheduler()
    s.busy.add("a")  # (taken by someone else for good)
    stopped = threading.Event()
    stopped.set()
    with pytest.raises(FetchStopped):
        s.run(lambda e: b"", ["a"], (0, 0), stopped)
    assert s.waiting() == 0


def test_the_pause_before_a_request_is_the_one_function_tests_replace(monkeypatch):
    """No test makes anyone wait by replacing ``time.sleep``: the rest of an egress goes through ``scheduler.polite_pause``, looked up at each call."""
    from bdnex import scheduler

    rested = []
    monkeypatch.setattr(scheduler, "polite_pause", lambda seconds, stopped=None: rested.append(seconds) or False)
    s = Scheduler()
    s.run(lambda e: b"", ["a"], (50, 50), threading.Event())
    started = time.monotonic()
    s.run(lambda e: b"", ["a"], (0, 0), threading.Event())
    assert len(rested) == 1 and 40 < rested[0] <= 50 and time.monotonic() - started < 1


def test_pause_waits_and_ends_at_once_when_stopped():
    from bdnex import scheduler

    started = time.monotonic()
    assert scheduler.polite_pause(0.05) is False and time.monotonic() - started >= 0.04
    stopped = threading.Event()
    stopped.set()
    started = time.monotonic()
    assert scheduler.polite_pause(30, stopped) is True and time.monotonic() - started < 1


def test_the_error_when_every_egress_failed_carries_the_reasons_as_text():
    s = Scheduler()
    with pytest.raises(AllFailed) as err:
        s.run(lambda e: (_ for _ in ()).throw(ConnectionError("refused")), ["a", "b"], (0, 0), failover=(ConnectionError,))
    assert "a: refused" in str(err.value) and "b: refused" in str(err.value)


def test_an_egress_whose_request_was_never_sent_does_not_start_a_pause_and_is_not_counted():
    s = Scheduler()
    s.run(lambda e: b"", ["a"], (60, 60))
    before = s.ready["a"]
    stopped = threading.Event()
    threading.Timer(0.1, stopped.set).start()
    with pytest.raises(FetchStopped):
        s.run(lambda e: b"", ["a"], (60, 60), stopped)
    assert s.ready["a"] == before and s.served == {"a": 1}  # nothing was sent: no new pause, no new request counted


def test_without_a_stop_event_the_pause_is_waited_out_all_the_same():
    s = Scheduler()
    s.run(lambda e: b"", ["a"], (0.3, 0.3))
    started = time.monotonic()
    s.run(lambda e: b"", ["a"], (0, 0))  # (no event: the plain sleep)
    assert time.monotonic() - started > 0.2


def test_an_egress_that_answers_again_is_no_longer_down():
    s = Scheduler()
    fail = [True]

    def send(egress):
        if fail[0]:
            fail[0] = False
            raise ConnectionError("once")
        return b"ok"

    assert s.run(send, ["a", "b"], (0, 0), failover=(ConnectionError,)) == b"ok"
    assert "a" in s.down or "b" in s.down
    down = next(iter(s.down))
    s.down[down] -= 0  # (still marked: left alone for a while)
    for _ in range(3):
        s.run(lambda e: b"ok", [down], (0, 0))
    assert down not in s.down  # it answered: it is trusted again
