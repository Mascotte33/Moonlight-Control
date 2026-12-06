import re

DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def split_row(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def parse_changes(text):
    lines = text.split("## Process changes log", 1)[-1].splitlines()
    header = None
    out = []
    for line in lines[1:]:
        if line.startswith("## "):
            break
        if not line.startswith("|"):
            continue
        cells = split_row(line)
        if header is None:
            header = [c.lower() for c in cells]
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(header, cells, strict=False))
        if not DATE.fullmatch(row.get("date", "")):
            continue
        out.append(
            {
                "date": row["date"],
                "phase": row.get("phase", ""),
                "change": row.get("change", ""),
                "metric": row.get("metric", ""),
            }
        )
    return out


def missing_metric(changes):
    return [c["date"] + " " + c["change"] for c in changes if not c["metric"]]
