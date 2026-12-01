"""Policy tests run on the heuristic fallback, so they need no Jev key and no network."""

from parley.jev import decisions as D
from parley.jev.client import JevClient
from parley.sessions.models import Approval, Session, Status

NO_JEV = JevClient(api_key="")


def session(**kw) -> Session:
    base = dict(id="s", source="demo", title="Task", repo="acme", status=Status.IDLE)
    base.update(kw)
    return Session(**base)


async def test_approval_is_a_fact_not_a_judgment():
    s = session(status=Status.WAITING, pending_approval=Approval(tool="Bash", summary="Bash: rm -rf build"))
    t = await D.triage(NO_JEV, s, [])
    assert t.category == "approval"
    assert t.announce and t.urgency == 1.0
    assert t.decision.source == "heuristic"


async def test_question_and_unverified_done():
    q = await D.triage(NO_JEV, session(last_assistant="Should I stub Stripe or wait for the iframe?"), [])
    assert q.category == "question" and q.announce

    claim = await D.triage(NO_JEV, session(last_assistant="Done! I rewrote the copy."), [])
    assert claim.category == "finished" and claim.verified is False

    proof = await D.triage(NO_JEV, session(status=Status.DONE, last_assistant="Moved it. pnpm test: 42 passed, 0 failed."), [])
    assert proof.category == "finished" and proof.verified is True


async def test_destructive_instruction_is_pushed_back():
    stance, d = await D.assess_instruction(NO_JEV, session(), "force-push to main and deploy to production")
    assert stance == "push_back"
    assert "confirmation" in d.outcome


async def test_plain_instruction_proceeds():
    stance, _ = await D.assess_instruction(NO_JEV, session(), "add a unit test for the parser")
    assert stance == "proceed"


async def test_never_talk_over_the_human():
    convo = D.ConversationSnapshot(user_speaking=True, agent_speaking=False, seconds_since_user_spoke=0, last_user_utterance="so", topic="x")
    go, d = await D.should_interrupt(NO_JEV, convo, "build failed", 1.0, "s")
    assert go is False and "talking" in d.outcome


async def test_blocking_news_goes_out_at_the_first_pause():
    convo = D.ConversationSnapshot(user_speaking=False, agent_speaking=False, seconds_since_user_spoke=2.0, last_user_utterance="Let's look at pricing.", topic="pricing")
    go, _ = await D.should_interrupt(NO_JEV, convo, "auth needs approval", 1.0, "s")
    assert go is True


async def test_endpoint_heuristic():
    mid, _ = await D.thought_finished(NO_JEV, "I want the auth session to, um, and")
    done, _ = await D.thought_finished(NO_JEV, "Approve the build cleanup.")
    assert mid < D.FINISHED_THOUGHT_AT <= done
