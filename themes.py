"""
Темы оформления: готовые палитры, свои темы, какая тема где стоит, обои темы.

Тема — это палитра из тех же десяти ролей, что даёт matugen (wallpaper_theme.ROLES),
поэтому все рендеры wallpaper_theme работают с ней без изменений. Особые темы:

  monochrome        — Monochrome Vivid: ничего не подмешивается (палитра None)
  wallpaper-vivid   — цвета из обоев, яркие (бывший режим vivid)
  wallpaper-tinted  — чёрно-белое с оттенком обоев (бывший режим tinted)

Состояние — ~/.config/wallpaper-theme/theme.json:
  {"system": "nord", "targets": {"rofi": "dracula"}, "wallpapers": true}
system — тема всей системы; targets — отдельные темы программ (нет ключа — как у
системы); wallpapers — менять ли обои вместе с темой.

Модуль без побочных эффектов при импорте; пути берутся из wallpaper_theme, чтобы
тесты подменяли их в одном месте.
"""
from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

import wallpaper_theme as wt

MONOCHROME = "monochrome"
WALLPAPER_VIVID = "wallpaper-vivid"
WALLPAPER_TINTED = "wallpaper-tinted"
WALLPAPER_MODE = {WALLPAPER_VIVID: "vivid", WALLPAPER_TINTED: "tinted"}
MODE_THEME = {"off": MONOCHROME, "vivid": WALLPAPER_VIVID, "tinted": WALLPAPER_TINTED}

# Что можно перекрасить отдельно. Порядок — как в окне настроек.
TARGETS = ("panel", "rofi", "settings", "kitty", "borders", "gtk", "lock", "rama")
TARGET_NAMES = {
    "panel": "Панель", "rofi": "Меню rofi", "settings": "Настройки",
    "kitty": "Терминал kitty", "borders": "Рамки окон", "gtk": "Программы GTK",
    "lock": "Экран блокировки", "rama": "Рама",
}


def _p(lowest, surface, container, high, on_surface, variant, outline, outline_variant,
       primary, on_primary):
    return {
        "surface_container_lowest": lowest, "surface": surface,
        "surface_container": container, "surface_container_high": high,
        "on_surface": on_surface, "on_surface_variant": variant,
        "outline": outline, "outline_variant": outline_variant,
        "primary": primary, "on_primary": on_primary,
    }


# Готовые темы. Цвета — из официальных палитр. hyprpanel — встроенная тема панели
# (/usr/share/hyprpanel/themes/<имя>.json) в варианте vivid, как и текущая
# Monochrome Vivid; у своих тем файла нет — цвета панели строятся из палитры.
# accents — ещё несколько цветов темы: для карточки в окне и подбора обоев.
PRESETS = {
    "catppuccin-mocha": {
        "name": "Catppuccin Mocha", "hyprpanel": "catppuccin_mocha_vivid",
        "palette": _p("#1e1e2e", "#181825", "#313244", "#45475a", "#cdd6f4", "#bac2de",
                      "#7f849c", "#585b70", "#cba6f7", "#11111b"),
        "accents": ["#cba6f7", "#89b4fa", "#f5c2e7", "#a6e3a1"],
    },
    "nord": {
        "name": "Nord", "hyprpanel": "nord_vivid",
        "palette": _p("#2e3440", "#3b4252", "#434c5e", "#4c566a", "#eceff4", "#d8dee9",
                      "#7b88a1", "#4c566a", "#88c0d0", "#2e3440"),
        "accents": ["#88c0d0", "#81a1c1", "#8fbcbb", "#5e81ac"],
    },
    "gruvbox": {
        "name": "Gruvbox", "hyprpanel": "gruvbox_vivid",
        "palette": _p("#282828", "#1d2021", "#3c3836", "#504945", "#ebdbb2", "#d5c4a1",
                      "#928374", "#665c54", "#fabd2f", "#282828"),
        "accents": ["#fabd2f", "#fe8019", "#b8bb26", "#83a598"],
    },
    "dracula": {
        "name": "Dracula", "hyprpanel": "dracula_vivid",
        "palette": _p("#282a36", "#21222c", "#343746", "#44475a", "#f8f8f2", "#d6d6d0",
                      "#6272a4", "#4d5066", "#bd93f9", "#282a36"),
        "accents": ["#bd93f9", "#ff79c6", "#8be9fd", "#50fa7b"],
    },
    "rose-pine": {
        "name": "Rosé Pine", "hyprpanel": "rose_pine_vivid",
        "palette": _p("#191724", "#1f1d2e", "#26233a", "#403d52", "#e0def4", "#908caa",
                      "#6e6a86", "#524f67", "#ebbcba", "#191724"),
        "accents": ["#ebbcba", "#c4a7e7", "#f6c177", "#9ccfd8"],
    },
    "everforest": {
        "name": "Everforest", "hyprpanel": "everforest_vivid",
        "palette": _p("#2d353b", "#232a2e", "#343f44", "#3d484d", "#d3c6aa", "#9da9a0",
                      "#859289", "#4f585e", "#a7c080", "#2d353b"),
        "accents": ["#a7c080", "#83c092", "#dbbc7f", "#7fbbb3"],
    },
    "tokyo-night": {
        "name": "Tokyo Night", "hyprpanel": "tokyo_night_vivid",
        "palette": _p("#1a1b26", "#16161e", "#24283b", "#292e42", "#c0caf5", "#a9b1d6",
                      "#737aa2", "#3b4261", "#7aa2f7", "#1a1b26"),
        "accents": ["#7aa2f7", "#bb9af7", "#7dcfff", "#9ece6a"],
    },
    "one-dark": {
        "name": "One Dark", "hyprpanel": "one_dark_vivid",
        "palette": _p("#282c34", "#21252b", "#2c313a", "#3e4451", "#dcdfe4", "#abb2bf",
                      "#7f848e", "#4b5263", "#61afef", "#282c34"),
        "accents": ["#61afef", "#c678dd", "#98c379", "#e5c07b"],
    },
}

# Только для карточки в окне: настоящая Monochrome Vivid — это её собственные файлы.
MONOCHROME_PREVIEW = _p("#000000", "#111111", "#1a1a1a", "#333333", "#ffffff", "#cccccc",
                        "#77767b", "#444444", "#ffffff", "#090909")

SPECIAL = {
    MONOCHROME: "Monochrome Vivid",
    WALLPAPER_VIVID: "Под обои — яркая",
    WALLPAPER_TINTED: "Под обои — приглушённая",
}


class ThemeError(wt.ThemeError):
    pass


# ─────────────────────────── цвета ───────────────────────────

def _rgb(color):
    return wt._rgb(color)


def _hex(rgb):
    return "#" + "".join(f"{max(0, min(255, round(c))):02x}" for c in rgb)


def mix(a, b, t):
    """Цвет между a и b: t=0 — a, t=1 — b."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex(x + (y - x) * t for x, y in zip(ra, rb, strict=True))


def _luminance(color):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def normalize(color):
    """«#ABC», «abcdef», «#AbCdEf» → «#abcdef»; другое — ошибка."""
    text = str(color).strip().lower()
    if not text.startswith("#"):
        text = "#" + text
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        text = "#" + "".join(c * 2 for c in text[1:])
    if not wt._HEX.fullmatch(text):
        raise ThemeError(f"не цвет: {color!r} (нужно #rrggbb)")
    return text


MIN_TEXT_CONTRAST = 3.0


def derive_palette(accent, background, text, check=True):
    """Своя тема из трёх цветов: акцент, фон, текст. Остальные роли — смеси фона и
    текста, как у matugen: чем «выше» поверхность, тем ближе к тексту.
    check=False — для уже сохранённых тем: старую тему не прятать молча."""
    accent, background, text = normalize(accent), normalize(background), normalize(text)
    if check and contrast(background, text) < MIN_TEXT_CONTRAST:
        raise ThemeError("текст почти не виден на фоне — выбери цвета контрастнее")
    on_primary = background if contrast(accent, background) >= contrast(accent, text) else text
    return _p(
        background,
        mix(background, text, 0.04),
        mix(background, text, 0.10),
        mix(background, text, 0.16),
        text,
        mix(text, background, 0.22),
        mix(text, background, 0.48),
        mix(text, background, 0.74),
        accent,
        on_primary,
    )


# ─────────────────────────── список тем ───────────────────────────

def _custom_dir():
    return wt.CONFIG_DIR / "themes"


_CUSTOM_ID = re.compile(r"custom-[a-z0-9-]{1,40}")


def custom_themes():
    """{id: {"name", "accent", "background", "text", "palette"}}; битые файлы пропускаются."""
    out = {}
    try:
        files = sorted(_custom_dir().glob("custom-*.json"))
    except OSError:
        return out
    for path in files:
        theme_id = path.stem
        if not _CUSTOM_ID.fullmatch(theme_id):
            continue
        with contextlib.suppress(OSError, ValueError, ThemeError, TypeError, KeyError,
                                 AttributeError):
            data = json.loads(path.read_text(encoding="utf-8"))
            name = str(data["name"]).strip()[:60] or theme_id
            palette = derive_palette(data["accent"], data["background"], data["text"],
                                     check=False)
            out[theme_id] = {"name": name, "accent": palette["primary"],
                             "background": palette["surface_container_lowest"],
                             "text": palette["on_surface"], "palette": palette}
    return out


def _slug(name):
    lat = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                   ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n",
                    "o", "p", "r", "s", "t", "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "",
                    "e", "yu", "ya"], strict=True))
    text = "".join(lat.get(c, c) for c in name.lower())
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:30]
    return text or "theme"


def save_custom(name, accent, background, text, theme_id=None):
    """Сохранить свою тему; возвращает её id. С theme_id — переписать эту тему."""
    name = str(name).strip()[:60]
    if not name:
        raise ThemeError("у темы должно быть имя")
    palette = derive_palette(accent, background, text)
    if theme_id is None:
        base = "custom-" + _slug(name)
        theme_id, n = base, 2
        while (_custom_dir() / f"{theme_id}.json").exists():
            theme_id, n = f"{base}-{n}", n + 1
    if not _CUSTOM_ID.fullmatch(theme_id):
        raise ThemeError(f"неверный id темы: {theme_id}")
    data = {"name": name, "accent": palette["primary"],
            "background": palette["surface_container_lowest"], "text": palette["on_surface"]}
    wt._write(_custom_dir() / f"{theme_id}.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return theme_id


def delete_custom(theme_id):
    if not _CUSTOM_ID.fullmatch(str(theme_id)):
        raise ThemeError(f"это не своя тема: {theme_id}")
    path = _custom_dir() / f"{theme_id}.json"
    if not path.exists():
        raise ThemeError(f"нет такой темы: {theme_id}")
    path.unlink()


def all_themes():
    """Все темы по порядку: {id: {"name", "kind", "palette" | None}}.
    kind: monochrome, wallpaper, preset, custom."""
    out = {MONOCHROME: {"name": SPECIAL[MONOCHROME], "kind": "monochrome", "palette": None}}
    for theme_id, info in PRESETS.items():
        out[theme_id] = {"name": info["name"], "kind": "preset", "palette": info["palette"]}
    for theme_id, info in custom_themes().items():
        out[theme_id] = {"name": info["name"], "kind": "custom", "palette": info["palette"]}
    for theme_id in (WALLPAPER_VIVID, WALLPAPER_TINTED):
        out[theme_id] = {"name": SPECIAL[theme_id], "kind": "wallpaper", "palette": None}
    return out


def theme_name(theme_id):
    info = all_themes().get(theme_id)
    return info["name"] if info else theme_id


def exists(theme_id):
    return theme_id in all_themes()


# ─────────────────────────── состояние ───────────────────────────

def _state_file():
    return wt.CONFIG_DIR / "theme.json"


def default_state():
    """Без theme.json — по старому файлу режима: обновление ничего не меняет."""
    return {"system": MODE_THEME.get(wt.read_mode_file(), MONOCHROME), "targets": {},
            "wallpapers": True}


def read_state():
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state()
    if not isinstance(data, dict):
        return default_state()
    known = all_themes()
    system = data.get("system")
    targets = data.get("targets") if isinstance(data.get("targets"), dict) else {}
    return {
        # Удалённая своя тема не должна ломать оформление: тогда как в теме системы.
        "system": system if isinstance(system, str) and system in known else MONOCHROME,
        "targets": {t: v for t, v in targets.items()
                    if t in TARGETS and isinstance(v, str) and v in known},
        "wallpapers": data.get("wallpapers", True) is not False,
    }


def write_state(state):
    clean = {"system": state["system"],
             "targets": {t: state["targets"][t] for t in TARGETS if t in state["targets"]},
             "wallpapers": bool(state.get("wallpapers", True))}
    wt._write(_state_file(), json.dumps(clean, ensure_ascii=False, indent=2) + "\n")
    # Старый файл режима — для тех, кто читает только его (и для отката на прошлую версию).
    wt._write(wt.MODE_FILE, mode_of(clean) + "\n")


def resolve(state, target):
    return state["targets"].get(target) or state["system"]


def mode_of(state):
    """Слово для `status` и старых клиентов: off, vivid, tinted или theme."""
    system = state["system"]
    if system == MONOCHROME:
        return "off"
    return WALLPAPER_MODE.get(system, "theme")


def wallpaper_modes_in_use(state):
    """Режимы matugen, нужные хоть одной программе, — их палитры греть заранее."""
    return sorted({WALLPAPER_MODE[resolve(state, t)] for t in TARGETS
                   if resolve(state, t) in WALLPAPER_MODE})


def fixed_palette(theme_id):
    """Палитра темы, которой не нужны обои; None — у Monochrome."""
    if theme_id == MONOCHROME:
        return None
    if theme_id in PRESETS:
        return dict(PRESETS[theme_id]["palette"])
    custom = custom_themes().get(theme_id)
    if custom:
        return dict(custom["palette"])
    raise ThemeError(f"нет такой темы: {theme_id}")


# ─────────────────────────── панель ───────────────────────────

HYPRPANEL_THEMES = Path("/usr/share/hyprpanel/themes")
# Шаблон для тем без готового файла панели: в нём одни серые, поэтому каждый цвет
# однозначно переводится в смесь фона и текста палитры.
PANEL_TEMPLATE = "monochrome_vivid"


def _load_panel_theme(name):
    path = HYPRPANEL_THEMES / f"{name}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ThemeError(f"нет темы панели {path}") from exc
    if not isinstance(data, dict):
        raise ThemeError(f"тема панели {path} — не словарь")
    # Только цвета: стиль кнопок и прочие настройки панели — выбор пользователя.
    return {k: v for k, v in data.items() if k.startswith("theme.")
            and isinstance(v, str) and wt._HEX.fullmatch(v.lower())}


def panel_template_keys():
    """Ключи, которые меняет любая тема панели (для сохранения исходных значений)."""
    return set(_load_panel_theme(PANEL_TEMPLATE))


def panel_from_palette(palette):
    """Цвета панели из палитры по серому шаблону: белый — акцент, почти чёрный текст
    на акценте — on_primary, остальные серые — смесь фона и текста той же яркости."""
    out = {}
    for key, value in _load_panel_theme(PANEL_TEMPLATE).items():
        r, g, b = _rgb(value.lower())
        if not (r == g == b or max(r, g, b) - min(r, g, b) <= 8):
            out[key] = value  # цветные пятна шаблона (индикатор записи и т.п.)
            continue
        level = (r + g + b) / 3 / 255
        if level >= 0.99:
            out[key] = palette["primary"]
        elif value.lower() == "#090909":
            out[key] = palette["on_primary"]
        else:
            out[key] = mix(palette["surface_container_lowest"], palette["on_surface"], level)
    return out


def panel_colors(theme_id, palette):
    """Ключи theme.* для панели: готовый файл темы или построенные из палитры."""
    name = PRESETS.get(theme_id, {}).get("hyprpanel")
    if name:
        with contextlib.suppress(ThemeError):
            return _load_panel_theme(name)
    return panel_from_palette(palette)


# ─────────────────────────── окно настроек ───────────────────────────

def _rgba(color, alpha):
    r, g, b = _rgb(color)
    return f"rgba({r}, {g}, {b}, {alpha})"


def render_settings(p):
    """CSS для окна «Настройки» (settings-hub): его переменные --sh-*. Только для
    тёмного вида — все темы тёмные; светлый вид окна остаётся своим."""
    head = "/* wallpaper-theme: генерируется, не править */\n"
    if p is None:
        return head
    values = {
        "bg": p["surface_container_lowest"],
        "sidebar": p["surface"],
        "border": p["outline_variant"],
        "card": p["surface_container"],
        "card-border": mix(p["surface_container"], p["outline_variant"], 0.6),
        "sep": mix(p["surface_container"], p["outline_variant"], 0.7),
        "fg": p["on_surface"],
        "fg-dim": mix(p["on_surface_variant"], p["outline"], 0.5),
        "accent": p["primary"],
        "accent-fg": p["on_primary"],
        "field": p["surface"],
        "field-border": p["outline_variant"],
        "button": p["surface_container_high"],
        "button-border": mix(p["surface_container_high"], p["outline_variant"], 0.6),
        "switch-off": p["surface_container_high"],
        "trough": p["surface_container_high"],
        "focus": _rgba(p["primary"], 0.6),
        "highlight": _rgba(p["primary"], 0.26),
        "selection": _rgba(p["primary"], 0.42),
        "tooltip-bg": p["surface_container_high"],
        "tooltip-fg": p["on_surface"],
    }
    body = "".join(f"    --sh-{k}: {v};\n" for k, v in values.items())
    return head + ("@media (prefers-color-scheme: dark) {\n  window, tooltip, popover {\n"
                   + body + "  }\n}\n")


# ─────────────────────────── обои тем ───────────────────────────

def _assign_file():
    return wt.CONFIG_DIR / "theme-wallpapers.json"


def theme_wall_dir(theme_id):
    """Скачанные обои темы: подпапка библиотеки (пикер и «все обои» её не видят)."""
    return wt.WALLPAPER_DIR / "themes" / theme_id


def read_assignments():
    try:
        data = json.loads(_assign_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: [str(p) for p in v if isinstance(p, str)] for k, v in data.items()
            if isinstance(v, list)}


def write_assignments(data):
    clean = {k: sorted(set(v)) for k, v in sorted(data.items()) if v}
    wt._write(_assign_file(), json.dumps(clean, ensure_ascii=False, indent=2) + "\n")


def theme_images(theme_id):
    """Обои темы: её папка + отмеченные картинки библиотеки (только существующие)."""
    out = []
    folder = theme_wall_dir(theme_id)
    with contextlib.suppress(OSError):
        out += sorted(str(p) for p in folder.iterdir()
                      if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    for path in read_assignments().get(theme_id, []):
        if Path(path).is_file() and path not in out:
            out.append(path)
    return out


def set_assigned(theme_id, path, on):
    if not exists(theme_id):
        raise ThemeError(f"нет такой темы: {theme_id}")
    path = str(Path(path).resolve())
    data = read_assignments()
    current = set(data.get(theme_id, []))
    if on:
        current.add(path)
    else:
        current.discard(path)
    data[theme_id] = sorted(current)
    write_assignments(data)


def pool_file():
    return wt.WALLPAPER_STATE / "pool.list"


def write_pool(state):
    """Из каких обоев wallpaper.sh берёт случайные и «следующие»: обои темы системы.
    Нет обоев у темы или выключено «менять обои» — файла нет, берётся вся библиотека."""
    images = theme_images(state["system"]) if state.get("wallpapers", True) else []
    path = pool_file()
    if images:
        text = "\n".join(images) + "\n"
        with contextlib.suppress(OSError):
            if path.read_text(encoding="utf-8") == text:
                return images
        wt._write(path, text)
    else:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
    return images


def _distance(a, b):
    """Разница цветов «на глаз» (redmean) — для подбора хватает."""
    (r1, g1, b1), (r2, g2, b2) = _rgb(a), _rgb(b)
    rm = (r1 + r2) / 2
    dr, dg, db = r1 - r2, g1 - g2, b1 - b2
    return ((2 + rm / 256) * dr * dr + 4 * dg * dg + (2 + (255 - rm) / 256) * db * db) ** 0.5


def _hsl(color):
    r, g, b = (c / 255 for c in _rgb(color))
    hi, lo = max(r, g, b), min(r, g, b)
    light = (hi + lo) / 2
    if hi == lo:
        return 0.0, light
    d = hi - lo
    return d / (1 - abs(2 * light - 1)), light


def colourful(image_colors):
    """Только цветные участки: тёмный фон есть у всех тем и ничего не различает."""
    out = []
    for share, color in image_colors:
        sat, light = _hsl(color)
        if sat >= 0.25 and 0.12 <= light <= 0.92:
            out.append((share, color))
    return out


def match_score(image_colors, theme_id):
    """Насколько цветные участки картинки (список (доля, #цвет)) близки к акцентам
    темы; меньше — ближе. Нет цветных участков — бесконечность."""
    colours = colourful(image_colors)
    total = sum(share for share, _ in colours)
    if not total:
        return float("inf")
    info = PRESETS[theme_id]
    targets = [info["palette"]["primary"], *info["accents"]]
    return sum(share * min(_distance(c, t) for t in targets) for share, c in colours) / total


def image_colors(image, n=8):
    """Главные цвета картинки: [(доля, #цвет)] — по уменьшенной копии."""
    result = wt._run("magick", str(image), "-resize", "64x64!", "-colors", str(n),
                     "-format", "%c", "histogram:info:")
    pairs = []
    for line in result.stdout.splitlines():
        m = re.match(r"\s*(\d+):.*?(#[0-9A-Fa-f]{6})", line)
        if m:
            pairs.append((int(m[1]), m[2].lower()))
    total = sum(c for c, _ in pairs) or 1
    return [(c / total, color) for c, color in pairs]


COLORLESS_IMAGE = 0.06
COLOURFUL_SHARE = 0.12  # меньше цветного — картинка «ничья»
MATCH_LIMIT = 150.0


def suggest_assignments(images=None):
    """Разложить цветные картинки библиотеки по темам по цвету. Серые и далёкие от
    всех тем никуда не попадают. Monochrome сам ничего не получает: это обычный вид,
    и без отметок руками у него вся библиотека (иначе случайные обои сузились бы
    до нескольких серых картинок)."""
    images = wt.library_images() if images is None else images
    out = {}
    for image in images:
        sat = wt.saturation(image)
        if sat is not None and sat < COLORLESS_IMAGE:
            continue
        colors = image_colors(image, 12)
        if sum(share for share, _ in colourful(colors)) < COLOURFUL_SHARE:
            continue
        best = min(PRESETS, key=lambda t: match_score(colors, t))
        if match_score(colors, best) <= MATCH_LIMIT:
            out.setdefault(best, []).append(str(Path(image).resolve()))
    return out
