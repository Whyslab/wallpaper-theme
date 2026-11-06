"""Пункт «Интерфейс под обои» в пикере: показывать имя готовой темы. Повторно — безопасно."""
import sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
old = '''        none)   echo "не установлен" ;;
        *)      echo "выключен" ;;'''
new = '''        none)   echo "не установлен" ;;
        theme)  wallpaper-theme status 2>/dev/null | sed -n 's/^тема: //p' ;;
        *)      echo "выключен" ;;'''
if new in text:
    print(f"   уже встроено (имя темы): {path.name}")
elif text.count(old) == 1:
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"   встроено (имя темы): {path.name}")
else:
    print(f"   !! {path.name}: не нашёл подпись режима — пропускаю")
