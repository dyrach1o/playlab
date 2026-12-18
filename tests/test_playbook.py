import numpy as np

from playlab import screens
from playlab.playbook import Playbook


def _img(seed):
    rng = np.random.default_rng(seed)
    return np.kron(rng.integers(0, 255, (18, 32, 3), dtype=np.uint8), np.ones((40, 40, 1), np.uint8))


def test_remembers_what_worked_and_survives_reload(tmp_path):
    path = tmp_path / "pb.json"
    pb = Playbook(path)
    fp = screens.fingerprint(_img(1))
    act = {"type": "key", "key": "1", "_internal": 3}
    assert pb.lookup(fp) is None
    pb.record(fp, "grab your sniper", act, progressed=True)
    hit = Playbook(path).lookup(fp)
    assert hit and hit["action"] == {"type": "key", "key": "1"}


def test_failing_entry_stops_being_used_then_dropped(tmp_path):
    pb = Playbook(tmp_path / "pb.json")
    fp = screens.fingerprint(_img(2))
    act = {"type": "click", "box": [0.1, 0.1, 0.2, 0.2]}
    pb.record(fp, "x", act, True)
    pb.record(fp, "x", act, False)
    assert pb.lookup(fp) is None  # wins no longer above fails
    for _ in range(3):
        pb.record(fp, "x", act, False)
    assert len(pb) == 0


def test_moving_targets_and_non_progress_not_stored(tmp_path):
    pb = Playbook(tmp_path / "pb.json")
    fp = screens.fingerprint(_img(3))
    pb.record(fp, "shoot", {"type": "aim_shoot", "box": [0.4, 0.4, 0.5, 0.5]}, True)
    pb.record(fp, "nothing", {"type": "key", "key": "e"}, False)
    assert len(pb) == 0
