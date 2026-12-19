import argparse
import fnmatch
import subprocess
import sys

SKIP_LABEL = "no-feature-change"
USER_FACING = (
    "src/mlc/*",
    "infra/ansible/roles/*",
    "infra/ansible/*.yml",
    "verify/scripts/mlc-verify",
)
FEATURES = "verify/features/"


def is_user_facing(path):
    if path.startswith("infra/ansible/") and path.count("/") == 2:
        return fnmatch.fnmatch(path, "infra/ansible/*.yml")
    return any(fnmatch.fnmatch(path, p) for p in USER_FACING if "/*.yml" not in p)


def check(files, labels):
    if SKIP_LABEL in labels:
        return []
    if any(f.startswith(FEATURES) for f in files):
        return []
    return [f for f in files if is_user_facing(f)]


def changed_files(base):
    out = subprocess.run(  # noqa: S603 fixed git argv, no shell
        ["git", "diff", "--name-only", f"{base}...HEAD"],  # noqa: S607 git resolved from PATH by design
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in out.stdout.splitlines() if line]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--labels", default="")
    args = parser.parse_args(argv)
    labels = [x.strip() for x in args.labels.split(",") if x.strip()]
    offending = check(changed_files(args.base), labels)
    if offending:
        print("user-facing files changed without a verify/features/ update:")
        for f in offending:
            print(f"  {f}")
        print(f"update verify/features/ or add the {SKIP_LABEL} label with a reason")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
