---
name: windows-desktop-file-creation
description: Create text files on Windows Desktop with Notepad.
version: 0.1.0
author: Hermes Agent
platforms: [windows]
metadata:
  hermes.tags: [FileOps, Windows, Desktop, TextFiles, Verification]
  license: MIT
---
# Создание текстовых файлов на рабочем столе Windows

Создаёт текстовые файлы на Рабочем столе, проверяет их существование и содержимое, открывает в Блокноте и оставляет открытыми. Не подходит для создания файлов в других директориях.

## Когда использовать

- Пользователь просит создать текстовый файл на рабочем столе
- Нужно убедиться, что файл существует и содержит правильные данные  
- Файл должен оставаться открытым после создания

## Предварительные требования

- Windows 10/11
- Python 3.x в окружении Hermes
- Стандартная библиотека pathlib, os, subprocess

## Как запустить

Через `execute_code` с Python-скриптом или через `browser_exec` с одним вызовом. Используй `write_file` для создания, `read_file` для проверки содержимого, `terminal` для открытия в Блокноте.

## Быстрая справка

| Шаг | Действие | Инструмент |
|-----|----------|------------|
| 1 | Создать файл | `write_file` или `terminal` |
| 2 | Проверить существование | `terminal` (ls) или `read_file` |
| 3 | Проверить содержимое | `read_file` |
| 4 | Открыть в Блокноте | `terminal` (notepad) |
| 5 | Завершить процесс | `execute_code` (выход) |

## Процедура

### Шаг 1: Определи путь к файлу

```python
import os
file_path = os.path.join(os.path.expanduser('~'), 'Desktop', 'helloworld.txt')
```

### Шаг 2: Создай файл с содержимым

```python
content = 'helloworld'
with open(file_path, 'w', encoding='utf-8') as f:
    f.write(content)
```

Или через `write_file`:

```python
write_file(path=file_path, content='helloworld')
```

### Шаг 3: Проверь существование и размер

```python
import os
if os.path.exists(file_path):
    size = os.path.getsize(file_path)
    print(f'Файл существует: {file_path}')
    print(f'Размер: {size} байт')
```

Или через `terminal`:

```bash
ls -la "C:/Users/dshap/Desktop/"
```

### Шаг 4: Открой в Блокноте (не закрывай)

```python
import subprocess
subprocess.Popen(['notepad.exe', file_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('Блокнот открыт.')
```

### Шаг 5: Заверши процесс

```python
print('Процесс завершён')
# execute_code завершает сам
```

## Ошибки

- Файл не создаётся: проверь путь, убедись директория Desktop существует
- Файл не открывается: убедись `subprocess.Popen` вызван с `stdout=subprocess.DEVNULL`
- Блокнот закрылся сам: возможно, `execute_code` завершил процесс до запуска `Popen`

## Подтверждение

Проверь через `terminal`:

```bash
ls -la "C:/Users/dshap/Desktop/helloworld.txt"
```

Ожидаемый результат:

```
-rw-r--r-- 1 dshap 197609 10 ноя 8 23:58 helloworld.txt
```

Проверь содержимое через `read_file(path=file_path)` — должно вернуть:

```
LINE_NUM|CONTENT
1|helloworld
```

## Pitfalls

- `terminal(exit)` закрывает файл — вызывай после открытия в Блокноте
- Путь Desktop должен быть через `os.path.join(os.path.expanduser('~'), 'Desktop')`
- `write_file` создаёт файл, `read_file` проверяет содержимое
- `subprocess.Popen` запускает Блокнот без закрытия процесса

## Verification

```bash
ls -la "C:/Users/dshap/Desktop/helloworld.txt" && read_file(path='C:/Users/dshap/Desktop/helloworld.txt')
```