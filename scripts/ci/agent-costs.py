import json

REPO = "Mascotte33/Moonlight-Control"
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def read_token_rows(text):
    rows = []
    for line in text.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return [r for r in rows if isinstance(r, dict)]


def number(value):
    return value if isinstance(value, int | float) else 0


def agent_costs(token_rows, pr, issue):
    agents = {}
    for row in token_rows:
        if not isinstance(row.get("role"), str) or not row["role"]:
            continue
        if row.get("repo", REPO) != REPO:
            continue
        if row.get("pr") != pr and not (issue is not None and row.get("issue") == issue):
            continue
        agent = agents.setdefault(
            row["role"],
            {
                "runs": 0,
                "cost_usd": 0.0,
                "models": [],
                "efforts": [],
                **dict.fromkeys(TOKEN_FIELDS, 0),
            },
        )
        agent["runs"] += 1
        agent["cost_usd"] = round(agent["cost_usd"] + number(row.get("cost_usd")), 4)
        for field in TOKEN_FIELDS:
            agent[field] += number(row.get(field))
        for key, value in (("models", row.get("model")), ("efforts", row.get("effort"))):
            if value and value not in agent[key]:
                agent[key].append(value)
    return agents
