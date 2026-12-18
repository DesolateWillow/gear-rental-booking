PRAGMA foreign_keys = ON;

INSERT OR IGNORE INTO roles (code, name) VALUES
    ('admin', 'Администратор'),
    ('manager', 'Менеджер'),
    ('client', 'Клиент');

INSERT OR IGNORE INTO categories (name, description) VALUES
    ('Фототехника', 'Камеры, объективы, штативы и аксессуары для съёмки'),
    ('Звук', 'Микрофоны, аудиоинтерфейсы, микшерные пульты и акустика'),
    ('Свет', 'Постоянный и импульсный свет, софтбоксы, спецэффекты'),
    ('Строительный инструмент', 'Электроинструмент и оснастка для ремонта и монтажа');

INSERT OR IGNORE INTO brands (name, country) VALUES
    ('Sony', 'Япония'),
    ('Sigma', 'Япония'),
    ('Manfrotto', 'Италия'),
    ('Canon', 'Япония'),
    ('Shure', 'США'),
    ('Focusrite', 'Великобритания'),
    ('Yamaha', 'Япония'),
    ('Rode', 'Австралия'),
    ('Aputure', 'Китай'),
    ('Chauvet', 'США'),
    ('Godox', 'Китай'),
    ('Makita', 'Япония'),
    ('Bosch', 'Германия'),
    ('DeWalt', 'США');

INSERT OR IGNORE INTO payment_methods (name) VALUES
    ('Карта'),
    ('Наличные'),
    ('Безналичный расчёт');
