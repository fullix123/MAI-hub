from django import template

register = template.Library()


@register.filter(name='lesson_kind_class')
def lesson_kind_class(kinds) -> str:
    """Подобрать CSS-класс бейджа по типу занятия МАИ согласно палитре Figma."""
    text = " ".join(kinds).casefold() if kinds else ""
    if "экз" in text:
        return "badge-red"
    if "зач" in text:
        return "badge-muted"
    if "лк" in text or "лекц" in text:
        return "badge-purple"
    if "пз" in text or "практ" in text or "сем" in text:
        return "badge-green"
    if "лр" in text or "лаб" in text:
        return "badge-orange"
    return "badge-blue"
