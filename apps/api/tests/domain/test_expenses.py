import pytest
from pathik.domain.expenses import (
    ExpenseCategory,
    ExpenseRecord,
    classify_category,
    clean_note,
    paise_to_rupees,
    rupees_to_paise,
    summarize,
)


@pytest.mark.parametrize(
    ("note", "category"),
    [
        ("Lunch at LMB", ExpenseCategory.FOOD),
        ("chai", ExpenseCategory.FOOD),
        ("Auto to the ghat", ExpenseCategory.TRANSPORT),
        ("petrol", ExpenseCategory.TRANSPORT),
        ("Hotel for two nights", ExpenseCategory.STAY),
        ("Museum entry", ExpenseCategory.TICKETS),
        ("Silk saree", ExpenseCategory.SHOPPING),
        ("Mystery", ExpenseCategory.OTHER),
    ],
)
def test_classify_category(note: str, category: ExpenseCategory) -> None:
    assert classify_category(note) == category


def test_food_wins_over_later_rules() -> None:
    assert classify_category("lunch near the hotel") == ExpenseCategory.FOOD


def test_clean_note_collapses_spaces_and_caps_length() -> None:
    assert clean_note("  a   b \n c ") == "a b c"
    assert len(clean_note("x" * 100)) == 60


@pytest.mark.parametrize(
    ("rupees", "paise"),
    [(450, 45000), (0.1 + 0.2, 30), (10.005, 1001), (10.004, 1000), (1, 100)],
)
def test_rupees_to_paise_rounds_half_up(rupees: float, paise: int) -> None:
    assert rupees_to_paise(rupees) == paise


@pytest.mark.parametrize("bad", [0, -5, 0.004, 10_000_001])
def test_rupees_to_paise_rejects_out_of_range(bad: float) -> None:
    with pytest.raises(ValueError):
        rupees_to_paise(bad)


def test_paise_round_trip() -> None:
    assert paise_to_rupees(rupees_to_paise(123.45)) == 123.45


def test_summarize_groups_by_category_and_day() -> None:
    records = [
        ExpenseRecord(45000, ExpenseCategory.FOOD, 1),
        ExpenseRecord(20000, ExpenseCategory.TRANSPORT, 2),
        ExpenseRecord(15000, ExpenseCategory.FOOD, 2),
        ExpenseRecord(10000, ExpenseCategory.OTHER, None),
    ]
    summary = summarize(records, budget_paise=100000, planned_by_day={1: 395000})

    assert summary.total_paise == 90000
    assert summary.count == 4
    assert summary.remaining_paise == 10000
    assert summary.by_category[ExpenseCategory.FOOD] == 60000
    assert [d.day for d in summary.by_day] == [1, 2, None]
    assert summary.by_day[0].planned_paise == 395000
    assert summary.by_day[1].planned_paise is None


def test_summarize_over_budget_is_negative_remaining() -> None:
    summary = summarize([ExpenseRecord(150000, ExpenseCategory.STAY, None)], budget_paise=100000)
    assert summary.remaining_paise == -50000


def test_summarize_without_budget_has_no_remaining() -> None:
    summary = summarize([])
    assert summary.total_paise == 0
    assert summary.remaining_paise is None
    assert summary.by_day == ()
