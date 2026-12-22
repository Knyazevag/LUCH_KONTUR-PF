# КОНТУР-ПФ

Локальный помощник руководителя. Читает документы из каталога `archive/` и готовит текстовые черновики. Слушает только `http://127.0.0.1:8000/`. Модели работают через Ollama на `127.0.0.1:11434`.

Этот репозиторий собран с живой установки КОНТУР-ПФ и предназначен для развёртывания на другом компьютере.

## Что лежит в репозитории

| Путь | Содержание |
|------|------------|
| `app/` | Код приложения, шаблон страницы, стили, модули извлечения DjVu, таблиц, рисунков и почты |
| `scripts/` | Запуск UI, открытие браузера, установка службы и автозапуска, настройка Ollama |
| `deploy/` | Шаблоны user systemd unit и desktop-автозапуска |
| `docs/INSTRUKCIYA.md` | Инструкция пользователя |
| `requirements.txt` | Python-зависимости, закреплённые по живой среде |
| `packages-apt.txt` | Системные пакеты Ubuntu |
| `install.sh` | Установщик. Корень установки по умолчанию: `$HOME/KONTUR` |
| `archive/`, `index/`, `exports/`, `logs/` | Пустые каталоги с `.gitkeep` |

Пути в скриптах и в коде не привязаны к пользователю `administrator`. Корень берётся из `KONTUR_ROOT` или из расположения самого дерева (`родитель каталога app/`).

## Что намеренно не копировалось

- Содержимое `archive/` — рабочие документы организации.
- Живой индекс SQLite, кэш OCR, эмбеддинги и `project-history.json`.
- Готовые файлы в `exports/` и журналы в `logs/`.
- Веса моделей Ollama и кэш моделей Docling.
- Виртуальное окружение `app/.venv` — установщик создаёт его заново.
- Секреты, SSH-ключи, настройки Cursor и хранилища агентов.

После установки положите документы в `archive/` и нажмите **Индексировать новые документы**.

Индексация читает PDF, DOCX, DOTX, TXT, MD, CSV, XLS, XLSX, DJVU, DJV, EML и MSG. Для PDF сохраняются таблицы (Docling) и подписи рисунков или графиков. DjVu читается через `djvutxt`, сканы — через `ddjvu` и OCR.

## Требования к компьютеру

Проверено на исходной машине:

- Ubuntu 24.04
- NVIDIA GPU (на исходной машине RTX A4000 16 ГБ) с рабочим драйвером, `nvidia-smi`
- Python 3.12
- Пакеты из `packages-apt.txt`, включая `djvulibre-bin`, Tesseract rus+eng и `ocrmypdf`
- Ollama
- Для статьи используется контекст до 40960 токенов; на GPU меньшего объёма этот режим может не поместиться

Чат-модель: `qwen3:14b-q4_K_M` на GPU.  
Эмбеддинги: `bge-m3` на CPU (`num_gpu: 0`).

## Установка

Скопируйте репозиторий на целевой компьютер и выполните:

```bash
cd /path/to/kontur-repo
chmod +x install.sh scripts/*.sh
./install.sh
```

Другой каталог:

```bash
./install.sh --prefix "$HOME/KONTUR"
```

Полезные ключи: `--help`, `--dry-run`, `--skip-apt`, `--skip-ollama`, `--pull-models`, `--force`.

Установщик:

1. Ставит пакеты из `packages-apt.txt` (`sudo apt-get`).
2. Копирует дерево в корень установки, если запуск идёт не из него.
3. Создаёт `app/.venv` и ставит `requirements.txt`, включая PyMuPDF, Docling и extract-msg.
4. Ставит user-службу Ollama на `127.0.0.1:11434`, если Ollama уже есть в системе.
5. Ставит user-службу `kontur-assistant.service` и автозапуск браузера.

Модели в установщик по умолчанию не скачиваются. Их нужно получить отдельно, см. ниже.

Проверка без установки:

```bash
bash -n install.sh
./install.sh --help
./install.sh --dry-run
```

## Ollama

1. Установите Ollama официальным способом для Linux, чтобы появился бинарник `ollama`.
2. Драйвер NVIDIA должен быть установлен до первого запуска модели на GPU.
3. Служба пользователя:

```bash
scripts/setup-ollama-user.sh
```

Параметры unit:

- `OLLAMA_HOST=127.0.0.1:11434`
- `OLLAMA_NUM_PARALLEL=1`

4. Скачайте модели (нужна сеть один раз):

```bash
export OLLAMA_HOST=127.0.0.1:11434
ollama pull qwen3:14b-q4_K_M
ollama pull bge-m3
```

Либо: `scripts/setup-ollama-user.sh --pull`.

Системная служба `ollama.service` не должна занимать порт `11434`, если уже работает user unit. Иначе будет конфликт `address already in use`.

Проверка:

```bash
curl -s http://127.0.0.1:11434/api/tags
systemctl --user status ollama.service
```

## Как запустить

После установки:

```bash
systemctl --user start ollama.service
systemctl --user start kontur-assistant.service
```

Откройте в браузере: [http://127.0.0.1:8000/](http://127.0.0.1:8000/)

Без службы, из корня установки:

```bash
scripts/run-assistant-ui.sh
```

Остановка UI:

```bash
systemctl --user stop kontur-assistant.service
```

Документы кладите в `$HOME/KONTUR/archive` (или в `archive/` выбранного `--prefix`). Поддерживаются PDF, DOCX, DOTX, TXT, MD, CSV, XLS, XLSX, DJVU, DJV, EML и MSG. Инструкция пользователя: [docs/INSTRUKCIYA.md](docs/INSTRUKCIYA.md).

## Модели Docling до перехода в офлайн

Весов Docling в репозитории нет, они большие. Установщик один раз скачивает их в `models/docling` внутри каталога установки:

```bash
app/.venv/bin/docling-tools models download -o models/docling
```

`install.sh` выполняет эту команду сам. Пока машина ещё в сети, дождитесь окончания загрузки. После этого разбор PDF идёт локально, без интернета. Если модели не скачаны, таблицы PDF на офлайн-машине не разберутся.

Также до офлайна нужны модели Ollama: `qwen3:14b-q4_K_M` и `bge-m3`.

## Службы после входа в систему

Чтобы user-службы поднимались без открытой графической сессии:

```bash
loginctl enable-linger "$USER"
```

Автозапуск браузера рассчитан на GNOME: файл `~/.config/autostart/kontur-assistant.desktop`.
