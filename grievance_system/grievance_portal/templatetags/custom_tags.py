from django import template

register = template.Library()

@register.filter
def percentage(value, total):
    try:
        return round((value / total) * 100, 1)
    except (ZeroDivisionError, TypeError):
        return 0

@register.filter
def short_uuid(value):
    return str(value)[:8].upper()

@register.filter
def priority_badge(level):
    colors = {'low': 'success', 'medium': 'warning', 'high': 'danger', 'critical': 'dark'}
    return colors.get(level, 'secondary')

@register.filter
def subtract(value, arg):
    try:
        return int(value) - int(arg)
    except (ValueError, TypeError):
        return 0
