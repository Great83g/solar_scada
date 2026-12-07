"""Recolour the station's own templates without importing a version of its chart code."""
import re
from pathlib import Path

TEMPLATES = Path("dashboard/templates/dashboard")
STYLE_INCLUDE = '{% include "dashboard/tgs_brand_style.html" %}'
LOGO_INCLUDE = '{% include "dashboard/tgs_logo.html" %}'
FILES = {
    "navigation_style": {
        "#f6f7f4": "#f4f7fb", "#23362f": "#203247", "#59685f": "#53677d",
        "#e5e9e1": "#dce5ef", "#d5ded3": "#c7d5e4", "#66864c": "#416ab0",
        "#fcfcfa": "#fbfdff", "#eaf0d8": "#e7f1fd", "#dfe6cc": "#cbdff5",
        "#1b442f": "#2b4b7c", "#f8faf5": "#f6f9fd",
    },
    "live": {
        "#f4f5f0": "#eef3f9", "#f3f6ef": "#eff5fb", "#cfdbce": "#c7d5e4",
        "#23362f18": "#20324718", "#edf3e7": "#eaf2fd", "#f8faf5": "#f7faff",
        "#d5ded3": "#c7d5e4", "#23362f75": "#20324775", "#dce4d9": "#dce5ef",
        "#3e704e": "#3971af", "#718477": "#74899d",
    },
    "meteo": {
        "#3e704e": "#3971af", "#275e94": "#65519d", "#59685f": "#53677d",
        "#718477": "#74899d", "#dce4d9": "#dce5ef", "#829187": "#8395a9",
    },
    "forecast": {
        "#17745a": "#3971af", "#4a69a8": "#65519d",
        "#f1f3ef": "#eef3f9", "#25443416": "#20324716",
    },
    "forecast_chart": {
        "#17745a": "#3971af", "#4a69a8": "#65519d", "#52635b": "#53677d",
        "#e4eae5": "#dce5ef", "#59685f": "#53677d", "#728778": "#74899d",
    },
    "forecast_home_style": {"#265948": "var(--accent)"},
    "camera_card": {"#cad8cc": "#c7d5e4"},
}
HEX = re.compile(r"#[0-9a-f]{3,8}\b", re.I)
# Restrict JavaScript changes to complete colour literals. Keep identifiers,
# data, interpolation, and the station's own choice of opacity intact.
JS_PAINT = re.compile(
    r"""(?P<prefix>\b(?:fillStyle|strokeStyle|green|blue|actualColor|planColor)\s*=\s*"""
    r"""|\b(?:fill|stroke|color)\s*:\s*|\.addColorStop\(\s*[\d.]+\s*,\s*)"""
    r"""(?P<q>['"])(?P<paint>\#[0-9a-f]{3,8}|rgba\(\s*29\s*,\s*138\s*,\s*99\s*,\s*[.\d]+\s*\))(?P=q)""",
    re.I,
)
HTML_PART = re.compile(r"""<style\b[^>]*>(?P<css>.*?)</style\s*>|<script\b[^>]*>(?P<js>.*?)</script\s*>|\bstyle\s*=\s*(?P<q>['"])(?P<inline>.*?)(?P=q)""", re.I | re.S)
OLD_MARK = re.compile(r'<span class="brand-mark"[^>]*>[^<]*</span>\s*<span>\s*SOLAR\s*<span class="brand-sub">\s*SCADA\s*</span>\s*</span>')
OLD_WORKSPACE = re.compile(r'<div class="workspace">\s*<strong>Academ-ai</strong>\s*<small>Солнечная энергетика</small>\s*</div>')


def navigation(text):
    if LOGO_INCLUDE not in text:
        text, count = OLD_MARK.subn(LOGO_INCLUDE, text)
        if count != 1:
            raise ValueError("Не найдена однозначная эмблема SOLAR SCADA в меню станции.")
    return OLD_WORKSPACE.sub("", text)


def recolour(name, text):
    palette = FILES[name]

    def js_colour(match):
        value = match["paint"]
        if value.startswith("#"):
            paint = palette.get(value.lower(), value)
        else:
            paint = re.sub(r"29\s*,\s*138\s*,\s*99", "57,113,175", value, count=1)
        return match["prefix"] + match["q"] + paint + match["q"]

    def section(match):
        group = "css" if match["css"] is not None else "inline"
        if match["js"] is not None:
            group = "js"
            revised = JS_PAINT.sub(js_colour, match[group])
        else:
            revised = HEX.sub(lambda m: palette.get(m[0].lower(), m[0]), match[group])
            revised = revised.replace("var(--green)", "var(--accent)").replace("var(--green-soft)", "var(--accent-soft)")
        start, end = match.span(group)
        return text[match.start():start] + revised + text[end:match.end()]

    result = HTML_PART.sub(section, text)
    if name == "navigation_style" and STYLE_INCLUDE not in result:
        newline = "\r\n" if "\r\n" in result else "\n"
        result += newline + STYLE_INCLUDE + newline
    return result
