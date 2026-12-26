"""Use installed UI font families without shipping fonts or altering user content."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QComboBox, QSizePolicy
from i18n import tr
from visual import frame, label, button, GRAY, INK


def choices():
    ws = QFontDatabase.WritingSystem

    def names(script):
        return {
            name
            for name in QFontDatabase.families(script)
            if name
            and not name.startswith("@")
            and not any(c in name for c in '"\\;{}\r\n')
        }

    chinese = names(ws.SimplifiedChinese) | names(ws.TraditionalChinese)
    # Put a Latin face first in the fallback list. A CJK font in this slot
    # could render the whole string and silently override the Chinese choice.
    latin = names(ws.Latin)
    return {
        "zh": sorted(chinese, key=str.casefold),
        "en": sorted(latin - chinese or latin, key=str.casefold),
    }


def family_css(prefs):
    selected = {lang: prefs.value("font/" + lang, "") for lang in ("zh", "en")}
    if not any(selected.values()):
        return ""
    available = choices()
    valid = {
        lang: name if name in available[lang] else "" for lang, name in selected.items()
    }
    if not any(valid.values()):
        return ""
    english = valid["en"] or next(
        (
            name
            for name in (
                "Segoe UI",
                "Noto Sans",
                "DejaVu Sans",
                "Liberation Sans",
                "Arial",
            )
            if name in available["en"]
        ),
        "",
    )
    return "".join('"' + name + '",' for name in (english, valid["zh"]) if name)


def controls(box, w):
    from dashboard import theme

    fonts = choices()
    row = frame(box)
    selectors = {}
    for lang, title in (("zh", "中文字体"), ("en", "英文字体")):
        label(row, tr(title), 13, INK, 500)
        combo = QComboBox()
        combo.setObjectName("font/" + lang)
        combo.setMinimumWidth(88)
        combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        combo.addItem(tr("系统默认"), "")
        for name in fonts[lang]:
            combo.addItem(name, name)
        combo.setCurrentIndex(
            max(0, combo.findData(w.preferences.value("font/" + lang, "")))
        )
        combo.setEnabled(bool(fonts[lang]))
        combo.setMaxVisibleItems(12)
        row.addWidget(combo, 1)
        selectors[lang] = combo
    sample = frame(box, "settingGroup", pad=(12, 4, 6, 4))
    label(
        sample,
        "远程服务器    RemoteAnything    GPU  0123456789",
        14,
        GRAY,
        500,
        1,
        True,
    ).setTextFormat(Qt.PlainText)

    def apply():
        for lang, combo in selectors.items():
            key = "font/" + lang
            if combo.currentData():
                w.preferences.setValue(key, combo.currentData())
            else:
                w.preferences.remove(key)
        w.preferences.sync()
        theme(w.theme, w.preferences)
        w.notice.hide()
        w.notice.refresh()
        w.render()

    def reset():
        for combo in selectors.values():
            with QSignalBlocker(combo):
                combo.setCurrentIndex(0)
        apply()

    for combo in selectors.values():
        combo.currentIndexChanged.connect(apply)
    button(sample, tr("恢复默认字体"), reset, "link")
