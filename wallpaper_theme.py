"""
Интерфейс под цвет обоев — включается и выключается.

Режимы:
  off     — всё как в теме Monochrome Vivid, ничего не подмешивается
  vivid   — яркие цвета из обоев (matugen, схема vibrant)
  tinted  — чёрно-белое с лёгким оттенком обоев (matugen, схема neutral)

Главный принцип: свои файлы темы не переписываются. В конец каждого конфига один
раз (`integrate`) добавляется подключение сгенерированного файла из
~/.local/state/wallpaper-theme/. В режиме off эти файлы пустые, поэтому выключение
возвращает всё ровно как было, а удаление строк подключения — как до установки.

Что перекрашивается и откуда берётся цвет:
  панель HyprPanel   — её собственный режим matugen (theme.matugen в config.json)
  рамки окон         — hyprland.conf ← source сгенерированного файла; сразу через hyprctl
  rofi               — все темы ← @import сгенерированного файла; при следующем открытии
  kitty              — kitty.conf ← include; сразу через SIGUSR1
  GTK-программы      — блок между метками в gtk.css; при следующем запуске программы
  экран блокировки   — hyprlock.conf ← source после colors.conf; по обоям блокировки
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path

MODES = ("off", "vivid", "tinted")
SCHEME = {"vivid": "vibrant", "tinted": "neutral"}

HOME = Path.home()
CONFIG_DIR = HOME / ".config" / "wallpaper-theme"
MODE_FILE = CONFIG_DIR / "mode"
# Не ~/.cache: на эти файлы ссылаются конфиги, а кэш по определению можно стереть —
# Hyprland на отсутствующий source отвечает ошибкой при каждом входе.
OUT_DIR = HOME / ".local" / "state" / "wallpaper-theme"


def _panel_original():
    return OUT_DIR / "hyprpanel-original.json"


def _lock_file():
    return OUT_DIR / ".lock"
WALLPAPER_STATE = HOME / ".local" / "state" / "hypr-wallpaper"
WALLPAPER_DIR = HOME / ".config" / "hypr" / "wallpapers"

HYPRLAND_CONF = HOME / ".config" / "hypr" / "hyprland.conf"
# Есть он — Hyprland читает Lua-конфиг (с 0.57 только так), а не hyprland.conf
HYPRLAND_LUA = HOME / ".config" / "hypr" / "hyprland.lua"
HYPRLOCK_CONF = HOME / ".config" / "hypr" / "hyprlock.conf"
HYPRLOCK_COLORS = HOME / ".config" / "hypr" / "colors.conf"
KITTY_CONF = HOME / ".config" / "kitty" / "kitty.conf"
HYPRPANEL_CONF = HOME / ".config" / "hyprpanel" / "config.json"
RAMA_THEME = HOME / ".config" / "rama" / "theme.json"  # цвета оболочки «Рама» (Quickshell)
WALLPAPER_SH = HOME / ".config" / "hypr" / "scripts" / "wallpaper.sh"
GTK_CSS = (HOME / ".config" / "gtk-3.0" / "gtk.css", HOME / ".config" / "gtk-4.0" / "gtk.css")
ROFI_THEMES = (
    HOME / ".config" / "rofi" / "config.rasi",
    HOME / ".config" / "rofi" / "wallpaper.rasi",
    HOME / ".local" / "share" / "rofi-launcher" / "themes" / "hub.rasi",
    HOME / ".local" / "share" / "rofi-launcher" / "themes" / "grid.rasi",
    HOME / ".local" / "share" / "rofi-launcher" / "themes" / "monochrome.rasi",
)

MARK = "wallpaper-theme"
GTK_START = "/* wallpaper-theme:start — генерируется, не править */"
GTK_END = "/* wallpaper-theme:end */"

# Роли палитры, которые нужны рендерам. Всё из тёмного варианта схемы.
ROLES = (
    "primary", "on_primary", "surface", "surface_container_lowest",
    "surface_container", "surface_container_high", "on_surface",
    "on_surface_variant", "outline", "outline_variant",
)


class ThemeError(RuntimeError):
    """Что-то, о чём нужно сказать пользователю, а не упасть молча."""


# Цвета попадают в Lua-конфиг Hyprland (код внутри композитора), в hyprctl eval,
# CSS и конфиги — только «#rrggbb», ничего другого.
_HEX = re.compile(r"#[0-9a-f]{6}")


def _valid_palette(palette):
    return isinstance(palette, dict) and all(
        isinstance(palette.get(role), str) and _HEX.fullmatch(palette[role]) for role in ROLES)


# ─────────────────────────── палитра ───────────────────────────

def parse_matugen(output):
    """JSON от `matugen --json hex` → {роль: "#rrggbb"} тёмной схемы."""
    data = json.loads(output)
    colors = data["colors"]
    palette = {}
    for role in ROLES:
        value = colors[role]
        if isinstance(value, dict):
            value = value.get("dark") or value.get("default")
        if isinstance(value, dict):
            value = value["color"]
        palette[role] = str(value).lower()
    if not _valid_palette(palette):
        raise ThemeError("matugen вернул цвет не в виде #rrggbb")
    return palette


# Что matugen отдаёт, когда в картинке нет цвета: встроенный голубой. Проверено на
# библиотеке обоев 17.09.2026 — у 12 из 36 почти серых картинок primary ровно такой.
MATUGEN_FALLBACK_PRIMARY = "#adc6ff"
COLORLESS_SATURATION = 0.03


# Ни один внешний вызов не может висеть бесконечно: на пути блокировки экрана
# зависший matugen означал бы «экран не блокируется».
TOOL_TIMEOUT = 30


def _matugen(image, scheme):
    """`--source-color-index 0`: без него matugen 4.2 на картинке с несколькими
    главными цветами спрашивает пользователя в терминале, а из скрипта падает."""
    try:
        result = subprocess.run(
            ["matugen", "image", str(image), "-t", f"scheme-{scheme}", "-m", "dark",
             "--json", "hex", "--dry-run", "--source-color-index", "0", "-q"],
            capture_output=True, text=True, check=False, timeout=TOOL_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ThemeError(f"matugen думал дольше {TOOL_TIMEOUT} с") from exc
    if result.returncode != 0 or not result.stdout.strip():
        raise ThemeError(f"matugen не смог разобрать картинку: {result.stderr.strip()[:200]}")
    return parse_matugen(result.stdout)


def saturation(image):
    """Средняя насыщенность картинки 0..1 (уменьшенная копия, это быстро)."""
    try:
        result = subprocess.run(
            ["magick", str(image), "-resize", "96x96!", "-colorspace", "HSL",
             "-channel", "G", "-separate", "+channel", "-format", "%[fx:mean]", "info:"],
            capture_output=True, text=True, check=False, timeout=TOOL_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return None
    try:
        return max(0.0, float(result.stdout.strip()))
    except ValueError:
        return None  # не смогли измерить


def is_colorless(vibrant_primary, image_saturation):
    """Серые обои: matugen не нашёл цвета (вернул свой голубой), и картинка правда
    почти без цвета. Одного признака мало: у голубых картинок бывает похожий
    primary, а у почти серой картинки с цветным пятном matugen находит настоящий."""
    return (vibrant_primary.lower() == MATUGEN_FALLBACK_PRIMARY
            and image_saturation < COLORLESS_SATURATION)


# Меняется, когда меняется состав палитры или способ её расчёта: старые записи
# кэша тогда просто не находятся и пересчитываются.
CACHE_VERSION = 2


def _cache_path(image, mode):
    stat = Path(image).stat()
    key = hashlib.sha1(
        f"v{CACHE_VERSION}|{Path(image).resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{mode}".encode())
    return OUT_DIR / "palettes" / f"{key.hexdigest()}.json"


def palette_from_image(image, mode):
    """Палитра по картинке, с кэшем: большие обои считаются до 6–9 секунд, а
    перед блокировкой экрана ждать нельзя. У серых обоев — монохромная схема:
    иначе интерфейс окрасился бы в голубой, которого на картинке нет."""
    if mode not in SCHEME:
        raise ThemeError(f"нет палитры для режима {mode}")
    if not image or not Path(image).is_file():
        raise ThemeError(f"нет картинки обоев: {image}")
    cache = _cache_path(image, mode)
    with contextlib.suppress(OSError, ValueError):
        cached = json.loads(cache.read_text(encoding="utf-8"))
        if _valid_palette(cached):  # испорченный кэш — посчитать заново
            return cached
    vibrant = _matugen(image, "vibrant")
    # Насыщенность меряем, только когда matugen вернул свой голубой: это лишняя
    # секунда на каждую картинку, а у цветных обоев ответ и так ясен.
    measured = True
    colorless = False
    if vibrant["primary"].lower() == MATUGEN_FALLBACK_PRIMARY:
        value = saturation(image)
        measured = value is not None
        colorless = measured and is_colorless(vibrant["primary"], value)
    if colorless:
        palette = _matugen(image, "monochrome")
        palette["_colorless"] = True
    elif SCHEME[mode] == "vibrant":
        palette = vibrant
    else:
        palette = _matugen(image, SCHEME[mode])
    # Не смогли измерить — не запоминаем: иначе ошибочный голубой застрял бы в кэше.
    if measured:
        with contextlib.suppress(OSError):
            _write(cache, json.dumps(palette))
    return palette


def is_cached(image, mode):
    with contextlib.suppress(OSError):
        return _cache_path(image, mode).is_file()
    return False


def library_images():
    """Картинки из библиотеки обоев; нет папки — пустой список."""
    try:
        entries = list(WALLPAPER_DIR.iterdir())
    except OSError:
        return []
    return sorted(p for p in entries if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))


def warm_cache(images, mode, still_wanted=lambda: True):
    """Заранее посчитать палитры. Ошибки отдельных картинок пропускаются: это
    подготовка, а не применение. `still_wanted` проверяется перед каждой картинкой —
    переключили режим, и прогрев под старый режим прекращается."""
    done = 0
    for image in images:
        if not still_wanted():
            break
        if is_cached(image, mode):
            done += 1
            continue
        with contextlib.suppress(ThemeError, OSError, ValueError, KeyError):
            palette_from_image(image, mode)
            done += 1
    return done


def warm(mode=None):
    """Прогрев одним экземпляром: второй запуск ждёт первый, а затем почти ничего
    не делает — всё уже в кэше. Так быстрые переключения режима не запускают
    несколько matugen на 2 ядрах сразу."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_DIR / ".warm-lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        modes = [mode] if mode else th.wallpaper_modes_in_use(th.read_state())
        done = 0
        for m in modes:
            done += warm_cache(
                library_images(), m,
                still_wanted=lambda m=m: m in th.wallpaper_modes_in_use(th.read_state()))
        return done


def _rgb(hex_color):
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


# ─────────────────────────── рендеры ───────────────────────────
# Каждый получает палитру или None (режим off) и возвращает текст файла.
# Для off файл пустой, но существует: подключение пустого файла ничего не меняет,
# а подключение отсутствующего у некоторых программ — ошибка.

def render_hyprland(p):
    head = "# wallpaper-theme: генерируется, не править\n"
    if p is None:
        return head
    active = p["primary"].lstrip("#")
    inactive = p["outline_variant"].lstrip("#")
    return head + (
        "general {\n"
        f"    col.active_border = rgba({active}ff)\n"
        f"    col.inactive_border = rgba({inactive}ff)\n"
        "}\n"
    )


def render_hyprland_lua(p):
    """То же для Lua-конфига; hyprland.lua подключает его через pcall(dofile, …)."""
    head = "-- wallpaper-theme: генерируется, не править\n"
    if p is None:
        return head
    return head + _hyprland_lua_call(p) + "\n"


def _hyprland_lua_call(p):
    active = p["primary"].lstrip("#")
    inactive = p["outline_variant"].lstrip("#")
    return ("hl.config({ general = { col = { "
            f'active_border = "rgba({active}ff)", inactive_border = "rgba({inactive}ff)" }} }} }})')


def render_kitty(p):
    head = "# wallpaper-theme: генерируется, не править\n"
    if p is None:
        return head
    # Только фон, текст, курсор и выделение. 16 цветов терминала не трогаем:
    # программы рассчитывают на привычные красный/зелёный, и читаемость важнее.
    return head + (
        f"background {p['surface_container_lowest']}\n"
        f"foreground {p['on_surface']}\n"
        f"cursor {p['primary']}\n"
        f"cursor_text_color {p['on_primary']}\n"
        f"selection_background {p['primary']}\n"
        f"selection_foreground {p['on_primary']}\n"
    )


def render_rofi(p):
    head = "/* wallpaper-theme: генерируется, не править */\n"
    if p is None:
        return head
    # У тем rofi две схемы имён переменных; задаём обе, лишние ни на что не влияют.
    return head + "* {\n" + "".join(f"    {k}: {v};\n" for k, v in (
        ("bg", p["surface_container_lowest"]),
        ("bg-element", p["surface_container_high"]),
        ("fg", p["on_surface"]),
        ("fg-alt", p["outline"]),
        ("accent", p["primary"]),
        ("accent-text", p["on_primary"]),
        ("bg-base", p["surface_container_lowest"]),
        ("bg-elevated", p["surface_container_high"]),
        ("bg-selected", p["primary"]),
        ("fg-primary", p["on_surface"]),
        ("fg-secondary", p["outline"]),
        ("border-color", p["outline_variant"]),
    )) + "}\n"


# Имя цвета GTK → роль палитры. Имена, которых нет в таблице, не трогаются.
GTK_ROLES = {
    "window_bg_color": "surface_container_lowest",
    "dialog_bg_color": "surface_container_lowest",
    "view_bg_color": "surface",
    "headerbar_bg_color": "surface",
    "sidebar_bg_color": "surface",
    "popover_bg_color": "surface",
    "card_bg_color": "surface_container_high",
    "thumbnail_bg_color": "surface_container_high",
    "shade_color": "outline_variant",
    "scrollbar_outline_color": "outline_variant",
    "window_fg_color": "on_surface",
    "headerbar_fg_color": "on_surface",
    "card_fg_color": "on_surface",
    "dialog_fg_color": "on_surface",
    "popover_fg_color": "on_surface",
    "view_fg_color": "on_surface_variant",
    "sidebar_fg_color": "on_surface_variant",
    "accent_bg_color": "primary",
    "accent_color": "primary",
    "accent_fg_color": "on_primary",
    "theme_bg_color": "surface_container_lowest",
    "theme_fg_color": "on_surface",
    "theme_base_color": "surface",
    "theme_text_color": "on_surface_variant",
    "theme_selected_bg_color": "primary",
    "theme_selected_fg_color": "on_primary",
    "theme_view_bg_color": "surface",
    "borders": "outline_variant",
    "unfocused_borders": "outline_variant",
    "tooltip_bg_color": "surface_container_lowest",
    "tooltip_fg_color": "on_surface",
    "content_view_bg": "surface",
}


def render_gtk_block(p):
    lines = [GTK_START]
    if p is not None:
        lines += [f"@define-color {name} {p[role]};" for name, role in GTK_ROLES.items()]
    lines.append(GTK_END)
    return "\n".join(lines)


def replace_gtk_block(css_text, p):
    """Вписать блок между метками; если меток нет — дописать в конец.

    В конец, а не в начало: в CSS GTK побеждает последнее определение цвета."""
    block = render_gtk_block(p)
    pattern = re.compile(re.escape(GTK_START) + r".*?" + re.escape(GTK_END), re.S)
    if pattern.search(css_text):
        return pattern.sub(lambda _m: block, css_text, count=1)
    sep = "" if css_text.endswith("\n") else "\n"
    return css_text + sep + "\n" + block + "\n"


def strip_gtk_block(css_text):
    pattern = re.compile(r"\n?\n?" + re.escape(GTK_START) + r".*?" + re.escape(GTK_END) + r"\n?", re.S)
    return pattern.sub("\n", css_text).rstrip("\n") + "\n"


_HYPRLOCK_VAR = re.compile(
    r"^\$(?P<name>c_\w+)\s*=\s*rgba\(\s*[\d.]+\s*,\s*[\d.]+\s*,\s*[\d.]+\s*,\s*(?P<alpha>[\d.]+)\s*\)",
    re.M,
)


def _hyprlock_role(name):
    if "ring" in name or "border" in name:
        return "primary"
    if "black" in name:
        return "surface_container_lowest"
    if "panel" in name:
        return "surface_container"
    if "white" in name:
        return "on_surface"
    if "grey" in name or "gray" in name:
        return "on_surface_variant"
    return None


def render_hyprlock(p, colors_conf_text):
    """Переопределения переменных из colors.conf: цвет из палитры, прозрачность
    своя. Так уровни «обычное / caps lock / ошибка» у колец остаются различимыми —
    они и задуманы яркостью, а не оттенком."""
    head = "# wallpaper-theme: генерируется, не править\n"
    if p is None:
        return head
    out = [head]
    for m in _HYPRLOCK_VAR.finditer(colors_conf_text):
        role = _hyprlock_role(m.group("name"))
        if role is None:
            continue
        r, g, b = _rgb(p[role])
        out.append(f"${m.group('name')} = rgba({r}, {g}, {b}, {m.group('alpha')})\n")
    return "".join(out)


PANEL_KEYS = (
    "theme.matugen", "theme.matugen_settings.scheme_type",
    "theme.matugen_settings.mode", "wallpaper.image",
)
_ABSENT = {"__wallpaper_theme_absent__": True}
# Панель подставляет путь в команду оболочки в двойных кавычках — такие символы
# в имени файла выполнились бы как команда.
_UNSAFE_PATH = re.compile(r'["$`\\]')


def panel_originals(config):
    """Значения ключей панели до первого включения — чтобы выключение вернуло их."""
    return {k: config.get(k, _ABSENT) for k in PANEL_KEYS}


def set_hyprpanel(config, mode, image, originals=None, scheme=None):
    """Режим matugen у панели. Её собственные цвета не трогаются: панель сама
    подменяет их при отрисовке. Выключение возвращает ключи, как были до включения."""
    config = dict(config)
    if mode == "off":
        if not originals:
            # Нечего возвращать — значит, мы ключи панели не трогали. Даже если в
            # панели сам пользователь включил matugen, это его настройка.
            return config
        for key, value in originals.items():
            if value == _ABSENT:
                config.pop(key, None)
            else:
                config[key] = value
        return config
    config["theme.matugen"] = True
    config["theme.matugen_settings.scheme_type"] = scheme or SCHEME[mode]
    config["theme.matugen_settings.mode"] = "dark"
    config["wallpaper.image"] = str(image)
    return config


# ─────────────────────────── подключения ───────────────────────────

def hook_line(kind, out_dir=None):
    """Строка подключения для файла вида kind. Абсолютный путь: `~` понимают не все."""
    out_dir = out_dir or OUT_DIR
    path = {
        "hyprland": out_dir / "hyprland.conf",
        "hyprlock": out_dir / "hyprlock.conf",
        "kitty": out_dir / "kitty.conf",
        "rofi": out_dir / "rofi.rasi",
    }[kind]
    return {
        "hyprland": f"source = {path}  # {MARK}",
        "hyprlock": f"source = {path}  # {MARK}",
        # kitty понимает комментарии только на отдельной строке: «# …» после пути
        # стал бы частью пути. Метка и так есть в самом пути (…/wallpaper-theme/…).
        "kitty": f"include {path}",
        "rofi": f'@import "{path}" /* {MARK} */',
    }[kind]


def add_hook(text, line, after=None):
    """Добавить строку подключения, если её ещё нет. `after` — регулярка строки,
    сразу после которой ставить (для hyprlock: после подключения colors.conf, до
    первого использования переменных); без неё — в конец."""
    if MARK in text and line in text:
        return text
    if after is not None:
        match = re.search(after, text, re.M)
        if match is None:
            raise ThemeError(f"не нашёл, куда вставить: {after}")
        end = text.find("\n", match.end())
        end = len(text) if end == -1 else end
        return text[:end] + "\n" + line + text[end:]
    sep = "" if text.endswith("\n") or not text else "\n"
    return text + sep + line + "\n"


_HOOK_LINE = re.compile(
    r"^\s*(source\s*=|include\s|@import\s).*/" + re.escape(MARK) + r"/", re.M)


def remove_hook(text):
    """Убрать только строки подключения (source/include/@import на наш каталог).
    Свои строки пользователя, где просто упоминается wallpaper-theme (например,
    bind на `wallpaper-theme mode vivid`), не трогаются."""
    return "".join(line for line in text.splitlines(keepends=True) if not _HOOK_LINE.match(line))


# ─────────────────────────── действия с системой ───────────────────────────

def read_mode_file():
    """Старый файл режима: off, vivid или tinted (theme.json главнее, см. themes)."""
    try:
        mode = MODE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "off"
    return mode if mode in MODES else "off"


def read_mode():
    """off, vivid, tinted — тема системы из старых режимов; theme — любая другая."""
    return th.mode_of(th.read_state())


def _write(path, text):
    """Атомарно и с теми же правами, что были у файла (в config.json панели лежит
    ключ погоды — расширять доступ к нему нельзя)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".wt-tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _edit(path, change):
    """Применить change к файлу. True — если файл действительно изменился."""
    if not path.is_file():
        return False
    old = path.read_text(encoding="utf-8")
    new = change(old)
    if new == old:
        return False
    _write(path, new)
    return True


def ensure_files():
    """Подключаемые файлы должны существовать всегда, в любом режиме."""
    empty = {
        "hyprland.conf": render_hyprland(None),
        "hyprland.lua": render_hyprland_lua(None),
        "hyprlock.conf": render_hyprlock(None, ""),
        "kitty.conf": render_kitty(None),
        "rofi.rasi": render_rofi(None),
        "settings-hub.css": th.render_settings(None),
    }
    for name, text in empty.items():
        if not (OUT_DIR / name).exists():
            _write(OUT_DIR / name, text)


def _rehook(text, line, after=None):
    """Убрать старые подключения (например, на прежний каталог) и поставить текущее."""
    return add_hook(remove_hook(text), line, after=after)


def integrate():
    """Один раз: подключить сгенерированные файлы. Повторный вызов ничего не ломает."""
    ensure_files()
    done = []
    if _edit(HYPRLAND_CONF, lambda t: _rehook(t, hook_line("hyprland"))):
        done.append(str(HYPRLAND_CONF))
    if _edit(HYPRLOCK_CONF, lambda t: _rehook(
            t, hook_line("hyprlock"), after=r"^source\s*=.*colors\.conf.*$")):
        done.append(str(HYPRLOCK_CONF))
    if _edit(KITTY_CONF, lambda t: _rehook(t, hook_line("kitty"))):
        done.append(str(KITTY_CONF))
    for rasi in ROFI_THEMES:
        if _edit(rasi, lambda t: _rehook(t, hook_line("rofi"))):
            done.append(str(rasi))
    for css in GTK_CSS:
        if _edit(css, lambda t: replace_gtk_block(t, None) if GTK_START not in t else t):
            done.append(str(css))
    return done


def unintegrate():
    """Убрать все строки подключения и блоки GTK. Сгенерированные файлы остаются
    в ~/.local/state/wallpaper-theme, но уже ни на что не влияют."""
    for path in (HYPRLAND_CONF, HYPRLOCK_CONF, KITTY_CONF, *ROFI_THEMES):
        _edit(path, remove_hook)
    for css in GTK_CSS:
        _edit(css, strip_gtk_block)


def current_image(target):
    try:
        return Path((WALLPAPER_STATE / f"{target}.path").read_text(encoding="utf-8").strip())
    except OSError:
        return None


def _run(*cmd):
    return subprocess.run(list(cmd), capture_output=True, text=True, check=False)


def _kitty_pids():
    out = _run("pgrep", "-x", "kitty").stdout.split()
    return [int(pid) for pid in out if pid.isdigit()]


def notify(text):
    _run("notify-send", "-a", "Интерфейс под обои", "Интерфейс под обои", text)


class Busy(ThemeError):
    """Другой пересчёт не отпустил блокировку вовремя."""


@contextlib.contextmanager
def _locked(wait=120.0):
    """Один пересчёт за раз: иначе быстрые SUPER+W или выключение посреди пересчёта
    оставляли бы цвета не той картинки, а то и включённую панель после off.
    Ждём не дольше `wait` секунд."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    with open(_lock_file(), "w") as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy("занято другим пересчётом") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def refresh(target="all", mode=None, wait=120.0):
    """Пересчитать после смены обоев или темы. target: desktop, lock или all.
    Тема читается под блокировкой. Пишется только то, что изменилось, и только
    изменившееся применяется сразу: смена обоев при готовой теме ничего не трогает.
    Возвращает список проблем; при ошибке у программы остаются прошлые цвета."""
    with _locked(wait):
        state = th.read_state()
        if mode is not None:  # старый вызов «как будто режим такой»
            state = dict(state, system=th.MODE_THEME[mode])
        return _refresh_locked(target, state)


def _write_if_changed(path, text):
    with contextlib.suppress(OSError):
        if path.read_text(encoding="utf-8") == text:
            return False
    _write(path, text)
    return True


def _palette_for(theme_id, image, cache):
    """Палитра темы; для тем «под обои» — по картинке. Одна тема — один расчёт."""
    if theme_id not in cache:
        if theme_id in th.WALLPAPER_MODE:
            cache[theme_id] = palette_from_image(image, th.WALLPAPER_MODE[theme_id])
        else:
            cache[theme_id] = th.fixed_palette(theme_id)
    return cache[theme_id]


# Программы рабочего стола (всё, кроме блокировки) — по обоям рабочего стола.
DESKTOP_TARGETS = ("borders", "kitty", "rofi", "gtk", "settings", "panel", "rama")


def _refresh_locked(scope, state):
    problems = []
    ensure_files()
    changed = {}

    if scope in ("desktop", "all"):
        image = current_image("desktop")
        cache = {}
        for target in DESKTOP_TARGETS:
            theme_id = th.resolve(state, target)
            try:
                palette = _palette_for(theme_id, image, cache)
                if _render_target(target, theme_id, palette, image, problems):
                    changed[target] = palette
            except (ThemeError, OSError, ValueError, KeyError) as exc:
                problems.append(f"{th.TARGET_NAMES[target]}: {exc}")
        _apply_live(changed)

    if scope in ("lock", "all"):
        image = current_image("lock")
        theme_id = th.resolve(state, "lock")
        wall_mode = th.WALLPAPER_MODE.get(theme_id)
        if (scope == "lock" and wall_mode and image and Path(image).is_file()
                and not is_cached(image, wall_mode)):
            # Новая картинка без готовой палитры: пересчёт перед блокировкой может
            # не уложиться в отведённые 1,5 с. Прогрев досчитает её к следующему разу.
            _warm_in_background()
        try:
            palette = _palette_for(theme_id, image, {})
            colors = HYPRLOCK_COLORS.read_text(encoding="utf-8") if HYPRLOCK_COLORS.is_file() else ""
            _write_if_changed(OUT_DIR / "hyprlock.conf", render_hyprlock(palette, colors))
        except (ThemeError, OSError, ValueError, KeyError) as exc:
            problems.append(f"{th.TARGET_NAMES['lock']}: {exc}")
    return problems


def _render_target(target, theme_id, palette, image, problems):
    """Записать файлы одной программы. True — если что-то изменилось."""
    if target == "borders":
        # Оба формата: переезд на Lua — один mv, и подключённый файл должен
        # уже лежать на месте, что бы ни читал Hyprland
        a = _write_if_changed(OUT_DIR / "hyprland.conf", render_hyprland(palette))
        b = _write_if_changed(OUT_DIR / "hyprland.lua", render_hyprland_lua(palette))
        return a or b
    if target == "kitty":
        return _write_if_changed(OUT_DIR / "kitty.conf", render_kitty(palette))
    if target == "rofi":
        return _write_if_changed(OUT_DIR / "rofi.rasi", render_rofi(palette))
    if target == "settings":
        return _write_if_changed(OUT_DIR / "settings-hub.css", th.render_settings(palette))
    if target == "gtk":
        any_changed = False
        for css in GTK_CSS:
            # Блока нет и красить нечего — файл не трогаем (integrate его добавит).
            any_changed |= _edit(css, lambda t, p=palette: (
                replace_gtk_block(t, p) if (p is not None or GTK_START in t) else t))
        return any_changed
    if target == "panel":
        return _update_panel(theme_id, image, palette, problems)
    if target == "rama":
        return _update_rama(palette)
    raise KeyError(target)


def render_rama(palette):
    """Цвета «Рамы» из палитры темы: рама и панели — самый тёмный фон, внутри
    три ступени поверхностей, текст и две приглушённые ступени. Красный и
    янтарный сигналы остаются её собственными."""
    lowest, surface = palette["surface_container_lowest"], palette["surface"]
    bg = lowest if th._luminance(lowest) <= th._luminance(surface) else surface
    container, high = palette["surface_container"], palette["surface_container_high"]
    colors = {
        "bg": bg, "s1": th.mix(bg, container, 0.55), "s2": container, "s3": high,
        "fg": palette["on_surface"], "dim": palette["on_surface_variant"],
        "faint": palette["outline"],
    }
    # Подписи «Рама» рисует цветом faint: не тусклее 4,5 : 1 к фону —
    # подмешиваем dim, пока не станет читаемо (у Nord, Dracula outline ~3,4).
    for step in range(1, 11):
        if th.contrast(colors["faint"], bg) >= 4.5:
            break
        colors["faint"] = th.mix(palette["outline"], colors["dim"], step / 10)
    return json.dumps({k: th.normalize(v) for k, v in colors.items()}, indent=1) + "\n"


def _update_rama(palette):
    """Monochrome — файла нет, у «Рамы» свои чёрно-белые; иначе цвета темы.
    «Рама» следит за файлом сама: перезапуск не нужен."""
    if palette is None:
        if RAMA_THEME.exists():
            RAMA_THEME.unlink()
            return True
        return False
    RAMA_THEME.parent.mkdir(parents=True, exist_ok=True)
    return _write_if_changed(RAMA_THEME, render_rama(palette))


def _update_panel(theme_id, image, palette, problems):
    """Панель: Monochrome — её собственные значения; «под обои» — её режим matugen;
    готовая или своя тема — цвета темы. Значения ключей до первого изменения
    хранятся в hyprpanel-original.json и возвращаются при Monochrome."""
    if not HYPRPANEL_CONF.is_file():
        return False
    raw = HYPRPANEL_CONF.read_text(encoding="utf-8")
    config = json.loads(raw)
    originals = {}
    if _panel_original().exists():
        try:
            originals = json.loads(_panel_original().read_text(encoding="utf-8"))
        except ValueError:
            originals = None
        if not isinstance(originals, dict):
            # Испорченный файл: не падать на каждой смене обоев. Отложить его в сторону
            # (вернуть панель вручную можно из него) и продолжить без исходных значений.
            bad = _panel_original().with_suffix(".json.bad")
            os.replace(_panel_original(), bad)
            problems.append(f"файл исходных цветов панели испорчен, отложен в {bad}; цвета "
                            "панели могут остаться от прошлой темы — верни их из "
                            "этого файла или выбери тему в настройках HyprPanel")
            originals = {}
    base = dict(config)
    for key, value in originals.items():
        if value == _ABSENT:
            base.pop(key, None)
        else:
            base[key] = value

    if theme_id == th.MONOCHROME:
        changes = None
    elif theme_id in th.WALLPAPER_MODE:
        if _UNSAFE_PATH.search(str(image)):
            problems.append("панель не перекрашена: в имени файла обоев есть кавычки или $ "
                            f"({Path(image).name})")
            return False
        # Серые обои: панели тоже монохромная схема, иначе она одна будет голубой.
        scheme = "monochrome" if palette.get("_colorless") else SCHEME[th.WALLPAPER_MODE[theme_id]]
        changes = {"theme.matugen": True, "theme.matugen_settings.scheme_type": scheme,
                   "theme.matugen_settings.mode": "dark", "wallpaper.image": str(image)}
    else:
        changes = {"theme.matugen": False, **th.panel_colors(theme_id, palette)}

    if changes is None:
        updated = base
    else:
        new_originals = dict(originals)
        for key in changes:
            new_originals.setdefault(key, base.get(key, _ABSENT))
        if new_originals != originals:  # сначала исходные значения, потом сама правка
            _write(_panel_original(), json.dumps(new_originals, ensure_ascii=False, indent=2))
        updated = {**base, **changes}

    did = False
    if updated != config:
        tail = "\n" if raw.endswith("\n") else ""
        _write(HYPRPANEL_CONF, json.dumps(updated, indent=2, ensure_ascii=False) + tail)
        did = True
    if changes is None and _panel_original().exists():
        _panel_original().unlink()
    return did


def _apply_live(changed):
    """Показать сразу то, что умеет: рамки окон и kitty. Панель перечитывает свой
    файл сама, окно «Настройки» следит за своим, rofi и GTK — при следующем запуске."""
    if "borders" in changed:
        palette = changed["borders"]
        if palette is None:
            # Рамки вернёт только перечитывание конфига: keyword не умеет «снять».
            _run("hyprctl", "reload")
        elif _session_reads_lua():
            _run("hyprctl", "eval", _hyprland_lua_call(palette))  # keyword под Lua нет
        else:
            _run("hyprctl", "keyword", "general:col.active_border",
                 f"rgba({palette['primary'].lstrip('#')}ff)")
            _run("hyprctl", "keyword", "general:col.inactive_border",
                 f"rgba({palette['outline_variant'].lstrip('#')}ff)")
    if "kitty" in changed:
        for pid in _kitty_pids():
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGUSR1)  # kitty перечитывает конфиг


# ─────────────────────────── смена темы ───────────────────────────

def _shuffle_wallpapers():
    """Случайные обои темы на все три фона (wallpaper.sh берёт их из pool.list).
    Без своей блокировки: wallpaper.sh сам зовёт `refresh`, которому она нужна."""
    if not (WALLPAPER_SH.is_file() and os.access(WALLPAPER_SH, os.X_OK)):
        return ["нет скрипта обоев " + str(WALLPAPER_SH)]
    try:
        result = subprocess.run(
            [str(WALLPAPER_SH), "shuffle", "desktop", "lock", "sddm"],
            capture_output=True, text=True, check=False, timeout=90,
            env={**os.environ, "WALLPAPER_QUIET": "1"}, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return ["обои не сменились: скрипт думал дольше 90 с"]
    if result.returncode != 0:
        return ["обои: " + (result.stderr.strip().splitlines() or ["ошибка"])[-1]]
    return []


def _apply_state(change, change_wallpapers):
    """Изменить состояние и перекрасить всё. change(state) правит состояние на месте —
    под блокировкой, так что две команды подряд не теряют изменения друг друга.
    change_wallpapers — поставить обои темы."""
    with _locked():
        state = th.read_state()
        change(state)
        th.write_state(state)
        pool = th.write_pool(state)
    problems = []
    if change_wallpapers and state.get("wallpapers", True) and pool:
        problems += _shuffle_wallpapers()
    with _locked():
        problems += _refresh_locked("all", th.read_state())
    if th.wallpaper_modes_in_use(th.read_state()):
        _warm_in_background()
    return problems


def _report(problems, text, quiet):
    if problems:
        notify(f"{text}, но: " + "; ".join(problems))
    elif not quiet:
        notify(text + ". Панель обновится через несколько секунд, "
               "программы на GTK — после перезапуска.")


def set_theme(theme_id, quiet=False, keep_wallpapers=False):
    """Тема всей системы. Отдельные темы программ остаются, обои меняются, если
    включено и у темы они есть. keep_wallpapers — не трогать картинки (откат в
    Настройках: вернуть цвета, а не перемешать обои ещё раз)."""
    if not th.exists(theme_id):
        raise ThemeError(f"нет такой темы: {theme_id}")
    problems = _apply_state(lambda s: s.update(system=theme_id),
                            change_wallpapers=not keep_wallpapers)
    _report(problems, f"Тема: {th.theme_name(theme_id)}", quiet)
    return problems


def set_target(target, theme_id, quiet=False):
    """Отдельная тема одной программы; theme_id None или "system" — как у системы."""
    if target not in th.TARGETS:
        raise ThemeError(f"неизвестная программа: {target}")
    if theme_id not in (None, "system") and not th.exists(theme_id):
        raise ThemeError(f"нет такой темы: {theme_id}")

    def change(state):
        if theme_id in (None, "system"):
            state["targets"].pop(target, None)
        else:
            state["targets"][target] = theme_id
    problems = _apply_state(change, change_wallpapers=False)
    name = th.theme_name(th.resolve(th.read_state(), target))
    _report(problems, f"{th.TARGET_NAMES[target]}: {name}", quiet)
    return problems


def set_wallpapers(enabled, keep_wallpapers=False):
    """Менять ли обои вместе с темой. Включение сразу ставит обои темы (кроме
    keep_wallpapers — для отката)."""
    return _apply_state(lambda s: s.update(wallpapers=bool(enabled)),
                        change_wallpapers=bool(enabled) and not keep_wallpapers)


def random_theme(quiet=False, rng=None):
    """Случайная тема, не та, что стоит сейчас."""
    import random as _random
    rng = rng or _random
    current = th.read_state()["system"]
    choices = [t for t in th.all_themes() if t != current]
    return set_theme(rng.choice(choices), quiet=quiet) if choices else []


def set_mode(mode, quiet=False):
    """Старые режимы: off — Monochrome, vivid/tinted — темы «под обои»."""
    if mode not in MODES:
        raise ThemeError(f"неизвестный режим: {mode}")
    problems = _apply_state(lambda s: s.update(system=th.MODE_THEME[mode]),
                            change_wallpapers=False)
    label = {"off": "выключен", "vivid": "яркий", "tinted": "приглушённый"}[mode]
    _report(problems, f"Режим {label}", quiet)
    return problems


def _session_reads_lua():
    """Запущенный Hyprland читает Lua (0.57+: .conf больше нет). По версии сеанса,
    не по файлу: hyprland.lua может уже лежать, а сеанс до перезахода ещё 0.56."""
    try:
        version = str(json.loads(_run("hyprctl", "-j", "version").stdout).get("version", ""))
    except (OSError, ValueError, AttributeError):
        return HYPRLAND_LUA.is_file()
    m = re.match(r"(\d+)\.(\d+)", version)
    return bool(m) and (int(m[1]), int(m[2])) >= (0, 57)


def _warm_in_background():
    """Посчитать палитры всей библиотеки заранее, с низким приоритетом: тогда
    случайные обои блокировки берут готовую палитру, и экран блокируется сразу."""
    with contextlib.suppress(OSError):
        subprocess.Popen(
            ["nice", "-n", "19", "wallpaper-theme", "warm"],
            start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )


# В конце: themes сам импортирует этот модуль и при загрузке берёт из него ThemeError.
import themes as th  # noqa: E402
