"""Сервисный слой приложения GearRental: бизнес-логика, валидация и работа с SQLite."""

import sqlite3
from datetime import date, datetime

from werkzeug.security import check_password_hash, generate_password_hash

import config


class AppError(Exception):
    """Базовое исключение прикладного уровня."""


class ValidationError(AppError):
    """Ошибка проверки пользовательского ввода."""


class AuthError(AppError):
    """Ошибка аутентификации."""


class PermissionDeniedError(AppError):
    """Недостаточно прав доступа."""


class NotFoundError(AppError):
    """Запрошенная сущность не найдена."""


class DatabaseError(AppError):
    """Ошибка работы с базой данных."""


SORT_OPTIONS = {
    "name_asc": "e.name ASC",
    "name_desc": "e.name DESC",
    "price_asc": "e.daily_price ASC, e.name ASC",
    "price_desc": "e.daily_price DESC, e.name ASC",
    "avail_desc": "e.available_qty DESC, e.name ASC",
}

ACTIVE_BOOKING_STATUSES = ("Ожидание", "Подтверждён", "Выдан")
INACTIVE_BOOKING_STATUSES = ("Завершён", "Отменён")


# Авторизация и пользователи

def authenticate_user(conn, username, password):
    """Проверка логина и пароля."""
    clean_username = (username or "").strip()
    clean_password = password or ""
    if not clean_username or not clean_password:
        raise ValidationError("Введите логин и пароль.")

    try:
        row = conn.execute(
            """
            SELECT u.id, u.username, u.password_hash, u.full_name,
                   r.code AS role_code, r.name AS role_name
            FROM users u
            JOIN roles r ON r.id = u.role_id
            WHERE u.username = ?
            """,
            (clean_username,),
        ).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError(f"Ошибка обращения к базе данных: {exc}") from exc

    if not row or not check_password_hash(row["password_hash"], clean_password):
        raise AuthError("Неверный логин или пароль.")

    return {
        "id": row["id"],
        "username": row["username"],
        "full_name": row["full_name"],
        "role_code": row["role_code"],
        "role_name": row["role_name"],
    }


def register_client(conn, username, password, full_name, phone):
    """Регистрация нового клиента с проверкой уникальности логина."""
    clean_username = (username or "").strip()
    clean_password = password or ""
    clean_name = (full_name or "").strip()
    clean_phone = (phone or "").strip()

    if not clean_username or not clean_password or not clean_name:
        raise ValidationError("Заполните ФИО, логин и пароль.")
    if len(clean_username) < 3:
        raise ValidationError("Логин должен содержать не менее 3 символов.")
    if len(clean_password) < 4:
        raise ValidationError("Пароль должен содержать не менее 4 символов.")

    try:
        role_row = conn.execute("SELECT id, name FROM roles WHERE code = 'client'").fetchone()
        if not role_row:
            raise DatabaseError("В базе данных не найдена роль 'client'.")

        existing = conn.execute(
            "SELECT 1 FROM users WHERE username = ?", (clean_username,)
        ).fetchone()
        if existing:
            raise ValidationError("Пользователь с таким логином уже существует.")

        cur = conn.execute(
            "INSERT INTO users (username, password_hash, full_name, role_id) VALUES (?, ?, ?, ?)",
            (clean_username, generate_password_hash(clean_password), clean_name, role_row["id"]),
        )
        user_id = cur.lastrowid
        if clean_phone:
            conn.execute(
                "INSERT OR IGNORE INTO user_phones (user_id, phone, is_primary) VALUES (?, ?, 1)",
                (user_id, clean_phone),
            )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ValidationError("Не удалось зарегистрировать пользователя: логин уже занят.") from exc
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка базы данных при регистрации: {exc}") from exc

    return {
        "id": user_id,
        "username": clean_username,
        "full_name": clean_name,
        "role_code": "client",
        "role_name": role_row["name"],
    }


def get_user_by_id(conn, user_id):
    row = conn.execute(
        """
        SELECT u.id, u.username, u.full_name, u.created_at,
               r.code AS role_code, r.name AS role_name
        FROM users u
        JOIN roles r ON r.id = u.role_id
        WHERE u.id = ?
        """,
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


# Справочники и каталог оборудования

def list_categories(conn):
    return [dict(r) for r in conn.execute("SELECT id, name, description FROM categories ORDER BY name").fetchall()]


def list_brands(conn):
    return [dict(r) for r in conn.execute("SELECT id, name, country FROM brands ORDER BY name").fetchall()]


def list_payment_methods(conn):
    return [dict(r) for r in conn.execute("SELECT id, name FROM payment_methods ORDER BY id").fetchall()]


def list_equipment(
    conn,
    search="",
    category_id=None,
    brand_id=None,
    only_available=False,
    sort_by="name_asc",
    include_inactive=False,
):
    """Возвращает каталог оборудования с поиском (в т.ч. кириллица), фильтрацией и сортировкой."""
    clauses = []
    params = []

    if not include_inactive:
        clauses.append("e.is_active = 1")

    clean_search = (search or "").strip().lower()
    if clean_search:
        like_value = f"%{clean_search}%"
        clauses.append(
            "(py_lower(e.name) LIKE ? OR py_lower(e.sku) LIKE ? "
            "OR py_lower(b.name) LIKE ? OR py_lower(c.name) LIKE ?)"
        )
        params.extend([like_value, like_value, like_value, like_value])

    if category_id:
        clauses.append("e.category_id = ?")
        params.append(int(category_id))

    if brand_id:
        clauses.append("e.brand_id = ?")
        params.append(int(brand_id))

    if only_available:
        clauses.append("e.available_qty > 0")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order_sql = SORT_OPTIONS.get(sort_by, SORT_OPTIONS["name_asc"])

    sql = f"""
        SELECT e.id, e.sku, e.name, e.category_id, c.name AS category_name,
               e.brand_id, b.name AS brand_name, e.daily_price, e.deposit,
               e.total_qty, e.available_qty, e.description, e.is_active
        FROM equipment e
        JOIN categories c ON c.id = e.category_id
        JOIN brands b ON b.id = e.brand_id
        {where_sql}
        ORDER BY {order_sql}
    """
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def get_equipment_by_id(conn, equipment_id):
    row = conn.execute(
        """
        SELECT e.id, e.sku, e.name, e.category_id, c.name AS category_name,
               e.brand_id, b.name AS brand_name, e.daily_price, e.deposit,
               e.total_qty, e.available_qty, e.description, e.is_active
        FROM equipment e
        JOIN categories c ON c.id = e.category_id
        JOIN brands b ON b.id = e.brand_id
        WHERE e.id = ?
        """,
        (equipment_id,),
    ).fetchone()
    if not row:
        raise NotFoundError("Оборудование не найдено.")
    return dict(row)


# Вспомогательные функции работы с датами

def parse_rental_dates(start_date_str, end_date_str):
    """Проверяет даты аренды и возвращает (start_date, end_date, rental_days)."""
    try:
        start = date.fromisoformat((start_date_str or "").strip())
        end = date.fromisoformat((end_date_str or "").strip())
    except ValueError as exc:
        raise ValidationError("Укажите корректные даты аренды в формате ГГГГ-ММ-ДД.") from exc

    if end < start:
        raise ValidationError("Дата окончания аренды не может быть раньше даты начала.")

    rental_days = (end - start).days + 1
    return start.isoformat(), end.isoformat(), rental_days


# Корзина пользователя

def add_to_cart(conn, user_id, equipment_id, quantity=1):
    """Добавление оборудования в корзину с проверкой остатков."""
    if not user_id:
        raise AuthError("Для добавления товара в корзину необходимо войти в систему.")

    try:
        qty = int(quantity)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Количество должно быть целым положительным числом.") from exc

    if qty <= 0:
        raise ValidationError("Количество должно быть больше нуля.")

    equipment = get_equipment_by_id(conn, equipment_id)
    if not equipment["is_active"] or equipment["available_qty"] <= 0:
        raise ValidationError(
            f"Позиция «{equipment['name']}» сейчас недоступна для бронирования."
        )

    existing = conn.execute(
        "SELECT id, quantity FROM cart_items WHERE user_id = ? AND equipment_id = ?",
        (user_id, equipment_id),
    ).fetchone()
    new_qty = (existing["quantity"] if existing else 0) + qty

    if new_qty > equipment["available_qty"]:
        raise ValidationError(
            f"Недостаточно товара «{equipment['name']}» на складе: "
            f"доступно {equipment['available_qty']} шт., запрошено всего {new_qty} шт."
        )

    try:
        if existing:
            conn.execute(
                "UPDATE cart_items SET quantity = ? WHERE id = ?",
                (new_qty, existing["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO cart_items (user_id, equipment_id, quantity) VALUES (?, ?, ?)",
                (user_id, equipment_id, new_qty),
            )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка при обновлении корзины: {exc}") from exc

    return get_cart(conn, user_id)


def update_cart_item(conn, user_id, equipment_id, quantity):
    try:
        qty = int(quantity)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Количество должно быть целым числом.") from exc

    if qty < 0:
        raise ValidationError("Количество не может быть отрицательным.")

    if qty == 0:
        return remove_from_cart(conn, user_id, equipment_id)

    equipment = get_equipment_by_id(conn, equipment_id)
    if not equipment["is_active"]:
        raise ValidationError(f"Позиция «{equipment['name']}» снята с проката.")
    if qty > equipment["available_qty"]:
        raise ValidationError(
            f"Для «{equipment['name']}» доступно только {equipment['available_qty']} шт."
        )

    existing = conn.execute(
        "SELECT id FROM cart_items WHERE user_id = ? AND equipment_id = ?",
        (user_id, equipment_id),
    ).fetchone()
    if not existing:
        raise NotFoundError("Позиция не найдена в корзине.")

    conn.execute("UPDATE cart_items SET quantity = ? WHERE id = ?", (qty, existing["id"]))
    conn.commit()
    return get_cart(conn, user_id)


def remove_from_cart(conn, user_id, equipment_id):
    conn.execute(
        "DELETE FROM cart_items WHERE user_id = ? AND equipment_id = ?",
        (user_id, equipment_id),
    )
    conn.commit()
    return get_cart(conn, user_id)


def clear_cart(conn, user_id):
    conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
    conn.commit()


def get_cart(conn, user_id):
    if not user_id:
        return {"items": [], "daily_total": 0.0, "total_deposit": 0.0, "items_count": 0}

    rows = conn.execute(
        """
        SELECT ci.id, ci.equipment_id, ci.quantity, ci.added_at,
               e.sku, e.name, e.daily_price, e.deposit, e.available_qty, e.is_active,
               c.name AS category_name, b.name AS brand_name
        FROM cart_items ci
        JOIN equipment e ON e.id = ci.equipment_id
        JOIN categories c ON c.id = e.category_id
        JOIN brands b ON b.id = e.brand_id
        WHERE ci.user_id = ?
        ORDER BY ci.added_at DESC, ci.id DESC
        """,
        (user_id,),
    ).fetchall()

    items = []
    daily_total = 0.0
    total_deposit = 0.0
    items_count = 0
    for r in rows:
        item = dict(r)
        item["line_daily_total"] = round(item["daily_price"] * item["quantity"], 2)
        item["line_deposit"] = round(item["deposit"] * item["quantity"], 2)
        daily_total += item["line_daily_total"]
        total_deposit += item["line_deposit"]
        items_count += item["quantity"]
        items.append(item)

    return {
        "items": items,
        "daily_total": round(daily_total, 2),
        "total_deposit": round(total_deposit, 2),
        "items_count": items_count,
    }


def get_cart_count(conn, user_id):
    if not user_id:
        return 0
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity), 0) AS cnt FROM cart_items WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return int(row["cnt"])


# Оформление и просмотр бронирований

def _generate_booking_code(conn):
    year = datetime.now().year
    row = conn.execute("SELECT COALESCE(MAX(id), 0) + 101 AS next_num FROM bookings").fetchone()
    next_num = int(row["next_num"])
    code = f"BR-{year}-{next_num:04d}"
    while conn.execute("SELECT 1 FROM bookings WHERE booking_code = ?", (code,)).fetchone():
        next_num += 1
        code = f"BR-{year}-{next_num:04d}"
    return code


def checkout_cart(conn, user_id, start_date, end_date, delivery_address, payment_method_id, comment=""):
    """Оформляет бронирование из корзины в рамках транзакции с проверкой остатков."""
    if not user_id:
        raise AuthError("Войдите в систему, чтобы оформить бронирование.")

    clean_start, clean_end, rental_days = parse_rental_dates(start_date, end_date)
    clean_address = (delivery_address or "").strip()
    if not clean_address:
        raise ValidationError("Укажите адрес доставки или пункт самовывоза.")

    try:
        pm_id = int(payment_method_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Выберите корректный способ оплаты.") from exc

    pm_row = conn.execute("SELECT id FROM payment_methods WHERE id = ?", (pm_id,)).fetchone()
    if not pm_row:
        raise ValidationError("Выбранный способ оплаты не найден.")

    cart = get_cart(conn, user_id)
    if not cart["items"]:
        raise ValidationError("Корзина пуста — добавьте оборудование перед оформлением.")

    total_amount = round(cart["daily_total"] * rental_days, 2)
    booking_code = _generate_booking_code(conn)
    today_str = date.today().isoformat()

    try:
        for item in cart["items"]:
            fresh = conn.execute(
                "SELECT name, available_qty, is_active FROM equipment WHERE id = ?",
                (item["equipment_id"],),
            ).fetchone()
            if not fresh or not fresh["is_active"]:
                raise ValidationError(f"Позиция «{item['name']}» больше недоступна.")
            if fresh["available_qty"] < item["quantity"]:
                raise ValidationError(
                    f"Недостаточный остаток для «{fresh['name']}»: "
                    f"доступно {fresh['available_qty']} шт., в корзине {item['quantity']} шт."
                )

        cur = conn.execute(
            """
            INSERT INTO bookings
                (booking_code, user_id, booking_date, start_date, end_date,
                 delivery_address, payment_method_id, status, total_amount, comment)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Ожидание', ?, ?)
            """,
            (
                booking_code,
                user_id,
                today_str,
                clean_start,
                clean_end,
                clean_address,
                pm_id,
                total_amount,
                (comment or "").strip(),
            ),
        )
        booking_id = cur.lastrowid

        for item in cart["items"]:
            conn.execute(
                """
                INSERT INTO booking_items (booking_id, equipment_id, quantity, price_per_day)
                VALUES (?, ?, ?, ?)
                """,
                (booking_id, item["equipment_id"], item["quantity"], item["daily_price"]),
            )
            conn.execute(
                "UPDATE equipment SET available_qty = available_qty - ? WHERE id = ?",
                (item["quantity"], item["equipment_id"]),
            )

        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
        conn.commit()
    except ValidationError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка сохранения бронирования: {exc}") from exc

    return get_booking_details(conn, booking_id)


def _attach_booking_items(conn, booking_rows):
    result = []
    for row in booking_rows:
        b = dict(row)
        items = conn.execute(
            """
            SELECT bi.id, bi.equipment_id, bi.quantity, bi.price_per_day,
                   e.sku, e.name AS equipment_name, c.name AS category_name
            FROM booking_items bi
            JOIN equipment e ON e.id = bi.equipment_id
            JOIN categories c ON c.id = e.category_id
            WHERE bi.booking_id = ?
            ORDER BY bi.id
            """,
            (b["id"],),
        ).fetchall()
        b["items"] = [dict(i) for i in items]
        try:
            start = date.fromisoformat(b["start_date"])
            end = date.fromisoformat(b["end_date"])
            b["rental_days"] = max(1, (end - start).days + 1)
        except ValueError:
            b["rental_days"] = 1
        result.append(b)
    return result


def get_booking_details(conn, booking_id):
    row = conn.execute(
        """
        SELECT b.*, u.full_name AS customer_name, u.username AS customer_username,
               pm.name AS payment_method_name
        FROM bookings b
        JOIN users u ON u.id = b.user_id
        JOIN payment_methods pm ON pm.id = b.payment_method_id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if not row:
        raise NotFoundError("Бронирование не найдено.")
    return _attach_booking_items(conn, [row])[0]


def list_user_bookings(conn, user_id):
    rows = conn.execute(
        """
        SELECT b.*, u.full_name AS customer_name, u.username AS customer_username,
               pm.name AS payment_method_name
        FROM bookings b
        JOIN users u ON u.id = b.user_id
        JOIN payment_methods pm ON pm.id = b.payment_method_id
        WHERE b.user_id = ?
        ORDER BY b.id DESC
        """,
        (user_id,),
    ).fetchall()
    return _attach_booking_items(conn, rows)


def _restore_stock_for_booking(conn, booking_id):
    items = conn.execute(
        "SELECT equipment_id, quantity FROM booking_items WHERE booking_id = ?",
        (booking_id,),
    ).fetchall()
    for item in items:
        conn.execute(
            """
            UPDATE equipment
            SET available_qty = MIN(total_qty, available_qty + ?)
            WHERE id = ?
            """,
            (item["quantity"], item["equipment_id"]),
        )


def _reserve_stock_for_booking(conn, booking_id):
    items = conn.execute(
        """
        SELECT bi.equipment_id, bi.quantity, e.name, e.available_qty
        FROM booking_items bi
        JOIN equipment e ON e.id = bi.equipment_id
        WHERE bi.booking_id = ?
        """,
        (booking_id,),
    ).fetchall()
    for item in items:
        if item["available_qty"] < item["quantity"]:
            raise ValidationError(
                f"Недостаточно остатка для повторной активации «{item['name']}»: "
                f"доступно {item['available_qty']} шт., требуется {item['quantity']} шт."
            )
    for item in items:
        conn.execute(
            "UPDATE equipment SET available_qty = available_qty - ? WHERE id = ?",
            (item["quantity"], item["equipment_id"]),
        )


def cancel_booking(conn, booking_id, actor_user_id, actor_role):
    booking = get_booking_details(conn, booking_id)
    if actor_role == "client":
        if booking["user_id"] != actor_user_id:
            raise PermissionDeniedError("Вы не можете отменить чужое бронирование.")
        if booking["status"] not in ("Ожидание", "Подтверждён"):
            raise ValidationError("Отменить можно только заказ в статусе «Ожидание» или «Подтверждён».")
    elif actor_role in ("manager", "admin"):
        if booking["status"] == "Завершён":
            raise ValidationError("Нельзя отменить уже завершённое бронирование.")
    else:
        raise PermissionDeniedError("Недостаточно прав для отмены бронирования.")

    if booking["status"] == "Отменён":
        raise ValidationError("Бронирование уже отменено.")

    try:
        if booking["status"] in ACTIVE_BOOKING_STATUSES:
            _restore_stock_for_booking(conn, booking_id)
        conn.execute("UPDATE bookings SET status = 'Отменён' WHERE id = ?", (booking_id,))
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка при отмене бронирования: {exc}") from exc

    return get_booking_details(conn, booking_id)


# Функционал менеджера и администратора

def list_all_bookings(conn, status_filter=""):
    clauses = []
    params = []
    clean_status = (status_filter or "").strip()
    if clean_status and clean_status in config.BOOKING_STATUSES:
        clauses.append("b.status = ?")
        params.append(clean_status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT b.*, u.full_name AS customer_name, u.username AS customer_username,
               pm.name AS payment_method_name
        FROM bookings b
        JOIN users u ON u.id = b.user_id
        JOIN payment_methods pm ON pm.id = b.payment_method_id
        {where_sql}
        ORDER BY b.id DESC
        """,
        params,
    ).fetchall()
    return _attach_booking_items(conn, rows)


def _apply_status_transition(conn, booking_id, old_status, new_status):
    """Корректирует складские остатки при смене статуса между активным и неактивным."""
    if new_status not in config.BOOKING_STATUSES:
        raise ValidationError(f"Недопустимый статус бронирования: {new_status}")

    was_active = old_status in ACTIVE_BOOKING_STATUSES
    now_active = new_status in ACTIVE_BOOKING_STATUSES
    if was_active and not now_active:
        _restore_stock_for_booking(conn, booking_id)
    elif not was_active and now_active:
        _reserve_stock_for_booking(conn, booking_id)


def update_booking_status(conn, actor_role, booking_id, new_status, comment=None):
    if actor_role not in ("manager", "admin"):
        raise PermissionDeniedError("Изменять статус заказов могут только менеджер и администратор.")

    booking = get_booking_details(conn, booking_id)
    try:
        _apply_status_transition(conn, booking_id, booking["status"], new_status)
        if comment is not None:
            conn.execute(
                "UPDATE bookings SET status = ?, comment = ? WHERE id = ?",
                (new_status, comment.strip(), booking_id),
            )
        else:
            conn.execute(
                "UPDATE bookings SET status = ? WHERE id = ?",
                (new_status, booking_id),
            )
        conn.commit()
    except ValidationError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка обновления статуса бронирования: {exc}") from exc

    return get_booking_details(conn, booking_id)


def update_booking_admin(conn, actor_role, booking_id, start_date, end_date, delivery_address, payment_method_id, status, comment="", items=None):
    if actor_role != "admin":
        raise PermissionDeniedError("Full booking editing is admin-only.")
    booking = get_booking_details(conn, booking_id)
    clean_start, clean_end, rental_days = parse_rental_dates(start_date, end_date)
    address = (delivery_address or "").strip()
    if not address:
        raise ValidationError("Delivery address cannot be empty.")
    try:
        pm_id = int(payment_method_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Choose a valid payment method.") from exc
    if not conn.execute("SELECT 1 FROM payment_methods WHERE id = ?", (pm_id,)).fetchone():
        raise ValidationError("Payment method not found.")
    old = {item["equipment_id"]: item["quantity"] for item in booking["items"]}
    desired = dict(old)
    equipment = {}
    if items is not None:
        desired = {}
        for entry in items:
            try:
                eid, qty = int(entry["equipment_id"]), int(entry["quantity"])
            except (TypeError, ValueError, KeyError) as exc:
                raise ValidationError("Invalid booking item or quantity.") from exc
            if eid < 1 or qty < 1:
                raise ValidationError("Quantity must be greater than zero.")
            desired[eid] = desired.get(eid, 0) + qty
        if not desired:
            raise ValidationError("A booking must contain at least one item.")
        for eid in desired:
            row = conn.execute("SELECT id, name, daily_price, available_qty, is_active FROM equipment WHERE id = ?", (eid,)).fetchone()
            if not row:
                raise ValidationError("Equipment not found.")
            equipment[eid] = dict(row)
        for eid in set(old) - set(equipment):
            row = conn.execute("SELECT id, name, daily_price, available_qty, is_active FROM equipment WHERE id = ?", (eid,)).fetchone()
            if not row:
                raise ValidationError("Equipment not found.")
            equipment[eid] = dict(row)

    try:
        _apply_status_transition(conn, booking_id, booking["status"], status)
        active = status in ACTIVE_BOOKING_STATUSES
        if items is not None:
            for eid in set(old) | set(desired):
                delta = desired.get(eid, 0) - old.get(eid, 0)
                if active and delta > 0 and (not equipment[eid]["is_active"] or equipment[eid]["available_qty"] < delta):
                    raise ValidationError("Insufficient available equipment for this booking.")
                if active and delta:
                    conn.execute("UPDATE equipment SET available_qty = MIN(total_qty, available_qty - ?) WHERE id = ?", (delta, eid))
            conn.execute("DELETE FROM booking_items WHERE booking_id = ?", (booking_id,))
            for eid, qty in desired.items():
                conn.execute("INSERT INTO booking_items (booking_id, equipment_id, quantity, price_per_day) VALUES (?, ?, ?, ?)", (booking_id, eid, qty, equipment[eid]["daily_price"]))
            daily = sum(equipment[eid]["daily_price"] * qty for eid, qty in desired.items())
        else:
            daily = sum(item["price_per_day"] * item["quantity"] for item in booking["items"])
        conn.execute("UPDATE bookings SET start_date=?, end_date=?, delivery_address=?, payment_method_id=?, status=?, total_amount=?, comment=? WHERE id=?", (clean_start, clean_end, address, pm_id, status, round(daily * rental_days, 2), (comment or "").strip(), booking_id))
        conn.commit()
    except ValidationError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Error saving booking: {exc}") from exc
    return get_booking_details(conn, booking_id)

def _validate_equipment_payload(conn, data, exclude_id=None):
    sku = (data.get("sku") or "").strip().upper()
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip()

    if not sku or not name:
        raise ValidationError("Заполните обязательные поля: артикул и название оборудования.")

    try:
        category_id = int(data.get("category_id"))
        brand_id = int(data.get("brand_id"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Выберите корректные категорию и бренд.") from exc

    if not conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone():
        raise ValidationError("Выбранная категория не существует.")
    if not conn.execute("SELECT 1 FROM brands WHERE id = ?", (brand_id,)).fetchone():
        raise ValidationError("Выбранный бренд не существует.")

    try:
        daily_price = float(str(data.get("daily_price", "")).replace(",", "."))
        deposit = float(str(data.get("deposit", 0) or 0).replace(",", "."))
        total_qty = int(data.get("total_qty"))
        available_qty = int(data.get("available_qty"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Цена, залог и количество должны быть корректными числами.") from exc

    if daily_price <= 0:
        raise ValidationError("Цена аренды за сутки должна быть больше нуля.")
    if deposit < 0:
        raise ValidationError("Залог не может быть отрицательным.")
    if total_qty < 0 or available_qty < 0:
        raise ValidationError("Количество на складе не может быть отрицательным.")
    if available_qty > total_qty:
        raise ValidationError("Доступное количество не может превышать общее количество.")

    if exclude_id is None:
        dup = conn.execute("SELECT 1 FROM equipment WHERE sku = ?", (sku,)).fetchone()
    else:
        dup = conn.execute(
            "SELECT 1 FROM equipment WHERE sku = ? AND id != ?", (sku, exclude_id)
        ).fetchone()
    if dup:
        raise ValidationError(f"Артикул «{sku}» уже используется другим товаром.")

    is_active = 1 if str(data.get("is_active", "1")) in ("1", "true", "on", "True") else 0

    return {
        "sku": sku,
        "name": name,
        "category_id": category_id,
        "brand_id": brand_id,
        "daily_price": round(daily_price, 2),
        "deposit": round(deposit, 2),
        "total_qty": total_qty,
        "available_qty": available_qty,
        "description": description,
        "is_active": is_active,
    }


def create_equipment(conn, actor_role, data):
    if actor_role != "admin":
        raise PermissionDeniedError("Добавлять оборудование может только администратор.")

    clean = _validate_equipment_payload(conn, data)
    try:
        cur = conn.execute(
            """
            INSERT INTO equipment
                (sku, name, category_id, brand_id, daily_price, deposit,
                 total_qty, available_qty, description, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean["sku"],
                clean["name"],
                clean["category_id"],
                clean["brand_id"],
                clean["daily_price"],
                clean["deposit"],
                clean["total_qty"],
                clean["available_qty"],
                clean["description"],
                clean["is_active"],
            ),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ValidationError("Не удалось добавить товар: дублирующийся артикул или ошибка ограничений.") from exc
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка при добавлении оборудования: {exc}") from exc

    return get_equipment_by_id(conn, cur.lastrowid)


def update_equipment(conn, actor_role, equipment_id, data):
    """Полное обновление карточки оборудования."""
    if actor_role != "admin":
        raise PermissionDeniedError("Недостаточно прав: редактирование товара доступно только администратору.")

    get_equipment_by_id(conn, equipment_id)  # бросает NotFoundError если не существует
    clean = _validate_equipment_payload(conn, data, exclude_id=equipment_id)

    try:
        conn.execute(
            """
            UPDATE equipment
            SET sku = ?, name = ?, category_id = ?, brand_id = ?, daily_price = ?,
                deposit = ?, total_qty = ?, available_qty = ?, description = ?, is_active = ?
            WHERE id = ?
            """,
            (
                clean["sku"],
                clean["name"],
                clean["category_id"],
                clean["brand_id"],
                clean["daily_price"],
                clean["deposit"],
                clean["total_qty"],
                clean["available_qty"],
                clean["description"],
                clean["is_active"],
                equipment_id,
            ),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ValidationError("Артикул уже используется или нарушено ограничение целостности.") from exc
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка при обновлении оборудования: {exc}") from exc

    return get_equipment_by_id(conn, equipment_id)


def update_equipment_stock(conn, actor_role, equipment_id, total_qty, available_qty):
    """Корректировка складских остатков менеджером или администратором."""
    if actor_role not in ("manager", "admin"):
        raise PermissionDeniedError("Недостаточно прав для изменения остатков.")

    get_equipment_by_id(conn, equipment_id)
    try:
        total = int(total_qty)
        avail = int(available_qty)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Остатки должны быть целыми числами.") from exc

    if total < 0 or avail < 0:
        raise ValidationError("Остатки не могут быть отрицательными.")
    if avail > total:
        raise ValidationError("Доступное количество не может превышать общее.")

    conn.execute(
        "UPDATE equipment SET total_qty = ?, available_qty = ? WHERE id = ?",
        (total, avail, equipment_id),
    )
    conn.commit()
    return get_equipment_by_id(conn, equipment_id)


def delete_equipment(conn, actor_role, equipment_id):
    """Удаляет оборудование или безопасно деактивирует, если оно участвует в заказах."""
    if actor_role != "admin":
        raise PermissionDeniedError("Удаление оборудования доступно только администратору.")

    equipment = get_equipment_by_id(conn, equipment_id)
    used_in_orders = conn.execute(
        "SELECT COUNT(*) AS cnt FROM booking_items WHERE equipment_id = ?",
        (equipment_id,),
    ).fetchone()["cnt"]

    try:
        if used_in_orders > 0:
            conn.execute("UPDATE equipment SET is_active = 0 WHERE id = ?", (equipment_id,))
            conn.commit()
            return ("deactivated", equipment["name"])
        conn.execute("DELETE FROM equipment WHERE id = ?", (equipment_id,))
        conn.commit()
        return ("deleted", equipment["name"])
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Ошибка при удалении оборудования: {exc}") from exc
