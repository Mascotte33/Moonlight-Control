from __future__ import annotations

from mlc.agent.bind import BindAddressError, allowed_bind_host

STACK_PORTS = (9090, 9093, 3000)


def listening(ss_output: str) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {port: [] for port in STACK_PORTS}
    for line in ss_output.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[0] != "LISTEN":
            continue
        host, _, port = fields[3].rpartition(":")
        if port.isdigit() and int(port) in found:
            found[int(port)].append(host.strip("[]").split("%")[0])
    return found


def listener_problems(ss_output: str) -> list[str]:
    problems = []
    for port, hosts in listening(ss_output).items():
        if not hosts:
            problems.append(f"nothing listens on {port}")
        for host in hosts:
            try:
                allowed_bind_host(host)
            except BindAddressError:
                problems.append(f"{port} listens on {host or '*'}")
    return problems
