"""Indian-style money formatting for replies."""


def format_inr(amount: float) -> str:
    """₹1,23,456: the last three digits, then groups of two."""
    whole = str(int(amount + 0.5))
    if len(whole) <= 3:
        return f"₹{whole}"
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return f"₹{','.join([*groups, tail])}"


def hours_minutes(minutes: float) -> str:
    hours, mins = divmod(int(minutes + 0.5), 60)
    if hours == 0:
        return f"{mins} min"
    return f"{hours} h" if mins == 0 else f"{hours} h {mins} min"


def budget_line(total: float, budget: float | None) -> str:
    if budget is None:
        return f"Total spent so far: {format_inr(total)}."
    if total > budget:
        return (
            f"Total spent: {format_inr(total)}. That's {format_inr(total - budget)} over your "
            f"{format_inr(budget)} budget."
        )
    pct = round(total / budget * 100)
    return (
        f"Total spent: {format_inr(total)} of {format_inr(budget)} ({pct}%). "
        f"{format_inr(budget - total)} left."
    )


def describe_expense(amount: float, note: str) -> str:
    return f"{format_inr(amount)} for {note[:1].lower()}{note[1:]}"
