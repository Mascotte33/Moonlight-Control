import json


def render_review(template, data, phase):
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return (
        template.replace("__DATA__", payload)
        .replace("__PHASE__", str(phase))
        .replace("__NEXT__", str(phase + 1))
    )
