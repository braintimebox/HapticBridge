# Pad Bridge — Автономный мост вибрации

**Физические DirectInput пады (Msonic MN3329BK / Twin USB Gamepad) → Виртуальные Xbox 360 (ViGEmBus) → Игра**

Вирбация работает: игра шлёт rumble → виртуальный паd → мост → физические моторы.

---

## 📦 Что в папке

```
D:\Tools\_bb-pad-bridge-portable\
├── runtime\                 # Embedded Python 3.12.7 (без установки в систему)
├── ff_pad.exe               # Нативная обёртка DirectInput FF (C, Zig)
├── feeder_multi.py          # Основной мост (Python)
├── vigem_ctypes.py          # ViGEmBus биндинги
├── ViGEmClient.dll          # ViGEm клиент
├── ViGEmBus_setup.exe       # Драйвер ViGEmBus (один раз, от админа)
├── settings.json            # stick_invert, dpad_invert (меняются на лету)
├── install_all.ps1          # ПОЛНАЯ УСТАНОВКА (запуск от АДМИНА)
├── backup_restore.ps1       # Бэкап/рестор настроек
├── Start bridge.cmd         # Ручной запуск
├── Stop bridge.cmd          # Остановка
└── backups\                 # Автоматические бэкапы
```

---

## 🚀 Установка (один раз, от АДМИНИСТРАТОРА)

```powershell
# PowerShell -> Run as Administrator
cd D:\Tools\_bb-pad-bridge-portable
.\install_all.ps1
```

Что делает:
1. **ViGEmBus** — ставится системно (если не стоит)
2. **Task Scheduler** — задача `PadBridge` на входе в Windows (задержка 30 сек)
3. Проверяет пады через `ff_pad.exe list`
4. Запускает мост сразу

После этого **перезагрузите Windows** — мост поднимется сам.

---

## 🔄 Автозапуск и переподключение

- **Task Scheduler** гарантирует старт при входе в систему
- Мост сам сканирует пады каждые 3 сек (`while True` + `need_scan`)
- При переподключении USB — мост перестроит цепочку автоматически
- При новой Windows — запустите `install_all.ps1` от админа (1 минута)

---

## ⚙️ Настройки (живые, без перезапуска)

`settings.json`:
```json
{
  "stick_invert": false,   // true = инверсия Y стика
  "dpad_invert": false     // true = инверсия крестовины
}
```
Мост перечитывает файл каждые 2 сек — меняйте в игре, применяется мгновенно.

---

## 🎮 Вибрация — калибровка

В `feeder_multi.py` (секция `TUNING`):
```python
TUNING = dict(
    deadzone=0.01,
    gamma=0.35,      # кривая: меньше = агрессивнее на малых значениях
    floor=0.12,      # минимум 12% (тонкий фон)
    ceiling=1.0,     # максимум 100%
    min_burst_ms=250 # минимальная длительность импульса
)
```

Текущая кривая:
| Игра | Моторы |
|------|--------|
| 0–10 | 0–38%  |
| 30   | 52%    |
| 51   | 61%    |
| 76   | 69%    |
| 100  | 75%    |
| 150  | 85%    |
| 200  | 93%    |
| 255  | 100%   |

---

## 💾 Бэкап / Рестор

```powershell
# Создать бэкап
.\backup_restore.ps1 backup

# Список бэкапов
.\backup_restore.ps1 list

# Восстановить (интерактивно)
.\backup_restore.ps1 restore
```

Бэкапы включают: `settings.json`, `feeder_multi.py`, `feeder.log`, XML задачи.

---

## 🛑 Остановка / Рестарт вручную

```cmd
Stop bridge.cmd    # убивает pythonw + ff_pad
Start bridge.cmd   # запускает заново
```

---

## 🔧 Если пады не определились

1. Проверьте в `ff_pad.exe list` — должны быть 2 записи `Twin USB Gamepad` с `ff`
2. Если segfault — пересоберите `ff_pad.exe` (см. `src_ff_pad.c`)
3. Проверьте `feeder.log` — там видно `feeder ready: 2 pad(s)`

---

## 📋 Логи

- `feeder.log` — основной лог моста (ввод, rumble, переподключения)
- `last_run.log` (в папке игры) — лог контроллеров игры

---

## 🎯 Что работает сейчас

| Функция | Статус |
|---------|--------|
| Пад 1 → Virtual Slot 0 | ✅ |
| Пад 2 → Virtual Slot 1 | ✅ |
| Вибрация оба мотора | ✅ (gamma=0.35, floor=12%) |
| Стик / крестовина инверсия | ✅ (живая) |
| Автозапуск при входе | ✅ (Task Scheduler) |
| Переподключение USB | ✅ (auto-scan 3 сек) |
| Выживает перезагрузку | ✅ |
| Выживает переустановку Windows | ⚠️ нужно запустить install_all.ps1 |

---

## 📝 После переустановки Windows

1. Распакуйте папку `D:\Tools\_bb-pad-bridge-portable` (или скопируйте из бэкапа)
2. PowerShell **от АДМИНА** → `.\install_all.ps1`
3. Перезагрузка — готово.
