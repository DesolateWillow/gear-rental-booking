"""Миграция ненормализованных данных заказчика (CSV) в нормализованную БД SQLite (10 таблиц, 3НФ)."""

import argparse
import csv
import re
import sys
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from werkzeug.security import generate_password_hash

import config
from db import check_db_connection, get_connection, init_schema, seed_default_users

EQUIPMENT_PATTERN = re.compile(
    r"^(?P<name>.+?)\s*\[(?P<category>[^/]+)/(?P<brand>[^\]]+)\]\s*\(арт\.\s*(?P<sku>[^,]+),\s*(?P<price>\d+(?:\.\d+)?)\)\s*$"
)

EXTRA_CATALOG_ITEMS = [
    ("PH-104", "Камера Canon EOS R6 II", "Фототехника", "Canon", 3800, 12000, 3, 3, "Полнокадровая беззеркальная камера для фото- и видеосъёмки"),
    ("AU-204", "Радиосистема Rode Wireless GO II", "Звук", "Rode", 750, 3000, 5, 5, "Компактная двухканальная беспроводная микрофонная система"),
    ("LT-304", "LED-панель Godox SL-150W", "Свет", "Godox", 1300, 4000, 4, 4, "Студийный постоянный свет с байонетом Bowens"),
    ("TL-403", "Ударная дрель DeWalt DCD996", "Строительный инструмент", "DeWalt", 600, 2500, 4, 4, "Аккумуляторная трёхскоростная дрель-шуруповёрт"),
    ("PH-105", "Объектив Sony FE 70-200mm f/2.8", "Фототехника", "Sony", 2400, 9000, 2, 2, "Светосильный телеобъектив для репортажа и портретов"),
    ("TL-404", "Лазерный уровень Bosch GLL 3-80", "Строительный инструмент", "Bosch", 550, 2000, 3, 0, "Трёхплоскостной лазерный нивелир (временно весь на руках)"),
]

ACTIVE_STATUSES = ("Ожидание", "Подтверждён", "Выдан")


def _slugify_customer(full_name):
    translit = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
        "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }
    chars = []
    for ch in full_name.lower().strip():
        if ch in translit:
            chars.append(translit[ch])
        elif ch.isalnum():
            chars.append(ch)
        elif ch in (" ", "-"):
            chars.append("_")
    slug = re.sub(r"_+", "_", "".join(chars)).strip("_")
    return slug or "customer"


def _rental_days(start_str, end_str):
    start = date.fromisoformat(start_str)
    end = date.fromisoformat(end_str)
    delta = (end - start).days
    return max(1, delta + 1)


def _get_or_create_category(conn, name):
    row = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO categories (name) VALUES (?)", (name,))
    return cur.lastrowid


def _get_or_create_brand(conn, name):
    row = conn.execute("SELECT id FROM brands WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO brands (name) VALUES (?)", (name,))
    return cur.lastrowid


def _get_or_create_payment_method(conn, name):
    row = conn.execute("SELECT id FROM payment_methods WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO payment_methods (name) VALUES (?)", (name,))
    return cur.lastrowid


def _get_or_create_customer(conn, full_name, phones, client_role_id):
    row = conn.execute(
        "SELECT id FROM users WHERE full_name = ? AND role_id = ?",
        (full_name, client_role_id),
    ).fetchone()
    if row:
        user_id = row["id"]
    else:
        base_username = _slugify_customer(full_name)
        username = base_username
        suffix = 1
        while conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            suffix += 1
            username = f"{base_username}_{suffix}"
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, full_name, role_id) VALUES (?, ?, ?, ?)",
            (username, generate_password_hash("client123"), full_name, client_role_id),
        )
        user_id = cur.lastrowid

    for idx, phone in enumerate(phones):
        clean_phone = phone.strip()
        if clean_phone:
            conn.execute(
                "INSERT OR IGNORE INTO user_phones (user_id, phone, is_primary) VALUES (?, ?, ?)",
                (user_id, clean_phone, 1 if idx == 0 else 0),
            )
    return user_id


def _get_or_create_equipment(conn, sku, name, category_name, brand_name, daily_price):
    row = conn.execute("SELECT id FROM equipment WHERE sku = ?", (sku,)).fetchone()
    if row:
        return row["id"]
    category_id = _get_or_create_category(conn, category_name)
    brand_id = _get_or_create_brand(conn, brand_name)
    deposit = round(daily_price * 3, 2)
    cur = conn.execute(
        """
        INSERT INTO equipment
            (sku, name, category_id, brand_id, daily_price, deposit, total_qty, available_qty, description, is_active)
        VALUES (?, ?, ?, ?, ?, ?, 6, 6, ?, 1)
        """,
        (sku, name, category_id, brand_id, daily_price, deposit, f"{name} ({brand_name}) — профессиональное оборудование напрокат"),
    )
    return cur.lastrowid


def _parse_equipment_cell(equipment_cell, quantities_cell):
    raw_items = [item.strip() for item in equipment_cell.split(";") if item.strip()]
    raw_qtys = [q.strip() for q in quantities_cell.split(";") if q.strip()]
    if len(raw_items) != len(raw_qtys):
        raise ValueError(
            f"Несовпадение числа позиций ({len(raw_items)}) и количеств ({len(raw_qtys)})"
        )
    parsed = []
    for raw_item, raw_qty in zip(raw_items, raw_qtys):
        match = EQUIPMENT_PATTERN.match(raw_item)
        if not match:
            raise ValueError(f"Не удалось разобрать позицию оборудования: {raw_item!r}")
        qty = int(raw_qty)
        if qty <= 0:
            raise ValueError(f"Количество должно быть положительным: {raw_qty!r}")
        parsed.append(
            {
                "name": match.group("name").strip(),
                "category": match.group("category").strip(),
                "brand": match.group("brand").strip(),
                "sku": match.group("sku").strip(),
                "daily_price": float(match.group("price")),
                "quantity": qty,
            }
        )
    return parsed


def _seed_extra_catalog(conn):
    for sku, name, cat_name, brand_name, price, deposit, total_qty, avail_qty, desc in EXTRA_CATALOG_ITEMS:
        if conn.execute("SELECT 1 FROM equipment WHERE sku = ?", (sku,)).fetchone():
            continue
        cat_id = _get_or_create_category(conn, cat_name)
        brand_id = _get_or_create_brand(conn, brand_name)
        conn.execute(
            """
            INSERT INTO equipment
                (sku, name, category_id, brand_id, daily_price, deposit, total_qty, available_qty, description, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (sku, name, cat_id, brand_id, price, deposit, total_qty, avail_qty, desc),
        )


def _sync_available_qty_from_active_bookings(conn):
    """Adjust available_qty for imported items based on active bookings."""
    rows = conn.execute("SELECT id, total_qty FROM equipment").fetchall()
    for eq in rows:
        reserved = conn.execute(
            """
            SELECT COALESCE(SUM(bi.quantity), 0) AS qty
            FROM booking_items bi
            JOIN bookings b ON b.id = bi.booking_id
            WHERE bi.equipment_id = ? AND b.status IN ('Ожидание', 'Подтверждён', 'Выдан')
            """,
            (eq["id"],),
        ).fetchone()["qty"]
        if reserved > 0:
            new_avail = max(0, eq["total_qty"] - reserved)
            conn.execute(
                "UPDATE equipment SET available_qty = ? WHERE id = ?",
                (new_avail, eq["id"]),
            )


def run_migration(db_path=None, csv_path=None, reset=False, verbose=True):
    target_db = Path(db_path) if db_path is not None else config.DB_PATH
    source_csv = Path(csv_path) if csv_path is not None else config.RAW_CSV_PATH

    if reset and target_db.exists():
        target_db.unlink()

    conn = get_connection(target_db)
    raw_rows_count = 0
    bookings_created = 0
    items_created = 0

    try:
        init_schema(conn)
        seed_default_users(conn)

        client_role_id = conn.execute(
            "SELECT id FROM roles WHERE code = 'client'"
        ).fetchone()["id"]

        with open(source_csv, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                raw_rows_count += 1
                booking_code = f"BR-{row['BookingID'].strip()}"
                if conn.execute(
                    "SELECT 1 FROM bookings WHERE booking_code = ?", (booking_code,)
                ).fetchone():
                    continue

                phones = [p.strip() for p in row["CustomerPhone"].split(",") if p.strip()]
                user_id = _get_or_create_customer(
                    conn, row["Customer"].strip(), phones, client_role_id
                )
                pm_id = _get_or_create_payment_method(conn, row["PaymentMethod"].strip())
                parsed_items = _parse_equipment_cell(row["Equipment"], row["Quantities"])
                days = _rental_days(row["RentStart"].strip(), row["RentEnd"].strip())
                total_amount = sum(
                    item["daily_price"] * item["quantity"] * days for item in parsed_items
                )

                cur = conn.execute(
                    """
                    INSERT INTO bookings
                        (booking_code, user_id, booking_date, start_date, end_date,
                         delivery_address, payment_method_id, status, total_amount, comment)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        booking_code,
                        user_id,
                        row["BookingDate"].strip(),
                        row["RentStart"].strip(),
                        row["RentEnd"].strip(),
                        row["DeliveryAddress"].strip(),
                        pm_id,
                        row["Status"].strip(),
                        round(total_amount, 2),
                        "Импортировано из ненормализованной таблицы заказчика",
                    ),
                )
                booking_id = cur.lastrowid
                bookings_created += 1

                for item in parsed_items:
                    eq_id = _get_or_create_equipment(
                        conn,
                        item["sku"],
                        item["name"],
                        item["category"],
                        item["brand"],
                        item["daily_price"],
                    )
                    conn.execute(
                        """
                        INSERT INTO booking_items (booking_id, equipment_id, quantity, price_per_day)
                        VALUES (?, ?, ?, ?)
                        """,
                        (booking_id, eq_id, item["quantity"], item["daily_price"]),
                    )
                    items_created += 1

        _seed_extra_catalog(conn)
        if bookings_created > 0:
            _sync_available_qty_from_active_bookings(conn)
        conn.commit()
    finally:
        conn.close()

    status = check_db_connection(target_db)
    summary = {
        "raw_rows_read": raw_rows_count,
        "bookings_created": bookings_created,
        "booking_items_created": items_created,
        "db_status": status,
    }

    if verbose:
        print("=" * 64)
        print("МИГРАЦИЯ НЕНОРМАЛИЗОВАННЫХ ДАННЫХ В НОРМАЛИЗОВАННУЮ БД SQLITE")
        print("=" * 64)
        print(f"Источник CSV:      {source_csv}")
        print(f"База данных:       {status['db_path']}")
        print(f"Версия SQLite:     {status['sqlite_version']}")
        print(f"Внешние ключи:     {'ВКЛ' if status['foreign_keys_enabled'] else 'ВЫКЛ'}")
        print(f"Прочитано строк:   {raw_rows_count}")
        print(f"Создано заказов:   {bookings_created}")
        print(f"Создано позиций:   {items_created}")
        print("-" * 64)
        print(f"Таблиц в БД:       {status['table_count']}")
        for tbl, cnt in status["table_counts"].items():
            print(f"  - {tbl:<20} {cnt:>4} записей")
        print("=" * 64)
        print("Миграция завершена.")

    return summary


def main():
    parser = argparse.ArgumentParser(
        description="Миграция ненормализованных данных заказчика в SQLite."
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Пересоздать файл БД с нуля перед миграцией.",
    )
    args = parser.parse_args()
    run_migration(reset=args.reset, verbose=True)


if __name__ == "__main__":
    main()
