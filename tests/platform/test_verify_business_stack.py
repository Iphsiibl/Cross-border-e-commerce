"""业务工作区实机验收的写入前保护。"""
import pytest

import verify_business_stack as stack


def test_reject_non_verification_project_before_docker(monkeypatch):
    monkeypatch.setattr(stack, "docker", lambda *args: pytest.fail("不应访问其他项目"))
    with pytest.raises(ValueError):
        stack.verify("m1-t601", 36554)


@pytest.mark.parametrize("bad", ["port", "config", "initialized"])
def test_no_registration_in_mismatched_or_initialized_environment(monkeypatch, bad):
    def fake(*args):
        if args[0] == "port":
            return "0.0.0.0:36554" if bad == "port" else "127.0.0.1:36554"
        assert args[:3] == ("exec", "m1verifyabc-app-1", "printenv")
        assert args[3:] == tuple(stack.CONFIG)
        return "different" if bad == "config" else "\n".join(stack.CONFIG.values())

    def status(client, path):
        assert bad == "initialized" and path == "setup/status"
        return 200, {"admin_exists": True, "setup_required": False}

    monkeypatch.setattr(stack, "docker", fake)
    monkeypatch.setattr(stack, "call", status)
    monkeypatch.setattr(stack, "wait_for_health", lambda client: True)
    monkeypatch.setattr(stack.Client, "prime", lambda client: None)
    with pytest.raises(RuntimeError):
        stack.verify("m1verifyabc", 36554)
