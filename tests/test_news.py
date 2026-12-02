"""When Parley may break in with background news: one item per session, never twice, within a budget."""

from parley.agent.news import Budget, Moment, NewsDesk, news_instructions


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def news(sid, category="finished", key=None, summary=None, urgency=0.5):
    return {
        "key": key or f"{sid}:1:{category}",
        "session_id": sid,
        "session": sid.title(),
        "category": category,
        "urgency": urgency,
        "summary": summary or f"{sid} {category}",
    }


LULL = Moment(user_speaking=False, agent_busy=False, seconds_since_user_spoke=30)
PAUSE = Moment(user_speaking=False, agent_busy=False, seconds_since_user_spoke=3)  # a breath, not a lull
TALKING = Moment(user_speaking=True, agent_busy=False, seconds_since_user_spoke=0)


def desk():
    c = Clock()
    return NewsDesk(Budget(), c), c


def test_newer_news_about_a_session_replaces_what_was_queued():
    d, _ = desk()
    assert d.offer(news("auth", "question", key="auth:1:q")) == "queued"
    assert d.offer(news("auth", "finished", key="auth:2:outcome")) == "replaced"
    assert [n.key for n in d.held()] == ["auth:2:outcome"]


def test_news_already_told_is_never_queued_again():
    d, c = desk()
    d.offer(news("auth"))
    d.mark_told(d.candidates(LULL))
    c.t += 3600
    assert d.offer(news("auth")) == "repeat"
    assert d.offer(news("auth")) == "repeat"
    assert d.held() == []


def test_the_same_news_twice_in_the_queue_is_one_item():
    d, _ = desk()
    d.offer(news("auth"))
    assert d.offer(news("auth")) == "repeat"
    assert len(d.held()) == 1


def test_nothing_breaks_in_while_someone_talks_or_parley_is_busy():
    d, _ = desk()
    d.offer(news("auth", "approval", urgency=1.0))
    assert d.candidates(TALKING) == []
    assert d.candidates(Moment(False, True, 30)) == []


def test_routine_news_waits_for_a_lull_and_urgent_news_does_not():
    d, _ = desk()
    d.offer(news("copy", "finished"))
    assert d.candidates(PAUSE) == []
    assert [n.session_id for n in d.candidates(LULL)] == ["copy"]
    d.offer(news("auth", "approval", urgency=1.0))
    assert [n.session_id for n in d.candidates(PAUSE)] == ["auth"]  # urgent goes first, at a pause


def test_there_is_no_override_that_forces_held_news_out():
    """Before, anything held went out after 45 seconds at the first three-second pause."""
    d, c = desk()
    d.offer(news("copy", "finished"))
    for _ in range(60):  # ten minutes of talk with three-second pauses
        c.t += 10
        assert d.candidates(PAUSE) == []
    assert len(d.held()) == 1


def test_routine_news_goes_out_as_one_digest():
    d, _ = desk()
    for sid in ("a", "b", "c"):
        d.offer(news(sid, "finished"))
    items = d.candidates(LULL)
    assert [n.session_id for n in items] == ["a", "b", "c"]
    text = news_instructions(items)
    assert "3 background sessions" in text and "no question" in text


def test_interruptions_are_spaced_out():
    d, c = desk()
    d.offer(news("a", "approval", urgency=1.0))
    d.mark_told(d.candidates(LULL))
    d.offer(news("b", "blocked", urgency=0.9))
    c.t += 10
    assert d.candidates(LULL) == []  # within min_gap_s of the last one
    c.t += 25
    assert [n.session_id for n in d.candidates(LULL)] == ["b"]


def test_routine_news_has_its_own_gap_and_a_budget_per_window():
    d, c = desk()
    b = d.budget
    for i in range(b.routine_per_window):
        d.offer(news(f"s{i}", "finished"))
        d.mark_told(d.candidates(LULL))
        d.offer(news(f"t{i}", "finished"))
        c.t += b.min_gap_s
        assert d.candidates(LULL) == []  # the routine gap is longer
        c.t += b.routine_gap_s
        d.mark_told(d.held())  # (said some other way; keep the queue clean)
    d.offer(news("late", "finished"))
    assert d.candidates(LULL) == []  # budget spent for this window
    c.t += b.window_s
    assert [n.session_id for n in d.candidates(LULL)] == ["late"]


def test_quiet_holds_routine_news_but_lets_urgent_through():
    d, _ = desk()
    d.quiet = True
    d.offer(news("copy", "finished"))
    assert d.candidates(LULL) == []
    d.offer(news("auth", "blocked", urgency=0.9))
    assert [n.session_id for n in d.candidates(LULL)] == ["auth"]


def test_stale_routine_news_is_not_volunteered_but_is_kept_for_asking():
    d, c = desk()
    d.offer(news("copy", "finished"))
    c.t += d.budget.stale_s + 1
    assert d.candidates(LULL) == []
    assert [n.session_id for n in d.held()] == ["copy"]


def test_news_covered_by_session_details_is_dropped():
    d, _ = desk()
    d.offer(news("auth"))
    assert d.drop("auth") is not None
    assert d.offer(news("auth")) == "repeat"


def test_asking_for_news_does_not_spend_the_budget():
    d, _ = desk()
    d.offer(news("auth"))
    d.mark_told(d.held(), interrupted=False)
    assert d.spoken_at == [] and d.routine_at == []


def test_a_call_log_reads_back_as_a_transcript(tmp_path):
    from parley.agent.calllog import CallLog, latest, render

    log = CallLog("parley-room", folder=tmp_path)
    log.write("user", text="What's going on with auth?", who="Eirik")
    log.write("news.in", outcome="queued", category="finished", session="Copy")
    log.write("news.said", summaries=["Copy finished."])
    log.write("agent", text="Auth is waiting on you.")
    assert latest(tmp_path) == log.path
    text = render(log.path)
    assert "Eirik: What's going on with auth?" in text
    assert "** news said: Copy finished." in text
    assert "Parley: Auth is waiting on you." in text


def test_several_urgent_items_are_one_interruption_that_opens_a_briefing():
    d, _ = desk()
    d.offer(news("copy", "question", urgency=0.6))
    d.offer(news("auth", "approval", urgency=1.0))
    items = d.candidates(PAUSE)
    assert [n.session_id for n in items] == ["auth", "copy"]
    text = news_instructions(items)
    assert text.startswith("Break in: 2 background sessions need the human") and "auth approval" in text
