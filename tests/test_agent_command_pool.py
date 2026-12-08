import inspect
import threading

import anyio
from command_socket_server import CommandSocketServer, json_reply

from mlc.agent.bot_socket import BotSocket
from mlc.agent.command import CommandBody, command_router


def test_command_answers_while_every_shared_worker_thread_is_hung(ipc_root):
    endpoint = f"ipc://{ipc_root}/command"
    command = command_router(BotSocket(endpoint, 1.0)).routes[0].endpoint
    release = threading.Event()

    async def scenario():
        shared = anyio.to_thread.current_default_thread_limiter()
        async with anyio.create_task_group() as group:
            for _ in range(int(shared.total_tokens)):
                group.start_soon(anyio.to_thread.run_sync, release.wait, 30)
            with anyio.fail_after(10):
                while shared.borrowed_tokens < shared.total_tokens:
                    await anyio.sleep(0.01)
            try:
                with anyio.fail_after(3):
                    body = CommandBody(cmd="estop")
                    if inspect.iscoroutinefunction(command):
                        return await command(body)
                    return await anyio.to_thread.run_sync(command, body)
            finally:
                release.set()

    with CommandSocketServer(
        endpoint, lambda r: json_reply({"schema_version": 1, "id": r["id"], "ok": True})
    ) as bot:
        reply = anyio.run(scenario)
    assert reply["ok"] is True
    assert [r["cmd"] for r in bot.received] == ["estop"]
