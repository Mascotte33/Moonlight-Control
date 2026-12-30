import json
import os
import time


def write_live_snapshot(path, snapshot, age_s=0.0):
    live = snapshot | {"ts": time.time() - age_s, "bot": snapshot["bot"] | {"live_mode": True}}
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(live))
    os.replace(partial, path)
