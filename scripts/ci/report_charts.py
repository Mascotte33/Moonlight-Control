from html import escape

W, H, L, R, T, B = 720, 300, 50, 20, 40, 60
COLORS = ("#2a5bd7", "#0f8a7a", "#b45a09", "#8a3fb0")


def x_of(index, count):
    return L + (W - L - R) * (index / (count - 1) if count > 1 else 0.5)


def line_chart(title, labels, series, phase_starts=(), changes=()):
    top = max([v for vals in series.values() for v in vals if v is not None] + [1])

    def y_of(v):
        return T + (H - T - B) * (1 - v / top)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
        'font-family="sans-serif" font-size="11">',
        f'<rect width="{W}" height="{H}" fill="#fff"/>',
        f'<text x="{L}" y="20" font-size="14" font-weight="bold">{escape(title)}</text>',
        f'<line x1="{L}" y1="{H - B}" x2="{W - R}" y2="{H - B}" stroke="#888"/>',
        f'<text x="4" y="{T + 4}">{top:g}</text><text x="4" y="{H - B}">0</text>',
    ]
    count = len(labels)
    vline = (
        '<line class="{}" x1="{x:.1f}" y1="{}" x2="{x:.1f}" y2="{}" '
        'stroke="{}" stroke-dasharray="{}"'
    )
    for i, label in enumerate(labels):
        x, y = x_of(i, count), H - B + 14
        out.append(
            f'<text x="{x:.1f}" y="{y}" text-anchor="end" transform="rotate(-45 {x:.1f} {y})">'
            f"{escape(label)}</text>"
        )
    for index, name in phase_starts:
        x = x_of(index, count)
        out.append(vline.format("phase", T, H - B, "#444", "6 3", x=x) + "/>")
        out.append(f'<text x="{x + 3:.1f}" y="{T + 10}">{escape(name)}</text>')
    for index, name in changes:
        x = x_of(index, count)
        out.append(vline.format("change", T, H - B, "#b45a09", "2 3", x=x) + ">")
        out.append(f"<title>{escape(name)}</title></line>")
    for n, (name, values) in enumerate(series.items()):
        color = COLORS[n % len(COLORS)]
        points = " ".join(
            f"{x_of(i, count):.1f},{y_of(v):.1f}" for i, v in enumerate(values) if v is not None
        )
        out.append(
            f'<polyline class="series" fill="none" stroke="{color}" stroke-width="2" '
            f'points="{points}"/>'
        )
        out.append(f'<text x="{L + 130 * n}" y="{H - 6}" fill="{color}">{escape(name)}</text>')
    out.append("</svg>")
    return "\n".join(out)


def marker_indexes(labels, changes):
    out = []
    for change in changes:
        later = [i for i, label in enumerate(labels) if label >= change["date"]]
        if later:
            out.append((later[0], change["change"]))
    return out


def quality_chart(days, changes):
    labels = [d["day"] for d in days]
    starts = [
        (i, f"phase {d['phase']}")
        for i, d in enumerate(days)
        if i == 0 or d["phase"] != days[i - 1]["phase"]
    ]
    series = {
        "fix rounds per PR": [d["fix_rounds_per_pr"] for d in days],
        "first-run green %": [d["green_rate"] / 10 for d in days],
    }
    title = "Quality per day (green rate shown as % / 10)"
    return line_chart(title, labels, series, starts, marker_indexes(labels, changes))


def cost_chart(phases):
    labels = [f"phase {p}" for p in phases]
    roles = sorted({r for s in phases.values() for r in s["cost"]})
    series = {role: [phases[p]["cost"][role] for p in phases] for role in roles}
    return line_chart("Cost per agent per phase (USD)", labels, series)
