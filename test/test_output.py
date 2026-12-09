

def test_a_bar_in_a_log_prints_at_least_every_half_minute_even_when_the_percent_barely_moves():
    import io

    from bdnex.ui.output import Bar

    now = [0.0]
    out = io.StringIO()
    bar = Bar(1000, "Pages", stream=out, tty=False, clock=lambda: now[0])
    for _ in range(3):
        now[0] += 61
        bar.update("x")  # 0.1 % each time: the decile never changes, the half minute does
    assert len(out.getvalue().splitlines()) == 3


def test_a_bar_waiting_for_a_slow_step_says_where_it_is_in_a_log_after_a_quiet_spell():
    import io

    from bdnex.ui.output import Bar

    now = [0.0]
    out = io.StringIO()
    bar = Bar(29, "Album pages", stream=out, tty=False, clock=lambda: now[0])
    bar.update("page 1")
    bar.update("page 2")  # 2 done: a time left can be said
    now[0] += 5
    bar.refresh("waiting for page 3")
    assert out.getvalue().count("\n") == 1  # too soon after the last line: nothing new
    now[0] += 30
    bar.refresh("waiting for page 3")
    last = out.getvalue().splitlines()[-1]
    assert "2/29" in last and "waiting for page 3" in last
