"""Blackbox-тесты веб-приложения GearRental через HTTP-клиент Flask."""

import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app import create_app


class TestGearRentalBlackbox(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "blackbox.db"
        self.app = create_app(db_path=self.db_path)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _login(self, username, password):
        return self.client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=True,
        )

    def test_login_invalid_and_valid(self):
        bad = self.client.post(
            "/login",
            data={"username": "client", "password": "wrong"},
            follow_redirects=True,
        )
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Неверный логин или пароль", bad.get_data(as_text=True))

        good = self._login("client", "client123")
        self.assertEqual(good.status_code, 200)
        self.assertIn("Каталог оборудования", good.get_data(as_text=True))
        self.assertIn("Волков Дмитрий", good.get_data(as_text=True))

    def test_register_new_client_flow(self):
        resp = self.client.post(
            "/register",
            data={
                "full_name": "Новиков Сергей",
                "username": "sergey_nov",
                "phone": "+7-999-111-2233",
                "password": "pass1234",
                "password_confirm": "pass1234",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Регистрация прошла успешно", resp.get_data(as_text=True))
        self.assertIn("Новиков Сергей", resp.get_data(as_text=True))

    def test_catalog_search_and_db_status_pages(self):
        resp = self.client.get("/catalog?q=камера&sort=price_desc&available=1")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("Canon EOS R6 II", body)
        self.assertIn("Sony A7 IV", body)

        db_resp = self.client.get("/db-status")
        self.assertEqual(db_resp.status_code, 200)
        self.assertIn("booking_items", db_resp.get_data(as_text=True))
        self.assertIn("10", db_resp.get_data(as_text=True))

    def test_unauthenticated_cart_redirects_to_login(self):
        resp = self.client.get("/cart", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login", resp.headers["Location"])

    def test_end_to_end_client_booking_and_cancel(self):
        self._login("client", "client123")

        # Добавляем товар в корзину (ID 7..17, найдём id через HTML ссылки или пробуем Canon PH-104)
        page = self.client.get("/catalog?q=PH-104").get_data(as_text=True)
        marker = 'name="equipment_id" value="'
        start_idx = page.index(marker) + len(marker)
        end_idx = page.index('"', start_idx)
        eq_id = page[start_idx:end_idx]

        add_resp = self.client.post(
            "/cart/add",
            data={"equipment_id": eq_id, "quantity": "1", "next": "/cart"},
            follow_redirects=True,
        )
        self.assertEqual(add_resp.status_code, 200)
        self.assertIn("Canon EOS R6 II", add_resp.get_data(as_text=True))

        # Оформление с неверными датами должно корректно обработаться без 500
        bad_checkout = self.client.post(
            "/checkout",
            data={
                "start_date": "2026-12-25",
                "end_date": "2026-12-20",
                "delivery_address": "ул. Арбат, 1",
                "payment_method_id": "1",
            },
        )
        self.assertEqual(bad_checkout.status_code, 400)
        self.assertIn("раньше даты начала", bad_checkout.get_data(as_text=True))

        # Успешное оформление
        ok_checkout = self.client.post(
            "/checkout",
            data={
                "start_date": "2026-12-22",
                "end_date": "2026-12-24",
                "delivery_address": "ул. Арбат, 1",
                "payment_method_id": "1",
                "comment": "Тестовый заказ",
            },
            follow_redirects=True,
        )
        self.assertEqual(ok_checkout.status_code, 200)
        self.assertIn("успешно оформлено", ok_checkout.get_data(as_text=True))
        self.assertIn("ул. Арбат, 1", ok_checkout.get_data(as_text=True))

    def test_exception_handling_404_403_and_bad_quantity(self):
        # 404 страница
        not_found = self.client.get("/no-such-page-here")
        self.assertEqual(not_found.status_code, 404)
        self.assertIn("Страница не найдена", not_found.get_data(as_text=True))

        # Клиенту запрещён доступ к /admin (403)
        self._login("client", "client123")
        forbidden = self.client.get("/admin")
        self.assertEqual(forbidden.status_code, 403)
        self.assertIn("Доступ запрещён", forbidden.get_data(as_text=True))

        # Нечисловое количество в корзине не роняет сервер
        bad_qty = self.client.post(
            "/cart/add",
            data={"equipment_id": "1", "quantity": "abc", "next": "/catalog"},
            follow_redirects=True,
        )
        self.assertEqual(bad_qty.status_code, 200)
        self.assertIn("целым положительным числом", bad_qty.get_data(as_text=True))

    def test_manager_panel_access_and_status_update(self):
        self._login("manager", "manager123")
        panel = self.client.get("/manager")
        self.assertEqual(panel.status_code, 200)
        self.assertIn("Панель менеджера", panel.get_data(as_text=True))

        upd = self.client.post(
            "/manager/bookings/6/status",
            data={"status": "Подтверждён"},
            follow_redirects=True,
        )
        self.assertEqual(upd.status_code, 200)
        self.assertIn("Подтверждён", upd.get_data(as_text=True))

    def test_admin_create_edit_and_delete_equipment(self):
        self._login("admin", "admin123")
        panel = self.client.get("/admin")
        self.assertEqual(panel.status_code, 200)
        self.assertIn("Панель администратора", panel.get_data(as_text=True))

        # Добавление нового товара
        created = self.client.post(
            "/admin/equipment/new",
            data={
                "sku": "TST-999",
                "name": "Тестовый стабилизатор DJI RS4",
                "category_id": "1",
                "brand_id": "1",
                "daily_price": "1900",
                "deposit": "6000",
                "total_qty": "2",
                "available_qty": "2",
                "description": "Проверка CRUD",
                "is_active": "1",
            },
            follow_redirects=True,
        )
        self.assertEqual(created.status_code, 200)
        html = created.get_data(as_text=True)
        self.assertIn("TST-999", html)

        # Найдём ID созданного товара в таблице, отредактируем и удалим его
        row_marker = "<td><strong>TST-999</strong></td>"
        pos = html.index(row_marker)
        marker = "/admin/equipment/"
        edit_pos = html.index(marker, pos)
        eq_id = html[edit_pos + len(marker): html.index("/edit", edit_pos)]

        edited = self.client.post(
            f"/admin/equipment/{eq_id}/edit",
            data={
                "sku": "TST-999",
                "name": "Тестовый стабилизатор DJI RS4 Pro",
                "category_id": "1",
                "brand_id": "1",
                "daily_price": "2100",
                "deposit": "6500",
                "total_qty": "3",
                "available_qty": "3",
                "description": "Проверка обновления",
                "is_active": "1",
            },
            follow_redirects=True,
        )
        self.assertEqual(edited.status_code, 200)
        self.assertIn("успешно обновлён", edited.get_data(as_text=True))
        self.assertIn("DJI RS4 Pro", edited.get_data(as_text=True))

        deleted = self.client.post(
            f"/admin/equipment/{eq_id}/delete",
            follow_redirects=True,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertIn("полностью удалено", deleted.get_data(as_text=True))

    def test_admin_can_edit_booking_items(self):
        self._login("admin", "admin123")
        from db import get_connection
        with self.app.app_context():
            conn = get_connection(self.db_path)
            booking = conn.execute("SELECT id, start_date, end_date, payment_method_id, delivery_address, status FROM bookings ORDER BY id LIMIT 1").fetchone()
            self.assertIsNotNone(booking)
            item = conn.execute("SELECT equipment_id, quantity FROM booking_items WHERE booking_id = ? ORDER BY id LIMIT 1", (booking["id"],)).fetchone()
            before = conn.execute("SELECT available_qty FROM equipment WHERE id = ?", (item["equipment_id"],)).fetchone()["available_qty"]
            conn.close()
        page = self.client.get(f"/admin/bookings/{booking['id']}/edit")
        self.assertEqual(page.status_code, 200)
        self.assertIn("item_quantity_", page.get_data(as_text=True))
        response = self.client.post(f"/admin/bookings/{booking['id']}/edit", data={
            "start_date": booking["start_date"], "end_date": booking["end_date"],
            "payment_method_id": str(booking["payment_method_id"]), "delivery_address": booking["delivery_address"],
            "status": booking["status"], "comment": "", f"item_quantity_{item['equipment_id']}": str(item["quantity"] + 1),
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            conn = get_connection(self.db_path)
            changed = conn.execute("SELECT quantity FROM booking_items WHERE booking_id = ? AND equipment_id = ?", (booking["id"], item["equipment_id"])).fetchone()
            after = conn.execute("SELECT available_qty FROM equipment WHERE id = ?", (item["equipment_id"],)).fetchone()["available_qty"]
            self.assertEqual(changed["quantity"], item["quantity"] + 1)
            if booking["status"] in ("Ожидание", "Подтверждён", "Выдан"):
                self.assertEqual(after, before - 1)
            else:
                self.assertEqual(after, before)
            conn.close()




if __name__ == "__main__":
    unittest.main()



