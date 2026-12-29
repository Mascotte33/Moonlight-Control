REPO = "repos/{owner}/{repo}"


def kind(argv):
    argv = tuple(argv)
    if argv[:1] != ("api",):
        return None
    if argv[-1].startswith(f"{REPO}/issues?"):
        return "list"
    if argv[-1].endswith("/comments"):
        return "comments"
    if argv[1].endswith("/labels"):
        return "labels"
    if argv[1] == f"{REPO}/issues":
        return "create"
    return None


def created(calls):
    return [c for c in calls if kind(c) == "create"]


def fields(call, name):
    return [a.removeprefix(f"{name}=") for a in call if a.startswith(f"{name}=")]


def body_of(call):
    return fields(call, "body")[0]


def labels_of(call):
    return fields(call, "labels[]")
