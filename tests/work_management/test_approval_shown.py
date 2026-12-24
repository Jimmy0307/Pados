"""The devices of an approval stay visible when another part of its text is hidden because it looks like a key."""
from pados.compute_node.approval_notice import approved_devices, shown_summary

LINE = f"other computers allowed (DEVICE_FIRST): lcn-{'0a' * 10} certificate sha256 {'0b' * 32}"
WHERE = "The text is sent to another computer first: Second."
KEY = "=".join(("password", "hunter2-hunter2"))


def test_the_devices_stay_when_the_text_above_is_hidden() -> None:
    shown = shown_summary(f"Summarize {KEY}\n{WHERE}\n{LINE}")
    assert "hunter2" not in shown and shown.endswith(f"\n{WHERE}\n{LINE}") and approved_devices(shown).names


def test_a_key_in_the_name_of_a_device_hides_the_name_only() -> None:
    shown = shown_summary(f"Summarize\nThe text is sent to another computer: {KEY}.\n{LINE}")
    assert "hunter2" not in shown and shown.startswith("Summarize\n") and shown.endswith(LINE)


def test_words_that_only_look_like_the_line_are_not_kept() -> None:
    assert "hunter2" not in shown_summary(f"a\nother computers allowed (DEVICE_FIRST): {KEY}")
    assert shown_summary("Just a text") == "Just a text"
