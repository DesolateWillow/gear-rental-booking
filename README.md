# GearRental

Веб-приложение для бронирования оборудования напрокат (фототехника, звук, свет, строительный инструмент).

## Стэк
- Python 3 + Flask
- SQLite 3 (10 таблиц, 3НФ, внешние ключи включены)
- HTML / CSS / Jinja2
- `unittest` для тестов

## База данных
Исходные данные лежат в `data/unnormalized_orders.csv`. Скрипт `migrations/migrate_raw_data.py` переносит их в нормализованную базу SQLite (`gear_rental.db`) с 10 таблицами:
- `roles` — роли (`admin`, `manager`, `client`)
- `users` — пользователи (пароли хранятся в виде хешей)
- `user_phones` — телефоны пользователей
- `categories` — категории оборудования
- `brands` — бренды
- `equipment` — каталог и остатки на складе
- `payment_methods` — способы оплаты
- `cart_items` — корзина
- `bookings` — заказы/бронирования
- `booking_items` — позиции заказов (связь M:N)

## Запуск
```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
.venv\Scripts\python.exe migrations\migrate_raw_data.py --reset
.venv\Scripts\python.exe app.py
```
После запуска открыть `http://127.0.0.1:5000`.

Тесты:
```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Тестовые аккаунты
| Роль | Логин | Пароль |
|---|---|---|
| Администратор | `admin` | `admin123` |
| Менеджер | `manager` | `manager123` |
| Клиент | `client` | `client123` |

## Что есть в системе
- Авторизация и регистрация клиентов
- Каталог с поиском (включая кириллицу), фильтрами по категории, бренду, наличию и сортировкой
- Корзина с проверкой остатков, оформление заказа, история и отмена своих броней
- Панель менеджера: все заказы, фильтр и смена статуса, правка остатков
- Панель администратора: редактирование заказов с пересчётом суммы, добавление/изменение/удаление товаров
- Обработка ошибок (неверный ввод, превышение остатка, страницы 403/404) и модальное окно подтверждения для неотвратимых действий
- Страница `/db-status` для проверки подключения к БД и таблиц

## Скриншоты
![Каталог и поиск](screenshots/catalog_search.png)
![Корзина](screenshots/cart.png)
![Панель администратора](screenshots/admin.png)
![ER-диаграмма](screenshots/er_diagram.png)

## Документы
- ТЗ: `docs/TZ.docx` (`docs/TZ.md`)
- Схемы (ER и 3 блок-схемы): `docs/diagrams/`
