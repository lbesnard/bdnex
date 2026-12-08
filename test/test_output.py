

def test_a_bar_in_a_log_prints_at_least_every_minute_even_when_the_percent_barely_moves():
    import io

    from bdnex.ui.output import Bar

    now = [0.0]
    out = io.StringIO()
    bar = Bar(1000, "Pages", stream=out, tty=False, clock=lambda: now[0])
    for _ in range(3):
        now[0] += 61
        bar.update("x")  # 0.1 % each time: the decile never changes, the minute does
    assert len(out.getvalue().splitlines()) == 3
