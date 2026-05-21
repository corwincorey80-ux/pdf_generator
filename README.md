# Генератор PDF-счетов

Интерактивный скрипт: выбор данных (CSV/JSON), HTML-шаблона и счёта → PDF через WeasyPrint.

## Установка

```bash
pip install -r requirements.txt
```

**Windows:** GTK вручную не нужен — при первой генерации PDF скрипт скачает portable `weasyprint.exe` (~28 МБ) в папку `runtime/`.

**macOS:** `brew install pango gdk-pixbuf libffi`

## Запуск

```bash
python generate_pdf.py
```

При первом запуске в папку `fonts/` скачивается **DejaVu Sans** (поддержка кириллицы).

## Структура

- `data/` — CSV и JSON с полем `invoice_id`
- `templates/` — HTML-шаблоны (Jinja2)
- `output/` — сгенерированные PDF
- `fonts/` — шрифт DejaVuSans.ttf

## Формат данных

**JSON:** массив объектов с `invoice_id`, `date`, `customer`, `items[]`, `total`.

**CSV:** несколько строк на один `invoice_id` (позиции в колонках `item_name`, `quantity`, `unit_price`).
