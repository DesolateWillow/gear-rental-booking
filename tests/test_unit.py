"""Unit-тесты для проверки миграции БД, авторизации, каталога, корзины и управления товарами."""

import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import services
from db import check_db_connection, get_connection
from migrations.migrate_raw_data import run_migration


class TestGearRentalUnits(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_rental.db"
        self.migration_summary = run_migration(db_path=self.db_path, verbose=False)
        self.conn = get_connection(self.db_path)

    def tearDown(self):
        self.conn.close()
        self.tmp_dir.cleanup()

    def test_migration_creates_ten_tables_and_imports_orders(self):
        status = check_db_connection(self.db_path)
        self.assertTrue(status["ok"])
        self.assertTrue(status["foreign_keys_enabled"])
        self.assertEqual(status["table_count"], 10)
        self.assertEqual(status["table_counts"]["bookings"], 6)
        self.assertEqual(status["table_counts"]["booking_items"], 13)
        self.assertGreaterEqual(status["table_counts"]["equipment"], 15)

    def test_migration_is_idempotent(self):
        second = run_migration(db_path=self.db_path, verbose=False)
        self.assertEqual(second["bookings_created"], 0)
        self.assertEqual(second["db_status"]["table_counts"]["bookings"], 6)

    def test_authenticate_user_success(self):
        user = services.authenticate_user(self.conn, "admin", "admin123")
        self.assertEqual(user["role_code"], "admin")
        self.assertEqual(user["username"], "admin")

    def test_authenticate_user_invalid_password(self):
        with self.assertRaises(services.AuthError):
            services.authenticate_user(self.conn, "client", "wrong_pass")

    def test_authenticate_user_empty_fields(self):
        with self.assertRaises(services.ValidationError):
            services.authenticate_user(self.conn, "  ", "")

    def test_catalog_cyrillic_search_filter_and_sort(self):
        # Поиск по кириллице без учёта регистра
        found = services.list_equipment(self.conn, search="камера")
        self.assertGreaterEqual(len(found), 2)
        for item in found:
            self.assertIn("камера", item["name"].lower())

        # Фильтр по категории "Звук"
        audio_cat = [c for c in services.list_categories(self.conn) if c["name"] == "Звук"][0]
        audio_items = services.list_equipment(self.conn, category_id=audio_cat["id"])
        self.assertGreaterEqual(len(audio_items), 3)
        self.assertTrue(all(i["category_name"] == "Звук" for i in audio_items))

        # Сортировка по возрастанию цены
        sorted_items = services.list_equipment(self.conn, sort_by="price_asc")
        prices = [i["daily_price"] for i in sorted_items]
        self.assertEqual(prices, sorted(prices))

    def test_add_to_cart_and_stock_overflow_validation(self):
        client = services.authenticate_user(self.conn, "client", "client123")
        item = services.list_equipment(self.conn, search="PH-104")[0]  # available_qty = 3

        cart = services.add_to_cart(self.conn, client["id"], item["id"], 2)
        self.assertEqual(cart["items_count"], 2)

        cart = services.add_to_cart(self.conn, client["id"], item["id"], 1)
        self.assertEqual(cart["items_count"], 3)

        # Превышение остатка
        with self.assertRaises(services.ValidationError):
            services.add_to_cart(self.conn, client["id"], item["id"], 1)

        # Некорректное количество
        with self.assertRaises(services.ValidationError):
            services.add_to_cart(self.conn, client["id"], item["id"], 0)

    def test_checkout_deducts_stock_and_cancel_restores_stock(self):
        client = services.authenticate_user(self.conn, "client", "client123")
        item = services.list_equipment(self.conn, search="AU-204")[0]
        initial_qty = item["available_qty"]
        pm_id = services.list_payment_methods(self.conn)[0]["id"]

        services.add_to_cart(self.conn, client["id"], item["id"], 2)
        booking = services.checkout_cart(
            self.conn,
            user_id=client["id"],
            start_date="2026-12-21",
            end_date="2026-12-23",
            delivery_address="ул. Тестовая, 1",
            payment_method_id=pm_id,
        )
        self.assertEqual(booking["total_amount"], item["daily_price"] * 2 * 3)
        after_checkout = services.get_equipment_by_id(self.conn, item["id"])
        self.assertEqual(after_checkout["available_qty"], initial_qty - 2)
        self.assertEqual(services.get_cart_count(self.conn, client["id"]), 0)

        # Отмена возвращает остаток
        cancelled = services.cancel_booking(self.conn, booking["id"], client["id"], "client")
        self.assertEqual(cancelled["status"], "Отменён")
        after_cancel = services.get_equipment_by_id(self.conn, item["id"])
        self.assertEqual(after_cancel["available_qty"], initial_qty)

    def test_update_equipment_validation_and_role_guard(self):
        item = services.list_equipment(self.conn, search="LT-304")[0]
        other = services.list_equipment(self.conn, search="PH-104")[0]

        payload = {
            "sku": item["sku"],
            "name": "LED-панель Godox SL-150W II",
            "category_id": item["category_id"],
            "brand_id": item["brand_id"],
            "daily_price": 1450,
            "deposit": 4500,
            "total_qty": 5,
            "available_qty": 4,
            "description": "Обновлённая модель",
            "is_active": "1",
        }

        # Обычный клиент не может менять товар
        with self.assertRaises(services.PermissionDeniedError):
            services.update_equipment(self.conn, "client", item["id"], payload)

        # Администратор успешно обновляет
        updated = services.update_equipment(self.conn, "admin", item["id"], payload)
        self.assertEqual(updated["name"], "LED-панель Godox SL-150W II")
        self.assertEqual(updated["daily_price"], 1450)

        # Дубликат артикула блокируется
        payload["sku"] = other["sku"]
        with self.assertRaises(services.ValidationError):
            services.update_equipment(self.conn, "admin", item["id"], payload)

        # Некорректный остаток (available > total) блокируется
        payload["sku"] = item["sku"]
        payload["total_qty"] = 2
        payload["available_qty"] = 5
        with self.assertRaises(services.ValidationError):
            services.update_equipment(self.conn, "admin", item["id"], payload)


if __name__ == "__main__":
    unittest.main()
