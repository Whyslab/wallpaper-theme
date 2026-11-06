"""Встроить в wallpaper.sh обои темы (pool.list) и тихий режим. Повторный запуск безопасен."""
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
MARK = "pool.list"
if MARK in text:
    print(f"   уже встроено (обои темы): {path.name}")
    sys.exit(0)
PAIRS = [
    ('notify() { notify-send "Обои" "$1" 2>/dev/null; }',
     '# WALLPAPER_QUIET=1 — без уведомлений (смена темы сообщает сама).\n'
     'notify() { [[ -n "${WALLPAPER_QUIET:-}" ]] || notify-send "Обои" "$1" 2>/dev/null; }'),
    ('''current_path() {''',
     '''# Обои темы (wallpaper-theme пишет $STATE_DIR/pool.list): случайные и «следующие»
# берутся только из них. Нет файла или в нём нет живых картинок — вся библиотека.
# Пикер и ручной выбор по-прежнему видят всю библиотеку.
pool_images() {
    local pool="$STATE_DIR/pool.list" img found=0
    if [[ -r "$pool" ]]; then
        while IFS= read -r img; do
            [[ -n "$img" && -r "$img" ]] && { printf '%s\\n' "$img"; found=1; }
        done < "$pool"
    fi
    (( found )) || list_images
}

current_path() {'''),
    ('''    mapfile -t pool < <(list_images)
    (( ${#pool[@]} )) || return 1''', '''    mapfile -t pool < <(pool_images)
    (( ${#pool[@]} )) || return 1'''),
    ('''    mapfile -t images < <(list_images)
    (( ${#images[@]} )) || die "в $WALLPAPER_DIR нет картинок"''',
     '''    mapfile -t images < <(pool_images)
    (( ${#images[@]} )) || die "в $WALLPAPER_DIR нет картинок"'''),
]
for old, _new in PAIRS:
    if text.count(old) != 1:
        print(f"   !! {path.name}: не нашёл место для вставки обоев темы — пропускаю файл")
        sys.exit(0)
for old, new in PAIRS:
    text = text.replace(old, new, 1)
path.write_text(text, encoding="utf-8")
print(f"   встроено (обои темы): {path.name}")
