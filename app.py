"""Веб-приложение GearRental — бронирование оборудования напрокат (Flask + SQLite3)."""

import sqlite3
from datetime import date, timedelta
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import config
import services
from db import check_db_connection, get_connection
from migrations.migrate_raw_data import run_migration


def create_app(db_path=None):
    app = Flask(__name__)
    app.secret_key = config.SECRET_KEY
    app.config["DB_PATH"] = Path(db_path) if db_path is not None else config.DB_PATH

    # Автоматическая инициализация и миграция при первом запуске
    if not app.config["DB_PATH"].exists():
        run_migration(db_path=app.config["DB_PATH"], verbose=False)

    def get_db():
        if "db" not in g:
            g.db = get_connection(app.config["DB_PATH"])
        return g.db

    @app.teardown_appcontext
    def close_db(exc=None):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    def current_user():
        user_id = session.get("user_id")
        if not user_id:
            return None
        user = services.get_user_by_id(get_db(), user_id)
        if not user:
            session.clear()
            return None
        return user

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user():
                flash("Для выполнения этого действия необходимо войти в систему.", "warning")
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    def roles_required(*allowed_roles):
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                user = current_user()
                if not user:
                    flash("Для доступа к разделу необходимо войти в систему.", "warning")
                    return redirect(url_for("login"))
                if user["role_code"] not in allowed_roles:
                    abort(403)
                return view(*args, **kwargs)
            return wrapped
        return decorator

    @app.context_processor
    def inject_globals():
        user = current_user()
        cart_count = services.get_cart_count(get_db(), user["id"]) if user else 0
        return {
            "current_user": user,
            "cart_count": cart_count,
            "booking_statuses": config.BOOKING_STATUSES,
        }

    # ------------------------------------------------------------------
    # Основные страницы и авторизация
    # ------------------------------------------------------------------

    @app.route("/")
    def index():
        return redirect(url_for("catalog"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            try:
                user = services.authenticate_user(get_db(), username, password)
            except services.AppError as exc:
                flash(str(exc), "danger")
                return render_template("login.html", username=username), 400

            session.clear()
            session["user_id"] = user["id"]
            session["role_code"] = user["role_code"]
            flash(f"Добро пожаловать, {user['full_name']}!", "success")
            if user["role_code"] == "admin":
                return redirect(url_for("admin_panel"))
            if user["role_code"] == "manager":
                return redirect(url_for("manager_panel"))
            return redirect(url_for("catalog"))

        return render_template("login.html", username="")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            form = request.form
            if form.get("password", "") != form.get("password_confirm", ""):
                flash("Пароли не совпадают.", "danger")
                return render_template("register.html", form=form), 400
            try:
                user = services.register_client(
                    get_db(),
                    username=form.get("username", ""),
                    password=form.get("password", ""),
                    full_name=form.get("full_name", ""),
                    phone=form.get("phone", ""),
                )
            except services.AppError as exc:
                flash(str(exc), "danger")
                return render_template("register.html", form=form), 400

            session.clear()
            session["user_id"] = user["id"]
            session["role_code"] = user["role_code"]
            flash("Регистрация прошла успешно! Добро пожаловать в GearRental.", "success")
            return redirect(url_for("catalog"))

        return render_template("register.html", form={})

    @app.route("/logout")
    def logout():
        session.clear()
        flash("Вы вышли из учётной записи.", "info")
        return redirect(url_for("login"))

    # ------------------------------------------------------------------
    # Каталог оборудования (поиск, фильтрация, сортировка)
    # ------------------------------------------------------------------

    @app.route("/catalog")
    def catalog():
        conn = get_db()
        search = request.args.get("q", "").strip()
        category_raw = request.args.get("category", "").strip()
        brand_raw = request.args.get("brand", "").strip()
        sort_by = request.args.get("sort", "name_asc").strip()
        only_available = request.args.get("available") == "1"

        category_id = int(category_raw) if category_raw.isdigit() else None
        brand_id = int(brand_raw) if brand_raw.isdigit() else None

        items = services.list_equipment(
            conn,
            search=search,
            category_id=category_id,
            brand_id=brand_id,
            only_available=only_available,
            sort_by=sort_by,
        )
        return render_template(
            "catalog.html",
            items=items,
            categories=services.list_categories(conn),
            brands=services.list_brands(conn),
            filters={
                "q": search,
                "category": category_raw,
                "brand": brand_raw,
                "sort": sort_by,
                "available": only_available,
            },
        )

    @app.route("/equipment/<int:equipment_id>")
    def equipment_detail(equipment_id):
        try:
            item = services.get_equipment_by_id(get_db(), equipment_id)
        except services.NotFoundError:
            abort(404)
        return render_template("equipment_detail.html", item=item)

    # ------------------------------------------------------------------
    # Корзина и оформление бронирования
    # ------------------------------------------------------------------

    @app.route("/cart")
    @login_required
    def cart_view():
        conn = get_db()
        user = current_user()
        cart = services.get_cart(conn, user["id"])
        default_start = (date.today() + timedelta(days=1)).isoformat()
        default_end = (date.today() + timedelta(days=2)).isoformat()
        return render_template(
            "cart.html",
            cart=cart,
            payment_methods=services.list_payment_methods(conn),
            form={},
            default_start=default_start,
            default_end=default_end,
        )

    @app.route("/cart/add", methods=["POST"])
    @login_required
    def cart_add():
        user = current_user()
        equipment_id_raw = request.form.get("equipment_id", "")
        quantity_raw = request.form.get("quantity", "1")
        next_url = request.form.get("next") or url_for("catalog")
        if not next_url.startswith("/"):
            next_url = url_for("catalog")

        try:
            equipment_id = int(equipment_id_raw)
            services.add_to_cart(get_db(), user["id"], equipment_id, quantity_raw)
            flash("Оборудование добавлено в корзину.", "success")
        except ValueError:
            flash("Некорректный идентификатор или количество товара.", "danger")
        except services.AppError as exc:
            flash(str(exc), "warning")
        return redirect(next_url)

    @app.route("/cart/update", methods=["POST"])
    @login_required
    def cart_update():
        user = current_user()
        try:
            equipment_id = int(request.form.get("equipment_id", ""))
            quantity = request.form.get("quantity", "")
            services.update_cart_item(get_db(), user["id"], equipment_id, quantity)
            flash("Количество в корзине обновлено.", "success")
        except ValueError:
            flash("Некорректное значение количества.", "danger")
        except services.AppError as exc:
            flash(str(exc), "warning")
        return redirect(url_for("cart_view"))

    @app.route("/cart/remove", methods=["POST"])
    @login_required
    def cart_remove():
        user = current_user()
        try:
            equipment_id = int(request.form.get("equipment_id", ""))
            services.remove_from_cart(get_db(), user["id"], equipment_id)
            flash("Позиция удалена из корзины.", "info")
        except ValueError:
            flash("Некорректный идентификатор позиции.", "danger")
        return redirect(url_for("cart_view"))

    @app.route("/cart/clear", methods=["POST"])
    @login_required
    def cart_clear():
        services.clear_cart(get_db(), current_user()["id"])
        flash("Корзина очищена.", "info")
        return redirect(url_for("cart_view"))

    @app.route("/checkout", methods=["POST"])
    @login_required
    def checkout():
        conn = get_db()
        user = current_user()
        form = request.form
        try:
            booking = services.checkout_cart(
                conn,
                user_id=user["id"],
                start_date=form.get("start_date", ""),
                end_date=form.get("end_date", ""),
                delivery_address=form.get("delivery_address", ""),
                payment_method_id=form.get("payment_method_id", ""),
                comment=form.get("comment", ""),
            )
        except services.AppError as exc:
            flash(str(exc), "danger")
            cart = services.get_cart(conn, user["id"])
            return (
                render_template(
                    "cart.html",
                    cart=cart,
                    payment_methods=services.list_payment_methods(conn),
                    form=form,
                    default_start=(date.today() + timedelta(days=1)).isoformat(),
                    default_end=(date.today() + timedelta(days=2)).isoformat(),
                ),
                400,
            )

        flash(
            f"Бронирование {booking['booking_code']} успешно оформлено на сумму {booking['total_amount']:.0f} ₽!",
            "success",
        )
        return redirect(url_for("my_bookings"))

    # ------------------------------------------------------------------
    # Бронирования клиента
    # ------------------------------------------------------------------

    @app.route("/bookings")
    @login_required
    def my_bookings():
        bookings = services.list_user_bookings(get_db(), current_user()["id"])
        return render_template("my_bookings.html", bookings=bookings)

    @app.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
    @login_required
    def cancel_my_booking(booking_id):
        user = current_user()
        try:
            booking = services.cancel_booking(
                get_db(), booking_id, user["id"], user["role_code"]
            )
            flash(f"Бронирование {booking['booking_code']} отменено.", "info")
        except services.PermissionDeniedError:
            abort(403)
        except services.NotFoundError:
            abort(404)
        except services.AppError as exc:
            flash(str(exc), "warning")
        return redirect(url_for("my_bookings"))

    # ------------------------------------------------------------------
    # Панель менеджера
    # ------------------------------------------------------------------

    @app.route("/manager")
    @roles_required("manager", "admin")
    def manager_panel():
        conn = get_db()
        status_filter = request.args.get("status", "").strip()
        bookings = services.list_all_bookings(conn, status_filter=status_filter)
        equipment_list = services.list_equipment(conn, sort_by="name_asc", include_inactive=True)
        return render_template(
            "manager.html",
            bookings=bookings,
            equipment_list=equipment_list,
            status_filter=status_filter,
        )

    @app.route("/manager/bookings/<int:booking_id>/status", methods=["POST"])
    @roles_required("manager", "admin")
    def manager_update_booking_status(booking_id):
        user = current_user()
        new_status = request.form.get("status", "").strip()
        try:
            booking = services.update_booking_status(
                get_db(), user["role_code"], booking_id, new_status
            )
            flash(f"Статус заказа {booking['booking_code']} обновлён: «{booking['status']}».", "success")
        except services.NotFoundError:
            abort(404)
        except services.AppError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("manager_panel"))

    @app.route("/manager/equipment/<int:equipment_id>/stock", methods=["POST"])
    @roles_required("manager", "admin")
    def manager_update_stock(equipment_id):
        user = current_user()
        try:
            item = services.update_equipment_stock(
                get_db(),
                user["role_code"],
                equipment_id,
                total_qty=request.form.get("total_qty"),
                available_qty=request.form.get("available_qty"),
            )
            flash(
                f"Остаток «{item['name']}» обновлён: {item['available_qty']} / {item['total_qty']} шт.",
                "success",
            )
        except services.NotFoundError:
            abort(404)
        except services.AppError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("manager_panel"))

    # ------------------------------------------------------------------
    # Панель администратора
    # ------------------------------------------------------------------

    @app.route("/admin")
    @roles_required("admin")
    def admin_panel():
        conn = get_db()
        bookings = services.list_all_bookings(conn)
        equipment_list = services.list_equipment(conn, sort_by="name_asc", include_inactive=True)
        return render_template(
            "admin.html",
            bookings=bookings,
            equipment_list=equipment_list,
        )

    @app.route("/admin/equipment/new", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_equipment_new():
        conn = get_db()
        user = current_user()
        if request.method == "POST":
            payload = dict(request.form)
            payload["is_active"] = "1" if request.form.get("is_active") else "0"
            try:
                item = services.create_equipment(conn, user["role_code"], payload)
                flash(f"Оборудование «{item['name']}» ({item['sku']}) успешно добавлено.", "success")
                return redirect(url_for("admin_panel"))
            except services.AppError as exc:
                flash(str(exc), "danger")
                return (
                    render_template(
                        "admin_equipment_form.html",
                        is_new=True,
                        form=payload,
                        categories=services.list_categories(conn),
                        brands=services.list_brands(conn),
                    ),
                    400,
                )

        return render_template(
            "admin_equipment_form.html",
            is_new=True,
            form={"is_active": 1, "total_qty": 1, "available_qty": 1, "deposit": 0},
            categories=services.list_categories(conn),
            brands=services.list_brands(conn),
        )

    @app.route("/admin/equipment/<int:equipment_id>/edit", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_equipment_edit(equipment_id):
        conn = get_db()
        user = current_user()
        try:
            item = services.get_equipment_by_id(conn, equipment_id)
        except services.NotFoundError:
            abort(404)

        if request.method == "POST":
            payload = dict(request.form)
            payload["is_active"] = "1" if request.form.get("is_active") else "0"
            try:
                updated = services.update_equipment(conn, user["role_code"], equipment_id, payload)
                flash(f"Товар «{updated['name']}» успешно обновлён.", "success")
                return redirect(url_for("admin_panel"))
            except services.AppError as exc:
                flash(str(exc), "danger")
                return (
                    render_template(
                        "admin_equipment_form.html",
                        is_new=False,
                        form=payload,
                        categories=services.list_categories(conn),
                        brands=services.list_brands(conn),
                    ),
                    400,
                )

        return render_template(
            "admin_equipment_form.html",
            is_new=False,
            form=item,
            categories=services.list_categories(conn),
            brands=services.list_brands(conn),
        )

    @app.route("/admin/equipment/<int:equipment_id>/delete", methods=["POST"])
    @roles_required("admin")
    def admin_equipment_delete(equipment_id):
        user = current_user()
        try:
            action, name = services.delete_equipment(get_db(), user["role_code"], equipment_id)
            if action == "deleted":
                flash(f"Оборудование «{name}» полностью удалено из каталога.", "info")
            else:
                flash(
                    f"Оборудование «{name}» используется в истории заказов, поэтому оно скрыто из каталога (is_active = 0).",
                    "warning",
                )
        except services.NotFoundError:
            abort(404)
        except services.AppError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("admin_panel"))

    @app.route("/admin/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_booking_edit(booking_id):
        conn = get_db()
        user = current_user()
        try:
            booking = services.get_booking_details(conn, booking_id)
        except services.NotFoundError:
            abort(404)
        form = request.form if request.method == "POST" else {}
        if request.method == "POST":
            items = []
            for item in booking["items"]:
                quantity = form.get(f"item_quantity_{item['equipment_id']}", str(item["quantity"]))
                if quantity != "0":
                    items.append({"equipment_id": item["equipment_id"], "quantity": quantity})
            action = form.get("action", "save")
            added_id = form.get("add_equipment_id", "").strip()
            if action == "add" and added_id:
                items.append({"equipment_id": added_id, "quantity": form.get("add_quantity", "1")})
            try:
                if action == "add" and not added_id:
                    raise services.ValidationError("Сначала выберите оборудование для добавления.")
                updated = services.update_booking_admin(conn, user["role_code"], booking_id, form.get("start_date", ""), form.get("end_date", ""), form.get("delivery_address", ""), form.get("payment_method_id", ""), form.get("status", ""), form.get("comment", ""), items)
                if action == "add":
                    flash(f"Оборудование добавлено в заказ {updated['booking_code']}.", "success")
                    return redirect(url_for("admin_booking_edit", booking_id=booking_id))
                flash(f"Заказ {updated['booking_code']} сохранён (итого: {updated['total_amount']:.0f} ₽).", "success")
                return redirect(url_for("admin_panel"))
            except services.AppError as exc:
                flash(str(exc), "danger")
        return render_template("admin_booking_edit.html", booking=booking, form=form, payment_methods=services.list_payment_methods(conn), booking_statuses=config.BOOKING_STATUSES, equipment=services.list_equipment(conn))
    @app.route("/db-status")
    def db_status():
        try:
            status = check_db_connection(app.config["DB_PATH"])
        except sqlite3.Error as exc:
            return (
                render_template(
                    "error.html",
                    code=500,
                    title="Ошибка подключения к БД",
                    message=f"Не удалось получить состояние базы данных: {exc}",
                ),
                500,
            )
        return render_template("db_status.html", status=status)

    # ------------------------------------------------------------------
    # Глобальные обработчики исключительных ситуаций
    # ------------------------------------------------------------------

    @app.errorhandler(400)
    def handle_400(exc):
        return (
            render_template(
                "error.html",
                code=400,
                title="Некорректный запрос",
                message="Проверьте правильность введённых данных и повторите попытку.",
            ),
            400,
        )

    @app.errorhandler(403)
    def handle_403(exc):
        return (
            render_template(
                "error.html",
                code=403,
                title="Доступ запрещён",
                message="У вашей учётной записи недостаточно прав для просмотра этой страницы.",
            ),
            403,
        )

    @app.errorhandler(404)
    def handle_404(exc):
        return (
            render_template(
                "error.html",
                code=404,
                title="Страница не найдена",
                message="Запрошенный адрес или объект отсутствует в системе.",
            ),
            404,
        )

    @app.errorhandler(500)
    def handle_500(exc):
        return (
            render_template(
                "error.html",
                code=500,
                title="Внутренняя ошибка сервера",
                message="Произошла непредвиденная ошибка. Данные не потеряны — попробуйте вернуться в каталог.",
            ),
            500,
        )

    @app.errorhandler(sqlite3.Error)
    def handle_sqlite_error(exc):
        return (
            render_template(
                "error.html",
                code=500,
                title="Ошибка базы данных",
                message=f"Операция прервана для сохранения целостности данных: {exc}",
            ),
            500,
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
