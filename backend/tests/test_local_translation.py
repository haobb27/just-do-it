import pytest

from app.adapters.local_translation import (
    LocalTranslator,
    TranslationError,
    display_quantity,
    numeric_signature,
)


def translator(*replies):
    adapter = LocalTranslator.__new__(LocalTranslator)
    pending = iter(replies)
    adapter.segment = lambda _: next(pending)
    adapter.simplify = lambda value: value
    return adapter


@pytest.mark.parametrize(("original", "expected"), [
    ("£1m", "100万英镑"), ("£2.5m", "250万英镑"), ("over 25,000", "over 25,000"),
    ("more than 1,800", "超过1,800"), ("up to 25,000", "最多25,000"),
])
def test_known_quantity_conversion(original, expected):
    assert display_quantity(original) == expected


def test_preserves_money_and_comparison_instead_of_trusting_model_digits():
    engine = translator("项目金额为[XK0]，将持续惠及[X1]名年轻人。")
    assert engine("A £1m program for up to 25,000 young people.") == "项目金额为100万英镑，将持续惠及最多25,000名年轻人。"


def test_numeric_signature_retains_sign_and_percent_unit():
    assert numeric_signature("−7％, +1,200") == numeric_signature("+1,200，-7%")
    assert numeric_signature("−7%") != numeric_signature("7%")
    assert numeric_signature("7%") != numeric_signature("7")


def test_missing_slot_can_be_recovered_once_using_another_marker():
    engine = translator("向全球科学家开放[XQ0]。", "向[Z1]名科学家开放[Z0]。")
    assert engine("Open ChatGPT to 200,000 researchers.") == "向200,000名科学家开放ChatGPT。"


def test_percentage_range_is_kept_as_one_value():
    engine = translator("编码时间缩短至[XQ0]。")
    assert engine("We cut coding time by 30–60%.") == "编码时间缩短30–60%。"


def test_percentage_endpoint_is_preserved():
    engine = translator("编码时间缩短至[XQ0]。")
    assert engine("We cut coding time to 60%.") == "编码时间缩短至60%。"


def test_duplicate_or_missing_slot_remains_a_failure():
    engine = translator("使用[XQ0]、[XQ0]。", "使用[Z0]。")
    with pytest.raises(TranslationError, match="protected_value_changed"):
        engine("Use ChatGPT and OpenAI.")


def test_extra_number_or_changed_percentage_remains_a_failure():
    with pytest.raises(TranslationError, match="number_mismatch"):
        translator("提升[XQ0]个百分点约10%")("Grew by 5%")
