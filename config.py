import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "gear_rental.db"
MIGRATIONS_DIR = BASE_DIR / "migrations"
RAW_CSV_PATH = BASE_DIR / "data" / "unnormalized_orders.csv"

SECRET_KEY = os.environ.get("GEAR_RENTAL_SECRET_KEY", "gear-rental-dev-secret-2026")

BOOKING_STATUSES = (
    "Ожидание",
    "Подтверждён",
    "Выдан",
    "Завершён",
    "Отменён",
)

ROLE_LABELS = {
    "admin": "Администратор",
    "manager": "Менеджер",
    "client": "Клиент",
}
