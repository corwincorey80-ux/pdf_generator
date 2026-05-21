#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Генератор PDF-счетов из CSV/JSON и HTML-шаблонов (WeasyPrint).
"""

from __future__ import annotations

import csv
import io
import json
import os
import platform
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

try:
    import pandas as pd

    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
TEMPLATES_DIR = BASE_DIR / "templates"
OUTPUT_DIR = BASE_DIR / "output"
FONTS_DIR = BASE_DIR / "fonts"
RUNTIME_DIR = BASE_DIR / "runtime"
WEASYPRINT_EXE = RUNTIME_DIR / "weasyprint.exe"
WEASYPRINT_ZIP_URL = (
    "https://github.com/Kozea/WeasyPrint/releases/download/v68.1/"
    "weasyprint-windows.zip"
)
GTK_BIN_DIRS = [
    Path(r"C:\Program Files\GTK3-Runtime Win64\bin"),
    Path(r"C:\Program Files (x86)\GTK3-Runtime Win64\bin"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "gtk3-runtime" / "bin",
    Path(r"C:\msys64\ucrt64\bin"),
    Path(r"C:\msys64\mingw64\bin"),
]
FONT_FILE = FONTS_DIR / "DejaVuSans.ttf"
FONT_FALLBACK = FONTS_DIR / "Roboto-Regular.ttf"
FONT_FAMILY = "DejaVu Sans"

# Прямые ссылки на GitHub для DejaVu недоступны — берём официальный архив.
DEJAVU_ZIP_URL = (
    "https://downloads.sourceforge.net/project/dejavu/dejavu/2.37/"
    "dejavu-fonts-ttf-2.37.zip"
)
ROBOTO_URL = (
    "https://github.com/googlefonts/roboto/raw/main/src/hinted/"
    "Roboto-Regular.ttf"
)

INVOICE_ID_KEYS = ("invoice_id", "invoiceId", "invoice", "id")


def _download(url: str, dest: Path, timeout: int = 120) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "pdf-generator/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        dest.write_bytes(response.read())


def _download_dejavu_from_zip() -> None:
    print("Загрузка пакета DejaVu Sans (архив ~5 МБ)...")
    req = urllib.request.Request(
        DEJAVU_ZIP_URL, headers={"User-Agent": "pdf-generator/1.0"}
    )
    with urllib.request.urlopen(req, timeout=120) as response:
        data = response.read()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        ttf_names = [n for n in archive.namelist() if n.endswith("DejaVuSans.ttf")]
        if not ttf_names:
            raise FileNotFoundError("DejaVuSans.ttf не найден в архиве")
        FONT_FILE.write_bytes(archive.read(ttf_names[0]))


def _download_roboto() -> Path:
    print("Загрузка шрифта Roboto (запасной вариант)...")
    _download(ROBOTO_URL, FONT_FALLBACK)
    return FONT_FALLBACK


def ensure_font() -> Path:
    """Скачивает шрифт с кириллицей при отсутствии (DejaVu Sans или Roboto)."""
    global FONT_FAMILY

    if FONT_FILE.is_file():
        FONT_FAMILY = "DejaVu Sans"
        return FONT_FILE
    if FONT_FALLBACK.is_file():
        FONT_FAMILY = "Roboto"
        return FONT_FALLBACK

    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    print("Загрузка шрифта для поддержки кириллицы...")

    errors: list[str] = []

    try:
        _download_dejavu_from_zip()
        FONT_FAMILY = "DejaVu Sans"
        print(f"Шрифт DejaVu Sans сохранён: {FONT_FILE}")
        return FONT_FILE
    except (OSError, urllib.error.URLError, zipfile.BadZipFile, FileNotFoundError) as exc:
        errors.append(f"DejaVu: {exc}")

    try:
        path = _download_roboto()
        FONT_FAMILY = "Roboto"
        print(f"Шрифт Roboto сохранён: {path}")
        return path
    except (OSError, urllib.error.URLError) as exc:
        errors.append(f"Roboto: {exc}")

    print(
        "Не удалось загрузить шрифт автоматически.\n"
        + "\n".join(errors)
        + f"\nПоместите DejaVuSans.ttf или Roboto-Regular.ttf в {FONTS_DIR}",
        file=sys.stderr,
    )
    sys.exit(1)


def _configure_windows_dlls() -> None:
    """Добавляет каталоги GTK/MSYS2 в поиск DLL (Python 3.8+ на Windows)."""
    if platform.system() != "Windows":
        return
    for bin_dir in GTK_BIN_DIRS:
        if bin_dir.is_dir():
            os.add_dll_directory(str(bin_dir))


def font_css_text(font_path: Path) -> str:
    uri = font_path.resolve().as_uri()
    family = FONT_FAMILY
    return f"""
@font-face {{
    font-family: "{family}";
    src: url("{uri}");
}}
body, table, th, td, h1, p, dl, dt, dd {{
    font-family: "{family}", sans-serif;
}}
"""


def _try_weasyprint_python():
    """Импорт Python-модуля WeasyPrint; None, если GTK/Pango недоступны."""
    _configure_windows_dlls()
    try:
        from weasyprint import CSS, HTML

        return CSS, HTML
    except OSError:
        return None


def ensure_weasyprint_exe() -> Path:
    """Скачивает portable weasyprint.exe для Windows (все зависимости внутри)."""
    if WEASYPRINT_EXE.is_file():
        return WEASYPRINT_EXE
    if platform.system() != "Windows":
        raise FileNotFoundError("weasyprint.exe доступен только на Windows")

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    print("Загрузка WeasyPrint для Windows (~28 МБ, один раз)...")
    req = urllib.request.Request(
        WEASYPRINT_ZIP_URL, headers={"User-Agent": "pdf-generator/1.0"}
    )
    with urllib.request.urlopen(req, timeout=300) as response:
        data = response.read()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        exe_data = archive.read("dist/weasyprint.exe")
    WEASYPRINT_EXE.write_bytes(exe_data)
    print(f"WeasyPrint сохранён: {WEASYPRINT_EXE}")
    return WEASYPRINT_EXE


def _generate_pdf_python(
    html_content: str,
    output_path: Path,
    font_path: Path,
    base_url: str,
) -> None:
    wp = _try_weasyprint_python()
    if wp is None:
        raise OSError("Python WeasyPrint недоступен")
    CSS, HTML = wp
    html = HTML(string=html_content, base_url=base_url)
    html.write_pdf(
        target=str(output_path),
        stylesheets=[CSS(string=font_css_text(font_path))],
    )


def _generate_pdf_exe(
    html_content: str,
    output_path: Path,
    font_path: Path,
) -> None:
    exe = ensure_weasyprint_exe()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        html_file = tmp_path / "document.html"
        css_file = tmp_path / "fonts.css"
        html_file.write_text(html_content, encoding="utf-8")
        css_file.write_text(font_css_text(font_path), encoding="utf-8")
        result = subprocess.run(
            [str(exe), "-s", str(css_file), str(html_file), str(output_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0:
            msg = result.stderr.strip() or result.stdout.strip() or "неизвестная ошибка"
            raise RuntimeError(f"weasyprint.exe завершился с ошибкой: {msg}")


def list_files(directory: Path, extensions: tuple[str, ...]) -> list[Path]:
    if not directory.is_dir():
        directory.mkdir(parents=True, exist_ok=True)
    files = sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in extensions
    )
    return files


def print_menu(title: str, items: list[str]) -> None:
    print()
    print("=" * 50)
    print(title)
    print("=" * 50)
    for i, name in enumerate(items, start=1):
        print(f"  {i}. {name}")
    print("=" * 50)


def choose_from_list(prompt: str, items: list[str]) -> int:
    if not items:
        print("Нет доступных вариантов.", file=sys.stderr)
        sys.exit(1)
    while True:
        try:
            raw = input(f"\n{prompt} (1–{len(items)}, 0 — выход): ").strip()
            if raw == "0":
                print("Выход.")
                sys.exit(0)
            idx = int(raw)
            if 1 <= idx <= len(items):
                return idx - 1
        except ValueError:
            pass
        print(f"Введите число от 1 до {len(items)} или 0 для выхода.")


def normalize_invoice_id(record: dict[str, Any]) -> str | None:
    for key in INVOICE_ID_KEYS:
        if key in record and record[key] is not None:
            return str(record[key]).strip()
    return None


def _parse_float(value: Any) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return float(str(value).replace(",", ".").replace(" ", ""))


def _item_from_row(row: dict[str, Any]) -> dict[str, Any]:
    name = (
        row.get("item_name")
        or row.get("name")
        or row.get("product")
        or row.get("description")
        or "—"
    )
    qty = row.get("quantity") or row.get("qty") or row.get("количество") or 1
    price = (
        row.get("unit_price")
        or row.get("price")
        or row.get("цена")
        or 0
    )
    amount = row.get("amount") or row.get("total_line") or row.get("sum")
    quantity = _parse_float(qty)
    unit_price = _parse_float(price)
    if amount is not None and str(amount).strip() != "":
        amount_val = _parse_float(amount)
    else:
        amount_val = quantity * unit_price
    return {
        "name": str(name),
        "quantity": quantity,
        "unit_price": unit_price,
        "amount": amount_val,
    }


def group_rows_to_invoices(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        inv_id = normalize_invoice_id(row)
        if not inv_id:
            continue
        if inv_id not in grouped:
            grouped[inv_id] = {
                "invoice_id": inv_id,
                "date": str(row.get("date") or row.get("дата") or ""),
                "customer": str(row.get("customer") or row.get("client") or row.get("заказчик") or ""),
                "address": str(row.get("address") or row.get("адрес") or ""),
                "items": [],
                "notes": str(row.get("notes") or row.get("примечание") or ""),
            }
        inv = grouped[inv_id]
        if not inv["date"] and row.get("date"):
            inv["date"] = str(row["date"])
        if not inv["customer"] and row.get("customer"):
            inv["customer"] = str(row["customer"])
        if not inv["address"] and row.get("address"):
            inv["address"] = str(row["address"])
        if row.get("item_name") or row.get("name") or row.get("product"):
            inv["items"].append(_item_from_row(row))
    result = []
    for inv in grouped.values():
        inv["total"] = sum(item["amount"] for item in inv["items"])
        result.append(inv)
    return sorted(result, key=lambda x: x["invoice_id"])


def load_csv(path: Path) -> list[dict[str, Any]]:
    if HAS_PANDAS:
        df = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
        df = df.fillna("")
        rows = df.to_dict(orient="records")
        return group_rows_to_invoices(rows)
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = [dict(row) for row in reader]
    return group_rows_to_invoices(rows)


def load_json(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        records = data.get("invoices") or data.get("items") or [data]
    else:
        raise ValueError("JSON должен содержать массив или объект с полем invoices")
    invoices = []
    for rec in records:
        inv_id = normalize_invoice_id(rec)
        if not inv_id:
            continue
        items = rec.get("items") or []
        if not items and rec.get("item_name"):
            items = [_item_from_row(rec)]
        normalized_items = []
        for it in items:
            if isinstance(it, dict):
                normalized_items.append(
                    {
                        "name": it.get("name") or it.get("item_name") or "—",
                        "quantity": _parse_float(it.get("quantity") or it.get("qty") or 1),
                        "unit_price": _parse_float(
                            it.get("unit_price") or it.get("price") or 0
                        ),
                        "amount": _parse_float(
                            it.get("amount")
                            or (
                                _parse_float(it.get("quantity") or 1)
                                * _parse_float(it.get("unit_price") or 0)
                            )
                        ),
                    }
                )
        total = rec.get("total")
        if total is not None:
            total_val = _parse_float(total)
        else:
            total_val = sum(i["amount"] for i in normalized_items)
        invoices.append(
            {
                "invoice_id": inv_id,
                "date": str(rec.get("date") or ""),
                "customer": str(rec.get("customer") or rec.get("client") or ""),
                "address": str(rec.get("address") or ""),
                "items": normalized_items,
                "total": total_val,
                "notes": str(rec.get("notes") or ""),
            }
        )
    return sorted(invoices, key=lambda x: x["invoice_id"])


def load_invoices(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return load_csv(path)
    if suffix == ".json":
        return load_json(path)
    raise ValueError(f"Неподдерживаемый формат: {suffix}")


def render_html(template_path: Path, invoice: dict[str, Any]) -> str:
    env = Environment(
        loader=FileSystemLoader(str(template_path.parent)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template(template_path.name)
    return template.render(**invoice)


def generate_pdf(
    html_content: str,
    output_path: Path,
    font_path: Path,
    base_url: str,
) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if platform.system() == "Windows":
        try:
            _generate_pdf_python(html_content, output_path, font_path, base_url)
            return
        except OSError:
            print("Используется portable WeasyPrint (weasyprint.exe)...")
            _generate_pdf_exe(html_content, output_path, font_path)
            return

    wp = _try_weasyprint_python()
    if wp is None:
        print(
            "\nWeasyPrint не может загрузить Pango/GTK.\n"
            "macOS: brew install pango gdk-pixbuf libffi\n"
            "Linux: apt install libpango-1.0-0 libgdk-pixbuf-2.0-0\n",
            file=sys.stderr,
        )
        sys.exit(1)
    _generate_pdf_python(html_content, output_path, font_path, base_url)


def open_pdf(path: Path) -> None:
    path = path.resolve()
    system = platform.system()
    try:
        if system == "Windows":
            import os

            os.startfile(str(path))  # noqa: S606
        elif system == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except OSError as exc:
        print(f"PDF сохранён, но не удалось открыть автоматически: {exc}")
        print(f"Путь: {path}")


def main() -> None:
    print("\n*** Генератор PDF-счетов ***\n")

    data_files = list_files(DATA_DIR, (".csv", ".json"))
    template_files = list_files(TEMPLATES_DIR, (".html", ".htm"))

    if not data_files:
        print(f"В каталоге {DATA_DIR} нет CSV/JSON файлов.", file=sys.stderr)
        sys.exit(1)
    if not template_files:
        print(f"В каталоге {TEMPLATES_DIR} нет HTML-шаблонов.", file=sys.stderr)
        sys.exit(1)

    print_menu(
        "Доступные файлы с данными",
        [f.name for f in data_files],
    )
    data_idx = choose_from_list("Выберите файл данных", [f.name for f in data_files])
    selected_data = data_files[data_idx]

    print_menu(
        "Доступные HTML-шаблоны",
        [f.name for f in template_files],
    )
    tpl_idx = choose_from_list("Выберите шаблон", [f.name for f in template_files])
    selected_template = template_files[tpl_idx]

    print(f"\nЗагрузка: {selected_data.name}...")
    invoices = load_invoices(selected_data)
    if not invoices:
        print("В файле не найдено ни одного счёта (invoice_id).", file=sys.stderr)
        sys.exit(1)

    print_menu(
        "Доступные счета (invoice id)",
        [inv["invoice_id"] for inv in invoices],
    )
    inv_idx = choose_from_list(
        "Выберите invoice id",
        [inv["invoice_id"] for inv in invoices],
    )
    invoice = invoices[inv_idx]

    font_path = ensure_font()
    print(f"\nГенерация PDF для {invoice['invoice_id']}...")
    html_content = render_html(selected_template, invoice)
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in invoice["invoice_id"])
    output_path = OUTPUT_DIR / f"{safe_id}.pdf"

    generate_pdf(
        html_content,
        output_path,
        font_path,
        base_url=TEMPLATES_DIR.resolve().as_uri() + "/",
    )
    print(f"PDF сохранён: {output_path}")
    open_pdf(output_path)
    print("Готово.")


if __name__ == "__main__":
    main()
