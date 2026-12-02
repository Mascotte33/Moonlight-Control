def escalation(info, fix_rounds):
    stuck = any(lb["name"] == "needs-human" for lb in info["labels"])
    rung = 3 if stuck else min(2, fix_rounds)
    return {"rung": rung, "outcome": "needs-human" if stuck else "merged"}
