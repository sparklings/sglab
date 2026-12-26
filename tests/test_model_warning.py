"""모델 미지정 경고(웹 화면·서버 판정). 모델을 안 정하면 CLI 기본 모델로 돌아 비용이 크게 달라질 수 있다."""

from types import SimpleNamespace

from sglab import server, ui
from sglab.settings import Profile, load, save, upsert


def page(model_unset):
    return ui.dashboard([], [], [], control=True, token="t", workdir="w", model_unset=model_unset)


class TestForm:
    def test_warns_when_unset(self):
        assert "모델이 지정되지 않았습니다" in page(True)

    def test_silent_when_pinned(self):
        assert "모델이 지정되지 않았습니다" not in page(False)

    def test_read_only_dashboard_has_no_form_warning(self):
        html = ui.dashboard([], [], [], control=False, token="", model_unset=True)
        assert "모델이 지정되지 않았습니다" not in html


class TestModelUnset:
    def jobs(self, model):
        return SimpleNamespace(config=SimpleNamespace(model=model))

    def test_unset_when_neither_serve_nor_profile_has_model(self):
        assert server.model_unset(self.jobs(None)) is True

    def test_serve_model_counts(self):
        assert server.model_unset(self.jobs("claude-sonnet-5-5")) is False

    def test_active_profile_model_counts(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SGLAB_SETTINGS", str(tmp_path / "s.json"))
        s = load()
        upsert(s, Profile(name="pinned", backend="claude", model="claude-sonnet-5-5"))
        s.active = "pinned"
        save(s)
        assert server.model_unset(self.jobs(None)) is False

    def test_no_jobs_means_no_warning(self):
        assert server.model_unset(None) is False
