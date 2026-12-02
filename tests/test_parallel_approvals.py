import asyncio

from parley.sessions.claude_code import ManagedRun
from parley.sessions.models import Status


def make_run():
    shown = {}

    async def emit(e):
        pass

    async def update(sid, fields):
        shown.update(fields)

    return ManagedRun("cc_test", "/tmp", "default", emit, update), shown


async def ask(run, *commands):
    tasks = [asyncio.create_task(run._can_use_tool("Bash", {"command": c}, None)) for c in commands]
    await asyncio.sleep(0.01)
    return tasks


def test_every_parallel_approval_gets_its_turn():
    async def go():
        run, shown = make_run()
        tasks = await ask(run, "one", "two", "three")
        seen = []
        for _ in tasks:
            ap = shown["pending_approval"]
            assert shown["status"] == Status.WAITING
            seen.append(ap.input["command"])
            assert run.resolve(ap.id, True)
            await asyncio.sleep(0.01)
        assert seen == ["one", "two", "three"]
        assert all(t.done() for t in tasks)
        assert shown["pending_approval"] is None and shown["status"] == Status.WORKING

    asyncio.run(go())


def test_a_yes_answers_only_the_call_it_was_given_for():
    async def go():
        run, shown = make_run()
        tasks = await ask(run, "ls", "rm -rf build")
        run.resolve(shown["pending_approval"].id, True)
        await asyncio.sleep(0.01)
        assert tasks[0].done() and not tasks[1].done()
        tasks[1].cancel()

    asyncio.run(go())


def test_a_cancelled_call_does_not_hide_the_next():
    async def go():
        run, shown = make_run()
        tasks = await ask(run, "one", "two")
        tasks[0].cancel()
        await asyncio.sleep(0.01)
        assert len(run.pending) == 1
        await run._show_pending()
        assert shown["pending_approval"].input["command"] == "two"
        tasks[1].cancel()

    asyncio.run(go())
