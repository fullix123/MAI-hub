import html
import re
import uuid

import markdown
import nh3
from django import template
from django.utils.safestring import mark_safe

register = template.Library()

# Ловим либо блоки кода (их не трогаем), либо формулы $$...$$ и $...$
MATH_OR_CODE_RE = re.compile(
    r'(```[\s\S]*?```|`[^`\n]+?`)|(\$\$[\s\S]+?\$\$|\$(?!\s)(?:\\.|[^$\\\n])+(?<!\s)\$)'
)


@register.filter(name='render_markdown')
def render_markdown(value):
    if not value:
        return ""

    token = uuid.uuid4().hex
    math_blocks = []

    def protect_math(match):
        if match.group(1):
            return match.group(1)
        math_blocks.append(match.group(2))
        return f"MATHBLOCK{token}_{len(math_blocks) - 1}END"

    protected_text = MATH_OR_CODE_RE.sub(protect_math, value)

    raw_html = markdown.markdown(
        protected_text,
        extensions=[
            'fenced_code',
            'tables',
            'nl2br',
            'sane_lists',
        ],
    )

    clean_html = nh3.clean(raw_html)

    def restore_math(match):
        idx = int(match.group(1))
        return html.escape(math_blocks[idx])

    placeholder_re = re.compile(rf'MATHBLOCK{token}_(\d+)END')
    final_html = placeholder_re.sub(restore_math, clean_html)
    return mark_safe(final_html)
