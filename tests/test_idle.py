from shanidar.worker import idle


def test_owner_input_pauses(monkeypatch):
    monkeypatch.setattr(idle, "seconds_since_input", lambda: 5)
    monkeypatch.setattr(idle, "gpu_utilization", lambda: 0)
    assert "owner active" in idle.owner_busy(running_job=True)


def test_other_program_on_gpu_pauses_only_when_we_are_idle(monkeypatch):
    monkeypatch.setattr(idle, "seconds_since_input", lambda: 999)
    monkeypatch.setattr(idle, "gpu_utilization", lambda: 90)
    assert "GPU in use" in idle.owner_busy(running_job=False)
    assert idle.owner_busy(running_job=True) is None  # that GPU load is our own job


def test_idle_owner_means_no_pause(monkeypatch):
    monkeypatch.setattr(idle, "seconds_since_input", lambda: 999)
    monkeypatch.setattr(idle, "gpu_utilization", lambda: 3)
    assert idle.owner_busy(running_job=False) is None
