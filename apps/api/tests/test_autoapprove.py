from veriq.services.autoapprove import auto_approve_enabled


def test_auto_approve_defaults():
    assert auto_approve_enabled({}, "test") is True
    assert auto_approve_enabled({}, "live") is False
    assert auto_approve_enabled(None, "live") is False


def test_auto_approve_override():
    assert auto_approve_enabled({"auto_approve": {"live": True}}, "live") is True
    assert auto_approve_enabled({"auto_approve": {"test": False}}, "test") is False
    # an override for one mode leaves the other at its default
    assert auto_approve_enabled({"auto_approve": {"live": True}}, "test") is True
