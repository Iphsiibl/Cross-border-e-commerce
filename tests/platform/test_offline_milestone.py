"""M1 只能在网络隔离的专用合成实例中验证。"""
import pytest
import yaml

from platform_helpers import REPO_DIR


def test_isolation_override_does_not_change_the_normal_stack():
    folder = REPO_DIR / "deploy" / "compose"
    base = yaml.safe_load((folder / "compose.yaml").read_text(encoding="utf-8"))
    offline = yaml.safe_load((folder / "offline.yaml").read_text(encoding="utf-8"))
    assert set(base["networks"]) == {"platform", "monitoring"}
    assert base["networks"]["monitoring"]["internal"] is True
    assert offline == {"networks": {"platform": {"internal": True}}}


@pytest.mark.parametrize("name", ["m1-t601", "m1verify", "m1verifyoffline", "../prod", "m1verifyoffline;"])
def test_probe_rejects_an_existing_or_unrelated_project(name):
    from verify_offline_stack import check_project

    with pytest.raises(ValueError):
        check_project(name)


def test_operations_offline_only_stages_accepted_probes():
    import io
    import tarfile
    from verify_offline_stack import _scripts

    def names(enabled):
        with tarfile.open(fileobj=io.BytesIO(_scripts(operations=enabled))) as scripts:
            return set(scripts.getnames())

    assert names(True) - names(False) == {"m1/verify_market_stack.py", "m1/verify_supply_stack.py"}
    with tarfile.open(fileobj=io.BytesIO(_scripts(operations=True, service=True))) as bundle:
        assert set(bundle.getnames()) - names(True) == {"m1/verify_care_stack.py"}
