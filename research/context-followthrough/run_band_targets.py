"""Run only the separately frozen security-specific profit target study."""
import json

import replay

if __name__ == "__main__":
    path = replay.ROOT / "band-spec.json"
    spec = json.loads(path.read_text())
    replay.ARMS = [tuple(arm) for arm in spec["arms"]]
    replay.PROFILES = tuple(dict.fromkeys(profile for _, profile in replay.ARMS))
    replay.main(replay.ROOT / "band-targets", path)
