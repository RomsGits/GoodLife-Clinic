import sqlite3
import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import hashlib
import re
from datetime import date
from pathlib import Path



BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "GoodLifeClinic.db"
SQL_PATH = BASE_DIR / "курсач1.sql"
DEFAULT_ADMIN_USERNAME = "admin"
DEFAULT_ADMIN_PASSWORD = "123"
DEFAULT_ADMIN_HASH = hashlib.sha256(DEFAULT_ADMIN_PASSWORD.encode("utf-8")).hexdigest()
VALID_USER_ROLES = {"admin", "doctor", "nurse", "registrar", "patient", "pending_doctor"}
# Максимальна кількість лікарів однієї спеціалізації (для курсової — 3)
MAX_DOCTORS_PER_SPECIALIZATION = 3
# Загальний ліміт лікарів
MAX_TOTAL_DOCTORS = 15
# Загальний ліміт пацієнтів
MAX_TOTAL_PATIENTS = 20



def hash_password(password):
    return hashlib.sha256((password or "").encode("utf-8")).hexdigest()




def digits_only(value):
    return "".join(re.findall(r"\d", value or ""))


def normalize_patient_phone(value):
    digits = digits_only(value)
    if digits.startswith("380"):
        core = digits[-9:]
    elif digits.startswith("0"):
        core = digits[-9:]
    elif len(digits) >= 9:
        core = digits[-9:]
    else:
        return None
    return f"+380{core}"


def format_user_phone(value):
    clean_phone = normalize_patient_phone(value)
    if not clean_phone:
        return (value or "").strip()
    number = clean_phone[4:]
    return f"+380 ({number[:2]}) {number[2:5]}-{number[5:7]}-{number[7:9]}"


def phone_match_key(value):
    digits = digits_only(value)
    return digits[-9:] if len(digits) >= 9 else digits


def split_full_name(full_name):
    parts = [part for part in (full_name or "").split() if part]
    last_name = parts[0] if parts else "Невідомий"
    first_name = parts[1] if len(parts) > 1 else "Невідомий"
    middle_name = parts[2] if len(parts) > 2 else ""
    return last_name, first_name, middle_name


def normalize_patient_dob(value):
    fallback = date(2000, 1, 1)
    try:
        parsed = date.fromisoformat((value or "").strip())
    except ValueError:
        parsed = fallback
    if parsed >= date.today():
        parsed = fallback
    return parsed.isoformat()


def normalize_patient_gender(value):
    return value if value in {"M", "F", "Інше"} else "Інше"




def connect_db(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn








def row_value(row, key, default=None):
    return row[key] if row is not None and key in row.keys() else default




def initialize_database():
    """Створює таблиці якщо їх немає, і додає адміна за замовчуванням."""
    conn = connect_db(DB_PATH)
    try:
        conn.executescript(SQL_PATH.read_text(encoding="utf-8-sig"))
        # Міграція: додаємо family_doctor якщо колонки немає (стара БД)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(Users)")}
        if "family_doctor" not in cols:
            conn.execute("ALTER TABLE Users ADD COLUMN family_doctor TEXT")
        # Додаємо адміна якщо його немає
        if not conn.execute("SELECT 1 FROM Users WHERE username=?",
                            (DEFAULT_ADMIN_USERNAME,)).fetchone():
            conn.execute(
                "INSERT INTO Users (username, password_hash, role, full_name) VALUES (?,?,'admin','Administrator')",
                (DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_HASH))
        conn.commit()
    finally:
        conn.close()

initialize_database()

# 1. Підключення БД
conn = connect_db(DB_PATH)
cur = conn.cursor()



# Налаштування теми
THEME_MODE = "light"
curr_user = None

# Ініціалізація стилю ttk для поточної теми
def _apply_ttk_style():
    style = ttk.Style()
    if THEME_MODE == "dark":
        style.theme_use("clam")
        style.configure("Treeview", background="#2D2D2E", foreground="#FFFFFF",
                        fieldbackground="#2D2D2E", rowheight=32)
        style.configure("Treeview.Heading", background="#3E3E3F", foreground="#FFFFFF")
        style.map("Treeview", background=[("selected", "#007BFF")])
        style.configure("TCombobox", fieldbackground="#2D2D2E", background="#2D2D2E",
                        foreground="#FFFFFF")
    else:
        style.configure("Treeview", rowheight=32)
        style.configure("Treeview.Heading", background="#dee2e6", foreground="#212529")
        style.map("Treeview", background=[("selected", "#007BFF")])

# Менеджер одного вікна
_open_windows = {}

def open_single_window(key, builder_fn):
    """Якщо вікно вже відкрите — просто підняти його вперед. Інакше — створити нове."""
    existing = _open_windows.get(key)
    if existing and existing.winfo_exists():
        existing.lift()
        existing.focus_force()
        return None
    win = builder_fn()
    if win is not None:
        _open_windows[key] = win
        def on_close():
            _open_windows.pop(key, None)
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", on_close)
    return win

COLORS = {
    "light": {"bg": "#F8F9FA", "panel": "#FFFFFF", "text": "#212529", "border": "#dee2e6"},
    "dark":  {"bg": "#121212", "panel": "#2D2D2E", "text": "#FFFFFF", "border": "#3E3E3F"}
}


def get_user_role(username):
    if not username:
        return None
    cur.execute("SELECT role FROM Users WHERE username=?", (username,))
    row = cur.fetchone()
    return row["role"] if row else None


def set_logged_in_user(username, role):
    global curr_user
    curr_user = username
    btn_login_header.pack_forget()
    btn_reg_header.pack_forget()
    user_menu_btn.configure(text=f"👤 {username} ▼")
    user_menu_btn.pack(side="right", padx=20)
    login_win.withdraw()
    # Очистка рядок пошуку при вході
    try:
        ent_search.delete(0, tk.END)
        ent_search.insert(0, _SEARCH_PLACEHOLDER)
        ent_search.configure(fg="grey")
        search_var.set("")
    except Exception:
        pass
    update_navigation(role)


def fetch_patient_rows(search_text=""):
    base = (
        "SELECT p.patient_id, u.username,"
        " p.last_name || ' ' || p.first_name AS full_name,"
        " COALESCE(u.phone, p.phone) AS display_phone, p.dob,"
        " u.family_doctor"
        " FROM Patients p LEFT JOIN Users u ON u.patient_id = p.patient_id"
    )
    params = ()
    if search_text:
        base += (
            " WHERE p.last_name LIKE ?"
            " OR p.first_name LIKE ?"
            " OR p.middle_name LIKE ?"
            " OR (p.last_name || ' ' || p.first_name) LIKE ?"
            " OR (p.first_name || ' ' || p.last_name) LIKE ?"
            " OR p.phone LIKE ?"
            " OR COALESCE(u.phone, '') LIKE ?"
            " OR COALESCE(u.username, '') LIKE ?"
        )
        params = (search_text, search_text, search_text,
                  search_text, search_text,
                  search_text, search_text, search_text)
    base += " ORDER BY p.last_name, p.first_name"
    cur.execute(base, params)
    return cur.fetchall()


def update_patient_phone(patient_id, raw_phone):
    clean_phone = normalize_patient_phone(raw_phone)
    if clean_phone is None:
        raise ValueError("Номер телефону занадто короткий!")

    cur.execute("UPDATE Patients SET phone=? WHERE patient_id=?", (clean_phone, patient_id))
    cur.execute("UPDATE Users SET phone=? WHERE patient_id=?", (format_user_phone(raw_phone), patient_id))
    conn.commit()

# Функціонал входу та меню аккаунту
def logout_process():
    global curr_user
    curr_user = None
    # Закриваємо всі відкриті вікна
    for key in list(_open_windows.keys()):
        w = _open_windows.pop(key, None)
        if w and w.winfo_exists():
            w.destroy()
    user_menu_btn.pack_forget()
    btn_reg_header.pack(side="right", padx=30)
    btn_login_header.pack(side="right", padx=20)
    search_bar.pack_forget()
    # Очищаємо рядок пошуку
    ent_search.delete(0, tk.END)
    ent_search.insert(0, _SEARCH_PLACEHOLDER)
    ent_search.configure(fg="grey")
    search_var.set("")
    update_navigation(None)
    messagebox.showinfo("Вихід", "Ви вийшли з системи")

def login_process():
    u, p = ent_user.get(), ent_pass.get()

    cur.execute(
        "SELECT username, role, password_hash FROM Users WHERE username=?",
        (u,),
    )
    res = cur.fetchone()

    if not res or res["password_hash"] != hash_password(p):
        messagebox.showerror("Помилка", "Невірний логін або пароль")
        return

    if res["role"] == "pending_doctor":
        messagebox.showinfo(
            "Очікування",
            "Вашу заявку ще не підтвердив адміністратор.\nСпробуйте увійти після схвалення.",
        )
        return

    set_logged_in_user(res["username"], res["role"])
    messagebox.showinfo("Успіх", f"Вітаємо, {res['username']}!")

def check_pending_doctors():
    cur.execute("SELECT username, full_name FROM Users WHERE role = 'pending_doctor'")
    pending = cur.fetchall()
    if not pending:
        messagebox.showinfo("Заявки", "Нових заявок від лікарів немає.")
        return
    
    for username, full_name in pending:
        answer = messagebox.askyesno("Нова заявка", f"Лікар: {full_name or username}\nПідтвердити як лікаря?")
        if answer:
            cur.execute("UPDATE Users SET role = 'doctor' WHERE username = ?", (username,))
            conn.commit()
            messagebox.showinfo("Готово", f"{full_name or username} тепер лікар!")
        else:
            cur.execute("DELETE FROM Users WHERE username = ?", (username,))
            conn.commit()
            messagebox.showinfo("Відхилено", f"Заявку {full_name or username} відхилено.")

def register_process():
    open_single_window("register", _build_register_window)

def _build_register_window():
    reg_win = tk.Toplevel(root)
    reg_win.title("Реєстрація")
    reg_win.geometry("400x620")
    c = COLORS[THEME_MODE]
    reg_win.configure(bg=c["panel"])

    fields = {}
    role_var = tk.StringVar(reg_win, value="patient")
    gender_var = tk.StringVar(reg_win, value="M")

    tk.Label(reg_win, text="Хто ви?", bg=c["panel"], fg=c["text"], font=("Segoe UI", 10)).pack(pady=(5,0))
    role_frame = tk.Frame(reg_win, bg=c["panel"])
    role_frame.pack()
    _rb_select = c["bg"]
    tk.Radiobutton(role_frame, text="Пацієнт", variable=role_var, value="patient",
                   bg=c["panel"], fg=c["text"], selectcolor=_rb_select,
                   activebackground=c["panel"], activeforeground=c["text"]).pack(side="left", padx=10)
    tk.Radiobutton(role_frame, text="Лікар", variable=role_var, value="doctor",
                   bg=c["panel"], fg=c["text"], selectcolor=_rb_select,
                   activebackground=c["panel"], activeforeground=c["text"]).pack(side="left", padx=10)

    def format_phone(event):
        entry = event.widget
        val = "".join(re.findall(r'\d', entry.get()))
        if val.startswith("380"): val = val[3:]
        elif val.startswith("0"): val = val[1:]
        fmt = "+380 (" + val[:2]
        if len(val) > 2: fmt += ") " + val[2:5]
        if len(val) > 5: fmt += "-" + val[5:7]
        if len(val) > 7: fmt += "-" + val[7:10]
        entry.delete(0, tk.END)
        entry.insert(0, fmt[:19])

    def create_input(label_text, placeholder, is_pass=False):
        lbl = tk.Label(reg_win, text=label_text + " *", bg=c["panel"], fg=c["text"], font=("Segoe UI", 9))
        lbl.pack(pady=(2, 0))
        _entry_bg = "#F0F0F0" if THEME_MODE == "light" else "#3a3a3a"
        entry = tk.Entry(reg_win, font=("Segoe UI", 10), width=30,
                         bg=_entry_bg, fg="grey",
                         insertbackground=c["text"],
                         highlightthickness=2, relief="flat")
        entry.insert(0, placeholder)
        entry.configure(highlightbackground="#adb5bd")
        entry.pack(pady=1)
        entry.bind("<FocusIn>", lambda e: (entry.delete(0, tk.END), entry.configure(fg=c["text"], show="*" if is_pass else "")) if entry.get() == placeholder else None)
        entry.bind("<FocusOut>", lambda e: (entry.configure(fg="grey", show=""), entry.insert(0, placeholder)) if not entry.get() else None)
        if label_text == "Телефон": entry.bind("<KeyRelease>", format_phone)
        fields[label_text] = {"entry": entry, "label": lbl, "placeholder": placeholder}

    create_input("ПІБ", "Прізвище Ім'я По батькові")
    create_input("Логін", "Твій логін")
    create_input("Телефон", "+380 (xx) xxx-xx-xx")

    # Підказка
    minor_note_lbl = tk.Label(reg_win, text="", bg=c["panel"], fg="#6c757d",
                               font=("Segoe UI", 8), wraplength=340, justify="center")
    minor_note_lbl.pack()

    create_input("Email", "example@mail.com")

    tk.Label(reg_win, text="Дата народження *", bg=c["panel"], fg=c["text"], font=("Segoe UI", 9)).pack(pady=(2,0))
    dob_frame = tk.Frame(reg_win, bg=c["panel"])
    dob_frame.pack()
    _dob_bg = "#F0F0F0" if THEME_MODE == "light" else "#3a3a3a"
    dob_day = tk.Entry(dob_frame, width=4, font=("Segoe UI", 10), bg=_dob_bg, fg="grey", insertbackground=c["text"], relief="flat", highlightthickness=2, highlightbackground="#adb5bd"); dob_day.insert(0, "ДД"); dob_day.pack(side="left", padx=2)
    tk.Label(dob_frame, text=".", bg=c["panel"], fg=c["text"]).pack(side="left")
    dob_month = tk.Entry(dob_frame, width=4, font=("Segoe UI", 10), bg=_dob_bg, fg="grey", insertbackground=c["text"], relief="flat", highlightthickness=2, highlightbackground="#adb5bd"); dob_month.insert(0, "ММ"); dob_month.pack(side="left", padx=2)
    tk.Label(dob_frame, text=".", bg=c["panel"], fg=c["text"]).pack(side="left")
    dob_year = tk.Entry(dob_frame, width=6, font=("Segoe UI", 10), bg=_dob_bg, fg="grey", insertbackground=c["text"], relief="flat", highlightthickness=2, highlightbackground="#adb5bd"); dob_year.insert(0, "РРРР"); dob_year.pack(side="left", padx=2)

    for ent, ph in [(dob_day, "ДД"), (dob_month, "ММ"), (dob_year, "РРРР")]:
        ent.bind("<FocusIn>", lambda e, en=ent, p=ph: (en.delete(0, tk.END), en.configure(fg=c["text"])) if en.get() == p else None)
        ent.bind("<FocusOut>", lambda e, en=ent, p=ph: (en.insert(0, p), en.configure(fg="grey")) if not en.get() else None)

    def _check_minor_age(*args):
        try:
            d = int(dob_day.get()) if dob_day.get() not in ("ДД", "") else 0
            m = int(dob_month.get()) if dob_month.get() not in ("ММ", "") else 0
            y = int(dob_year.get()) if dob_year.get() not in ("РРРР", "") else 0
            if d > 0 and m > 0 and y > 1900:
                from datetime import date
                today = date.today()
                age = today.year - y - ((today.month, today.day) < (m, d))
                if age < 13:
                    minor_note_lbl.config(text="👶 Для дітей до 13 років: вкажіть телефон та email батьків")
                    fields["Email"]["entry"].configure(highlightbackground="#ffc107")
                    fields["Телефон"]["entry"].configure(highlightbackground="#ffc107")
                elif age < 14:
                    minor_note_lbl.config(text="🧒 Для дітей від 13 до 14 років: можна вказати номер батьків")
                    fields["Email"]["entry"].configure(highlightbackground="#ffc107")
                    fields["Телефон"]["entry"].configure(highlightbackground="#ffc107")
                else:
                    minor_note_lbl.config(text="")
                    fields["Email"]["entry"].configure(highlightbackground="#adb5bd")
                    fields["Телефон"]["entry"].configure(highlightbackground="#adb5bd")
        except Exception:
            pass

    for ent in (dob_day, dob_month, dob_year):
        ent.bind("<FocusOut>", lambda e: _check_minor_age(), add="+")
        ent.bind("<KeyRelease>", lambda e: _check_minor_age(), add="+")

    tk.Label(reg_win, text="Стать *", bg=c["panel"], fg=c["text"], font=("Segoe UI", 9)).pack(pady=(2,0))
    gender_frame = tk.Frame(reg_win, bg=c["panel"])
    gender_frame.pack()
    tk.Radiobutton(gender_frame, text="Чоловік", variable=gender_var, value="M",
                   bg=c["panel"], fg=c["text"], selectcolor=c["bg"],
                   activebackground=c["panel"], activeforeground=c["text"]).pack(side="left", padx=10)
    tk.Radiobutton(gender_frame, text="Жінка", variable=gender_var, value="F",
                   bg=c["panel"], fg=c["text"], selectcolor=c["bg"],
                   activebackground=c["panel"], activeforeground=c["text"]).pack(side="left", padx=10)

    create_input("Пароль", "********", is_pass=True)
    create_input("Підтвердження", "********", is_pass=True)

    def save_user():
        curr_c = COLORS[THEME_MODE]
        u = fields["Логін"]["entry"].get().strip()
        p = fields["Пароль"]["entry"].get().strip()
        p2 = fields["Підтвердження"]["entry"].get().strip()
        f_name = fields["ПІБ"]["entry"].get().strip()
        ph = fields["Телефон"]["entry"].get().strip()
        em = fields["Email"]["entry"].get().strip()
        role_chosen = role_var.get()
        gender_chosen = gender_var.get()
        day = dob_day.get().strip()
        month = dob_month.get().strip()
        year = dob_year.get().strip()

        for f in fields.values():
            f["label"].configure(fg=curr_c["text"])
            f["entry"].configure(highlightbackground=curr_c["border"], highlightthickness=1)

        has_error = False
        checks = {"ПІБ": f_name, "Логін": u, "Телефон": ph, "Email": em, "Пароль": p, "Підтвердження": p2}
        for field_name, value in checks.items():
            placeholder = fields[field_name]["placeholder"]
            if not value or value == placeholder:
                fields[field_name]["label"].configure(fg="red")
                fields[field_name]["entry"].configure(highlightbackground="red")
                has_error = True

        dob_str = ""
        if day in ("ДД", "") or month in ("ММ", "") or year in ("РРРР", ""):
            messagebox.showerror("Помилка", "Введіть дату народження!")
            return
        else:
            try:
                dob_str = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
                _dob_parsed = date(int(year), int(month), int(day))
            except:
                messagebox.showerror("Помилка", "Неправильний формат дати!")
                return
            today = date.today()
            if _dob_parsed >= today:
                messagebox.showerror("Помилка", "Дата народження не може бути в майбутньому!")
                return
            _age = today.year - _dob_parsed.year - ((today.month, today.day) < (_dob_parsed.month, _dob_parsed.day))
            if role_var.get() == "patient":
                if _age > 104:
                    messagebox.showerror("Помилка", f"Вік {_age} років перевищує допустимий максимум (104 роки).\nПеревірте дату народження.")
                    return
            elif role_var.get() == "doctor":
                if _age < 25:
                    messagebox.showerror("Помилка", f"Вік лікаря ({_age} років) — занадто молодий.\nЛікар повинен бути від 25 до 75 років.")
                    return
                if _age > 75:
                    messagebox.showerror("Помилка", f"Вік лікаря ({_age} років) — занадто великий.\nЛікар повинен бути від 25 до 75 років.")
                    return

        if has_error:
            messagebox.showerror("Помилка", "Заповніть всі обов'язкові поля!")
            return

        if "@" not in em or "." not in em:
            fields["Email"]["label"].configure(fg="red")
            messagebox.showerror("Помилка", "Неправильний формат Email!")
            return

        if len("".join(re.findall(r'\d', ph))) < 12:
            fields["Телефон"]["label"].configure(fg="red")
            messagebox.showerror("Помилка", "Номер телефону занадто короткий!")
            return

        if p != p2:
            fields["Пароль"]["label"].configure(fg="red")
            fields["Підтвердження"]["label"].configure(fg="red")
            messagebox.showerror("Помилка", "Паролі не збігаються!")
            return

        # Перевірка відповідності імені та статі
        name_parts = f_name.strip().split()
        if len(name_parts) >= 2:
            first_name_part = name_parts[1]  # Ім'я (друге слово у ПІБ)
            ends_female = first_name_part.lower().endswith("а") or first_name_part.lower().endswith("я")
            ends_male = first_name_part.lower().endswith(("о", "й", "р", "н", "д", "т", "с", "л", "к", "в", "б", "м", "г", "х", "ш", "и"))
            if gender_chosen == "M" and ends_female and not ends_male:
                messagebox.showinfo("Автоматичне виправлення",
                    f"Ім'я «{first_name_part}» схоже на жіноче.\nСтать автоматично встановлена: Жінка.")
                gender_var.set("F")
                gender_chosen = "F"
            elif gender_chosen == "F" and ends_male and not ends_female:
                messagebox.showinfo("Автоматичне виправлення",
                    f"Ім'я «{first_name_part}» схоже на чоловіче.\nСтать автоматично встановлена: Чоловік.")
                gender_var.set("M")
                gender_chosen = "M"


        cur.execute("SELECT username FROM Users WHERE username=?", (u,))
        if cur.fetchone():
            fields["Логін"]["label"].configure(fg="red")
            messagebox.showerror("Помилка", f"Логін «{u}» вже зайнятий!\nОберіть інший логін.")
            return

        # Перевірка дублікату телефону
        phone_clean = normalize_patient_phone(ph)
        phone_key = phone_match_key(ph)
        cur.execute(
            "SELECT username FROM Users WHERE length(phone) >= 9 AND substr(replace(replace(replace(replace(phone,' ',''),'+',''),'-',''),')',''), -9) = ? AND substr(replace(replace(replace(replace(phone,' ',''),'+',''),'-',''),')',''), -9) != ''",
            (phone_key,)
        )
        if cur.fetchone():
            fields["Телефон"]["label"].configure(fg="red")
            messagebox.showerror("Помилка", f"Номер телефону вже зареєстрований в системі!\nВикористайте інший номер або увійдіть до існуючого акаунту.")
            return

        # Перевірка дублікату email
        cur.execute("SELECT username FROM Users WHERE lower(trim(email)) = lower(trim(?))", (em,))
        if cur.fetchone():
            fields["Email"]["label"].configure(fg="red")
            messagebox.showerror("Помилка", f"Електронна пошта «{em}» вже використовується!\nВикористайте іншу пошту або увійдіть до існуючого акаунту.")
            return

        # Перевірка дублікату ПІБ + дата народження
        dob_check = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
        cur.execute(
            "SELECT username FROM Users WHERE lower(trim(full_name)) = lower(trim(?))",
            (f_name,)
        )
        dup_name_row = cur.fetchone()
        if dup_name_row:
            # Додатково перевіряємо дату народження в Patients щоб уникнути помилкових спрацювань
            last_chk, first_chk, middle_chk = split_full_name(f_name)
            cur.execute(
                "SELECT patient_id FROM Patients WHERE lower(trim(first_name))=lower(?) AND lower(trim(last_name))=lower(?) AND dob=?",
                (first_chk, last_chk, dob_check)
            )
            if cur.fetchone():
                fields["ПІБ"]["label"].configure(fg="red")
                messagebox.showerror("Помилка", f"Особа з таким ПІБ і датою народження вже зареєстрована!\nЯкщо це ви — скористайтесь функцією входу.")
                return

        hashed = hash_password(p)
        db_role = "pending_doctor" if role_chosen == "doctor" else "patient"

        try:
            patient_id = None
            if role_chosen == "patient":
                last, first, middle = split_full_name(f_name)
                phone_clean = normalize_patient_phone(ph)
                cur.execute("""
                    INSERT INTO Patients (first_name, middle_name, last_name, dob, gender, phone)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (first, middle, last, dob_str, gender_chosen, phone_clean))
                patient_id = cur.lastrowid

            cur.execute("""
                INSERT INTO Users (username, password_hash, role, patient_id, full_name, phone, email, family_doctor)
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL)
            """, (u, hashed, db_role, patient_id, f_name, format_user_phone(ph), em))

            conn.commit()

            if role_chosen == "doctor":
                # Очікування лікаря на схвалення
                messagebox.showinfo("Очікування", "Заявку надіслано!\nЧекайте підтвердження адміністратора.\n\nПісля схвалення ви зможете увійти.")
                reg_win.destroy()
            else:
                # Вхід для пацієнта виконується відразу
                set_logged_in_user(u, db_role)
                messagebox.showinfo("Успіх", "Акаунт створено! Ви автоматично увійшли.")
                reg_win.destroy()

        except Exception as e:
            conn.rollback()
            messagebox.showerror("Помилка БД", f"Не вдалося зберегти: {e}", parent=reg_win)
            return

    _reg_btn_bg = "#3E3E3F" if THEME_MODE == "dark" else "#007BFF"
    reg_btn = tk.Button(reg_win, text="Зареєструватися", font=("Segoe UI", 11, "bold"),
              bg=_reg_btn_bg, fg="white", cursor="hand2", relief="flat",
              command=save_user, width=25)
    reg_btn.pack(pady=15)

    update_widget_theme(reg_win, c)
    return reg_win

def show_account_menu():
    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Налаштування профілю", command=open_settings)
    menu.add_separator()
    menu.add_command(label="Вийти", command=logout_process)
    x = user_menu_btn.winfo_rootx()
    y = user_menu_btn.winfo_rooty() + user_menu_btn.winfo_height()
    menu.post(x, y)
    
def update_widget_theme(widget, c):
    try:
        w_class = widget.winfo_class()

        if w_class in ('Frame', 'Tk', 'Toplevel'):
            if 'header' in str(widget).lower():
                widget.configure(bg=c["panel"])
            else:
                widget.configure(bg=c["bg"])

        # Текст та Поля
        if w_class in ('Label', 'Entry'):
            try:
                parent_bg = widget.master.cget("bg")
                widget.configure(bg=parent_bg)
            except:
                widget.configure(bg=c["bg"])
                
            widget.configure(fg=c["text"])
            
            if "GoodLife Clinic" in str(widget.cget("text")):
                widget.configure(fg="#007BFF")
            
            if w_class == 'Entry':
                widget.configure(insertbackground=c["text"])

        # Візуал кнопок
        elif w_class == 'Button':
            txt = widget.cget("text").strip()
            nav_btn_texts = ["Пацієнти", "Лікарі", "Аудит", "Послуги", "Мої записи",
                             "Записатись", "Мої запити"]
            blue_btns = ["Зберегти пароль", "Знайти", "Увійти", "Реєстрація",
                         "➕ Додати", "Додати", "🔍 Пошук"]
            green_btns = ["✅ Підтвердити заявку", "✅ Підтвердити", "Підтвердити"]
            yellow_btns = ["✏️ Редагувати номер", "✏️ Професія", "Редагувати"]
            red_btns = ["❌ Видалити", "❌ Скасувати", "Видалити"]
            grey_btns = ["Скинути", "🔄 Оновити"]

            is_nav = any(m in txt for m in nav_btn_texts)
            if is_nav:
                nav_bg = "#007BFF" if THEME_MODE == "light" else "#3a3a3a"
                widget.configure(bg=nav_bg, fg="white")
            elif any(m in txt for m in blue_btns):
                bg_col = "#007BFF" if THEME_MODE == "light" else "#0056b3"
                widget.configure(bg=bg_col, fg="white")
            elif any(m in txt for m in green_btns):
                widget.configure(bg="#28a745", fg="white")
            elif any(m in txt for m in yellow_btns):
                widget.configure(bg="#ffc107", fg="black")
            elif any(m in txt for m in red_btns):
                widget.configure(bg="#dc3545", fg="white")
            elif any(m in txt for m in grey_btns):
                widget.configure(bg="#6c757d", fg="white")
            else:
                widget.configure(bg=c["panel"], fg=c["text"])
            
            widget.configure(relief="flat", borderwidth=0)

        # Radiobutton
        elif w_class == 'Radiobutton':
            try:
                parent_bg = widget.master.cget("bg")
                widget.configure(bg=parent_bg, fg=c["text"],
                                 selectcolor=c["bg"],
                                 activebackground=parent_bg,
                                 activeforeground=c["text"])
            except Exception:
                pass

        # Checkbutton
        elif w_class == 'Checkbutton':
            try:
                parent_bg = widget.master.cget("bg")
                widget.configure(bg=parent_bg, fg=c["text"],
                                 selectcolor=c["bg"],
                                 activebackground=parent_bg,
                                 activeforeground=c["text"])
            except Exception:
                pass

        for child in widget.winfo_children():
            update_widget_theme(child, c)
    except:
        pass

def toggle_theme():
    global THEME_MODE
    THEME_MODE = "dark" if THEME_MODE == "light" else "light"
    c = COLORS[THEME_MODE]

    root.configure(bg=c["bg"])
    _hdr_bg = "#3E3E3F" if THEME_MODE == "dark" else "#007BFF"
    for _hbtn in (btn_login_header, btn_reg_header):
        try:
            _hbtn.configure(bg=_hdr_bg, fg="white")
        except Exception:
            pass
    update_widget_theme(root, c)
    for window in root.winfo_children():
        if isinstance(window, tk.Toplevel):
            window.configure(bg=c["bg"])
            update_widget_theme(window, c)
    search_bar.configure(bg=c["bg"], highlightbackground="#007BFF")
    if ent_search.get() != _SEARCH_PLACEHOLDER:
        ent_search.configure(bg=c["bg"] if THEME_MODE == "dark" else "#FFFFFF", fg=c["text"])
    else:
        ent_search.configure(bg=c["bg"] if THEME_MODE == "dark" else "#FFFFFF")
    _hdr_bg2 = "#3E3E3F" if THEME_MODE == "dark" else "#007BFF"
    for _hbtn2 in (btn_login_header, btn_reg_header):
        try:
            _hbtn2.configure(bg=_hdr_bg2, fg="white")
        except Exception:
            pass
    # Update user_menu_btn
    try:
        user_menu_btn.configure(bg=c["panel"], fg=c["text"])
    except Exception:
        pass
    try:
        label_title.configure(bg=c["bg"], fg="#007BFF")
        label_subtitle.configure(bg=c["bg"], fg="#6c757d")
        cards_frame.configure(bg=c["bg"])
        main_frame.configure(bg=c["bg"])
    except Exception:
        pass
    style = ttk.Style()
    if THEME_MODE == "dark":
        style.theme_use("clam")
        style.configure("Treeview", background="#2D2D2E", foreground="#FFFFFF",
                        fieldbackground="#2D2D2E", rowheight=32)
        style.configure("Treeview.Heading", background="#3E3E3F", foreground="#FFFFFF")
        style.map("Treeview", background=[("selected", "#007BFF")])
        style.configure("TCombobox", fieldbackground="#2D2D2E", background="#3E3E3F",
                        foreground="#FFFFFF", selectbackground="#007BFF", selectforeground="#FFFFFF",
                        arrowcolor="#FFFFFF")
        style.map("TCombobox",
                  fieldbackground=[("readonly", "#2D2D2E")],
                  foreground=[("readonly", "#FFFFFF")],
                  selectbackground=[("readonly", "#2D2D2E")],
                  selectforeground=[("readonly", "#FFFFFF")])
        style.configure("TScrollbar", background="#3E3E3F", troughcolor="#2D2D2E")
        style.configure("TNotebook", background="#2D2D2E", tabmargins=[2, 5, 2, 0])
        style.configure("TNotebook.Tab", background="#3E3E3F", foreground="#FFFFFF",
                        padding=[10, 4])
        style.map("TNotebook.Tab", background=[("selected", "#007BFF")],
                  foreground=[("selected", "#FFFFFF")])
    else:
        style.theme_use("default")
        style.configure("Treeview", background="#FFFFFF", foreground="#212529",
                        fieldbackground="#FFFFFF", rowheight=32)
        style.configure("Treeview.Heading", background="#dee2e6", foreground="#212529")
        style.map("Treeview", background=[("selected", "#007BFF")])
        style.configure("TCombobox", fieldbackground="#FFFFFF", background="#FFFFFF",
                        foreground="#212529", selectbackground="#007BFF", selectforeground="#FFFFFF",
                        arrowcolor="#212529")
        style.map("TCombobox",
                  fieldbackground=[("readonly", "#FFFFFF")],
                  foreground=[("readonly", "#212529")],
                  selectbackground=[("readonly", "#FFFFFF")],
                  selectforeground=[("readonly", "#212529")])
        style.configure("TScrollbar", background="#dee2e6", troughcolor="#F8F9FA")

    # Функціонал збереження та налаштувань

def open_settings():
    open_single_window("settings", _build_settings_window)

def _build_settings_window():
    global THEME_MODE, curr_user
    if not curr_user:
        messagebox.showwarning("Увага", "Треба спочатку увійти!")
        return None

    settings_win = tk.Toplevel(root)
    settings_win.title("Налаштування")
    settings_win.geometry("400x500")
    c = COLORS[THEME_MODE]
    settings_win.configure(bg=c["panel"])
    
    tk.Button(settings_win, text="Перемкнути тему 🌗", command=toggle_theme,
              font=("Segoe UI", 10), bg=c["bg"], fg=c["text"], 
              relief="flat", bd=1).pack(pady=20)

    tk.Label(settings_win, text="Поточний пароль:", bg=c["panel"], fg=c["text"], font=("Segoe UI", 10)).pack()
    old_ent = tk.Entry(settings_win, show="*", width=30, font=("Segoe UI", 10)) 
    old_ent.pack(pady=5)

    tk.Label(settings_win, text="Новий пароль:", bg=c["panel"], fg=c["text"], font=("Segoe UI", 10)).pack()
    new_ent = tk.Entry(settings_win, show="*", width=30, font=("Segoe UI", 10))
    new_ent.pack(pady=5)

    def save_new_pass():
        old_p = old_ent.get().strip()
        new_p = new_ent.get().strip()
        if not old_p or not new_p:
            messagebox.showwarning("Помилка", "Заповніть всі поля!")
            return
        user_login = curr_user
        old_p_hashed = hash_password(old_p)
        try:
            cur.execute("SELECT password_hash FROM Users WHERE username = ?", (user_login,))
            result = cur.fetchone()
            if not result:
                messagebox.showerror("Помилка", "Користувача не знайдено!")
                return
            stored_hash = result["password_hash"]
            if stored_hash == old_p_hashed:
                if old_p == new_p:
                    messagebox.showerror("Помилка", "Новий пароль збігається з поточним!\nВведіть інший пароль.")
                    return
                new_p_hashed = hash_password(new_p)
                cur.execute("UPDATE Users SET password_hash = ? WHERE username = ?",
                            (new_p_hashed, user_login))
                conn.commit()
                messagebox.showinfo("Успіх", "Пароль змінено!")
                settings_win.destroy()
            else:
                messagebox.showerror("Помилка", "Старий пароль невірний!")
        except Exception as e:
            messagebox.showerror("БД", f"Помилка: {e}")

    tk.Button(settings_win, text="Зберегти пароль",
              command=save_new_pass,
              bg="#007BFF", fg="white",
              font=("Segoe UI", 11, "bold"),
              relief="flat", cursor="hand2", width=25, pady=10).pack(pady=40)

    return settings_win

# Головне вікно\меню
root = tk.Tk()
root.title("GoodLife Clinic")
root.geometry("1100x700")
root.configure(bg="#F8F9FA")
_apply_ttk_style()

# Шапка меню
header = tk.Frame(root, bg="#FFFFFF", height=60)
header.pack(fill="x")
header.pack_propagate(False)

tk.Label(header, text="✚ GoodLife Clinic", font=("Segoe UI", 16, "bold"), fg="#007BFF", bg="#FFFFFF").pack(side="left",
                                                                                                          padx=20)

def _header_btn_normal_bg():
    return "#3E3E3F" if THEME_MODE == "dark" else "#007BFF"

def _bind_header_btn(btn):
    def on_enter(e):
        btn.configure(bg="#FFFFFF", fg="#007BFF")
    def on_leave(e):
        btn.configure(bg=_header_btn_normal_bg(), fg="white")
    btn.bind("<Enter>", on_enter)
    btn.bind("<Leave>", on_leave)

btn_reg_header = tk.Button(header, text="Реєстрація", font=("Segoe UI", 10), bg="#007BFF", fg="white",
                           relief="flat", overrelief="flat",
                           cursor="hand2", command=register_process)
btn_reg_header.pack(side="right", padx=30)
_bind_header_btn(btn_reg_header)

btn_login_header = tk.Button(header, text="Увійти", font=("Segoe UI", 10), bg="#007BFF", fg="white",
                             relief="flat", overrelief="flat",
                             cursor="hand2", command=lambda: login_win.deiconify())
btn_login_header.pack(side="right", padx=20)
_bind_header_btn(btn_login_header)

user_menu_btn = tk.Button(header, text="", font=("Segoe UI", 10, "bold"), bg="#FFFFFF", relief="flat", overrelief="flat",
                          command=show_account_menu)
# Вікно входу
login_win = tk.Toplevel(root)
login_win.title("Вхід")
login_win.geometry("300x250")
login_win.withdraw()
login_win.protocol("WM_DELETE_WINDOW", lambda: login_win.withdraw())

tk.Label(login_win, text="Логін:").pack(pady=(20, 0))
ent_user = tk.Entry(login_win)
ent_user.pack()
tk.Label(login_win, text="Пароль:").pack(pady=(10, 0))
ent_pass = tk.Entry(login_win, show="*")
ent_pass.pack()
login_win.bind("<Return>", lambda e: login_process())
tk.Button(login_win, text="Увійти", command=login_process,
          bg="#007BFF", fg="white", width=15, relief="flat", overrelief="flat").pack(pady=20)

# Центральний блок
main_frame = tk.Frame(root, bg="#F8F9FA")
main_frame.pack(expand=True, fill="both")

label_title = tk.Label(main_frame, text="Ласкаво просимо до GoodLife Clinic",
                        font=("Segoe UI", 24, "bold"), bg="#F8F9FA", fg="#007BFF")
label_title.pack(pady=(80, 10))

label_subtitle = tk.Label(main_frame, text="Увійдіть або зареєструйтесь, щоб отримати доступ до послуг",
                           font=("Segoe UI", 13), bg="#F8F9FA", fg="#6c757d")
label_subtitle.pack(pady=(0, 30))

# Пошук — контейнер із синьою рамкою
search_bar = tk.Frame(main_frame, bg="#FFFFFF", highlightbackground="#007BFF", highlightthickness=2)

# Фільтр Пацієнти / Лікарі
filter_var = tk.StringVar(value="Лікарі")
combo_filter = ttk.Combobox(search_bar, textvariable=filter_var,
                             values=["Лікарі", "Пацієнти"], state="readonly",
                             width=10, font=("Segoe UI", 12))

_SEARCH_PLACEHOLDER = "Введіть ПІБ або спеціальність..."

# Поле вводу
search_var = tk.StringVar()
ent_search = tk.Entry(search_bar, textvariable=search_var, font=("Segoe UI", 14), width=30,
                       relief="flat", bg="#FFFFFF", fg="#adb5bd")
ent_search.insert(0, _SEARCH_PLACEHOLDER)
ent_search.pack(side="left", padx=10, pady=10)

def _search_focus_in(event):
    if ent_search.get() == _SEARCH_PLACEHOLDER:
        ent_search.delete(0, tk.END)
        c = COLORS[THEME_MODE]
        ent_search.configure(fg=c["text"])

def _search_focus_out(event):
    if not ent_search.get().strip():
        ent_search.configure(fg="#adb5bd")
        ent_search.insert(0, _SEARCH_PLACEHOLDER)
    # Delay hiding so clicks on dropdown can register first
    root.after(300, _hide_search_dropdown)

ent_search.bind("<FocusIn>", _search_focus_in)
ent_search.bind("<FocusOut>", _search_focus_out)

# Live-dropdown для пошуку
_search_dropdown_win = [None]

def _hide_search_dropdown():
    if _search_dropdown_win[0] and _search_dropdown_win[0].winfo_exists():
        _search_dropdown_win[0].destroy()
    _search_dropdown_win[0] = None

def _open_doctors_fresh(initial_search=""):
    existing = _open_windows.pop("doctors", None)
    if existing and existing.winfo_exists():
        existing.destroy()
    w = _build_doctors_window(initial_search=initial_search)
    if w:
        _open_windows["doctors"] = w
        w.protocol("WM_DELETE_WINDOW", lambda ww=w: (_open_windows.pop("doctors", None), ww.destroy()))

def _open_patients_fresh(initial_search=""):
    existing = _open_windows.pop("patients", None)
    if existing and existing.winfo_exists():
        existing.destroy()
    w = _build_patients_window(initial_search=initial_search)
    if w:
        _open_windows["patients"] = w
        w.protocol("WM_DELETE_WINDOW", lambda ww=w: (_open_windows.pop("patients", None), ww.destroy()))

def _show_search_dropdown(rows, f_val):
    _hide_search_dropdown()
    if not rows:
        return
    x = search_bar.winfo_rootx()
    y = search_bar.winfo_rooty() + search_bar.winfo_height()
    dw = tk.Toplevel(root)
    dw.wm_overrideredirect(True)
    dw.geometry(f"+{x}+{y}")
    c_drop = COLORS[THEME_MODE]
    dw.configure(bg=c_drop["panel"], highlightbackground="#007BFF", highlightthickness=1)
    _search_dropdown_win[0] = dw

    user_role = get_user_role(curr_user)

    for r in rows[:8]:
        if f_val == "Лікарі":
            label_text = f"👨‍⚕️  {r[1]}  —  {r[2] or 'Лікар'}"
            def on_pick_doc(row=r):
                _hide_search_dropdown()
                ent_search.delete(0, tk.END)
                ent_search.insert(0, _SEARCH_PLACEHOLDER)
                ent_search.configure(fg="grey")
                search_var.set("")
                if user_role == "patient":
                    existing = _open_windows.pop("booking", None)
                    if existing and existing.winfo_exists():
                        existing.destroy()
                    open_booking(preselect_doctor=row[0])
                else:
                    _open_doctors_fresh(initial_search=row[1] or "")
            c_drop = COLORS[THEME_MODE]
            btn = tk.Button(dw, text=label_text, font=("Segoe UI", 11), anchor="w",
                            bg=c_drop["panel"], fg=c_drop["text"], relief="flat", cursor="hand2",
                            activebackground="#e8f0fe" if THEME_MODE=="light" else "#3a3a3a",
                            activeforeground=c_drop["text"], command=on_pick_doc)
        else:
            label_text = f"🧑  {r[2]}  —  {r[3] or '—'}"
            def on_pick_pat(row=r):
                _hide_search_dropdown()
                ent_search.delete(0, tk.END)
                ent_search.insert(0, _SEARCH_PLACEHOLDER)
                ent_search.configure(fg="grey")
                search_var.set("")
                _open_patients_fresh(initial_search=row[2] or "")
            c_drop = COLORS[THEME_MODE]
            btn = tk.Button(dw, text=label_text, font=("Segoe UI", 11), anchor="w",
                            bg=c_drop["panel"], fg=c_drop["text"], relief="flat", cursor="hand2",
                            activebackground="#e8f0fe" if THEME_MODE=="light" else "#3a3a3a",
                            activeforeground=c_drop["text"], command=on_pick_pat)
        btn.pack(fill="x", padx=4, pady=1, ipadx=6)

    _cb_state = {"id": None}
    def _on_root_click(event):
        try:
            if _search_dropdown_win[0] and _search_dropdown_win[0].winfo_exists():
                dx = _search_dropdown_win[0].winfo_rootx()
                dy = _search_dropdown_win[0].winfo_rooty()
                dw2 = _search_dropdown_win[0].winfo_width()
                dh2 = _search_dropdown_win[0].winfo_height()
                if not (dx <= event.x_root <= dx + dw2 and dy <= event.y_root <= dy + dh2):
                    _hide_search_dropdown()
                    if _cb_state["id"]:
                        root.unbind("<Button-1>", _cb_state["id"])
                        _cb_state["id"] = None
        except Exception:
            pass
    def _bind_root_click():
        _cb_state["id"] = root.bind("<Button-1>", _on_root_click, add="+")
    root.after(200, _bind_root_click)

def _live_search(event=None):
    typed = search_var.get().strip()
    if not typed or typed == _SEARCH_PLACEHOLDER:
        _hide_search_dropdown()
        return
    q = f"%{typed}%"
    f_val = filter_var.get()
    if f_val == "Лікарі":
        cur.execute("""SELECT username, full_name, specialization, phone FROM Users
                       WHERE role='doctor' AND (full_name LIKE ? OR specialization LIKE ?)
                       ORDER BY full_name LIMIT 8""", (q, q))
        rows = cur.fetchall()
    else:
        rows = fetch_patient_rows(q)
    _show_search_dropdown(rows, f_val)

search_var.trace_add("write", lambda *a: _live_search())
filter_var.trace_add("write", lambda *a: _live_search())

def do_search():
    typed = search_var.get().strip()
    if not typed or typed == _SEARCH_PLACEHOLDER:
        messagebox.showwarning("Пошук", "Введіть ім'я для пошуку!")
        return
    _hide_search_dropdown()
    f_val = filter_var.get()
    if f_val == "Лікарі":
        _open_doctors_fresh(initial_search=typed)
    else:
        _open_patients_fresh(initial_search=typed)
    # Очищаємо рядок пошуку після відкриття результатів
    ent_search.delete(0, tk.END)
    ent_search.insert(0, _SEARCH_PLACEHOLDER)
    ent_search.configure(fg="grey")
    search_var.set("")

btn_search = tk.Button(search_bar, text="🔍 Пошук", font=("Segoe UI", 12, "bold"),
                        bg="#007BFF", fg="white", relief="flat", cursor="hand2",
                        command=do_search)
btn_search.pack(side="left", padx=(0, 10), pady=8)
ent_search.bind("<Return>", lambda e: do_search())

def open_search_results_doctors(rows):
    win = tk.Toplevel(root)
    win.title("Результати пошуку — Лікарі")
    win.geometry("750x450")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])
    tk.Label(win, text=f"Знайдено лікарів: {len(rows)}", font=("Segoe UI", 12, "bold"),
             bg=c["bg"], fg=c["text"]).pack(pady=8)
    cols = ("ПІБ", "Спеціальність", "Телефон")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
        tree.column(col, width=220)
    tree.pack(fill="both", expand=True, padx=10, pady=5)
    for r in rows:
        tree.insert("", "end", values=(r[1], r[2] or "—", r[3] or "—"))

    # Якщо роль 'пацієнт'
    user_role = get_user_role(curr_user)

    if user_role == "patient":
        def book_selected():
            sel = tree.selection()
            if not sel:
                messagebox.showwarning("Увага", "Виберіть лікаря!")
                return
            idx = tree.index(sel[0])
            doc_username = rows[idx][0]
            win.destroy()
            open_booking(preselect_doctor=doc_username)
        tk.Button(win, text="📅 Записатись до обраного лікаря", bg="#007BFF", fg="white",
                  font=("Segoe UI", 11, "bold"), relief="flat", command=book_selected).pack(pady=12)

def open_search_results_patients(rows):
    win = tk.Toplevel(root)
    win.title("Результати пошуку — Пацієнти")
    win.geometry("800x450")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])
    tk.Label(win, text=f"Знайдено пацієнтів: {len(rows)}", font=("Segoe UI", 12, "bold"),
             bg=c["bg"], fg=c["text"]).pack(pady=8)
    cols = ("ID", "Логін", "ПІБ", "Телефон", "Дата нар.")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
    tree.column("ID", width=40)
    tree.pack(fill="both", expand=True, padx=10, pady=5)
    for r in rows:
        tree.insert("", "end", values=(r[0], r[1] or "—", r[2], r[3], r[4]))

cards_frame = tk.Frame(main_frame, bg="#F8F9FA")
cards_frame.pack(pady=30)

def open_doctor_card(username):
    win = tk.Toplevel(root)
    win.title("Лікарі")
    win.geometry("900x500")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])

    viewer_role = get_user_role(curr_user) if curr_user else None
    # Пацієнти бачать Телефон замість Логін
    if viewer_role in ("admin", "doctor"):
        cols = ("ID", "Логін", "ПІБ", "Спеціальність", "Телефон", "Статус")
    else:
        cols = ("ПІБ", "Спеціальність", "Телефон", "Статус")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for c_name in cols:
        tree.heading(c_name, text=c_name)
        if c_name == "ID": tree.column(c_name, width=50)
        elif c_name == "Логін": tree.column(c_name, width=100)
        elif c_name == "ПІБ": tree.column(c_name, width=220)
        elif c_name == "Спеціальність": tree.column(c_name, width=160)
        elif c_name == "Телефон": tree.column(c_name, width=160)
        else: tree.column(c_name, width=110)
    tree.pack(fill="both", expand=True, padx=10, pady=10)

    cur.execute("SELECT user_id, username, full_name, specialization, phone, role FROM Users WHERE role IN ('doctor', 'pending_doctor')")
    for row in cur.fetchall():
        status = "⏳ Очікує" if row[5] == 'pending_doctor' else "✅ Активний"
        spec = row[3] if row[3] else "Не вказано"
        if viewer_role in ("admin", "doctor"):
            vals = (row[0], row[1], row[2], spec, row[4], status)
        else:
            vals = (row[2], spec, row[4] or "—", status)
        iid = tree.insert("", "end", values=vals)
        if row[1] == username:
            tree.selection_set(iid)
            tree.see(iid)

    info_frame = tk.Frame(win, bg=c["panel"], pady=10)
    info_frame.pack(fill="x", padx=10)

    cur.execute("SELECT full_name, specialization, phone, email FROM Users WHERE username=?", (username,))
    row = cur.fetchone()
    if row:
        tk.Label(info_frame, text=f"👨‍⚕️  {row[0]}  |  {row[1] or 'Без спеціальності'}  |  {row[2] or '—'}  |  {row[3] or '—'}",
                 font=("Segoe UI", 11), bg=c["panel"], fg=c["text"]).pack(side="left", padx=15)
        tk.Button(info_frame, text="📅 Записатись",
                  font=("Segoe UI", 10, "bold"), bg="#007BFF", fg="white",
                  relief="flat", cursor="hand2",
                  command=lambda doc=row[0]: (win.destroy(), open_booking(preselect_doctor=username))).pack(side="right", padx=15)


def open_patients_window_and_select(username):
    """Відкриває вікно пацієнтів і виділяє конкретного по username."""
    win = tk.Toplevel(root)
    win.title("Пацієнти")
    win.geometry("900x600")

    cols = ("ID", "Логін", "Прізвище та Ім'я", "Телефон", "Дата народження")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
        if col == "ID": tree.column(col, width=40)
    tree.pack(fill="both", expand=True, padx=10, pady=10)

    def refresh(search_text=""):
        for i in tree.get_children():
            tree.delete(i)
        for row in fetch_patient_rows(search_text):
            r = (row[0], row[1] if row[1] else "Немає акаунта", row[2], row[3], row[4])
            iid = tree.insert("", "end", values=r)
            # Виділення знайденого пацієнта
            if row[1] == username:
                tree.selection_set(iid)
                tree.see(iid)

    refresh()

    search_frame = tk.Frame(win)
    search_frame.pack(pady=5)
    tk.Label(search_frame, text="Пошук:").pack(side="left")
    search_entry = tk.Entry(search_frame, width=20)
    search_entry.pack(side="left", padx=10)
    tk.Button(search_frame, text="Знайти", command=lambda: refresh(f"%{search_entry.get()}%"), bg="#007BFF", fg="white").pack(side="left")
    tk.Button(search_frame, text="Скинути", command=lambda: (search_entry.delete(0, tk.END), refresh("")), bg="gray", fg="white").pack(side="left", padx=5)

    btn_frame = tk.Frame(win)
    btn_frame.pack(pady=10)

    def delete_pat():
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть пацієнта!", parent=win)
        pat_id = tree.item(item_id)['values'][0]
        if messagebox.askyesno("Видалення", "Точно видалити?"):
            cur.execute("DELETE FROM Patients WHERE patient_id=?", (pat_id,))
            conn.commit()
            refresh()

    def edit_pat():
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть пацієнта!", parent=win)
        row_data = tree.item(item_id)['values']
        pat_id, old_phone = row_data[0], row_data[3]
        edit_win = tk.Toplevel(win)
        edit_win.title("Редагування")
        edit_win.geometry("300x150")
        tk.Label(edit_win, text="Новий телефон:").pack(pady=10)
        ent_phone = tk.Entry(edit_win)
        ent_phone.insert(0, old_phone)
        ent_phone.pack()
        def save_edit():
            try:
                update_patient_phone(pat_id, ent_phone.get())
            except ValueError as e:
                messagebox.showerror("Помилка", str(e), parent=edit_win)
                return
            refresh()
            edit_win.destroy()
        tk.Button(edit_win, text="Зберегти", command=save_edit, bg="#28a745", fg="white").pack(pady=15)

    tk.Button(btn_frame, text="➕ Додати", command=register_process, bg="#007BFF", fg="white").pack(side="left", padx=10)
    tk.Button(btn_frame, text="✏️ Редагувати номер", command=edit_pat, bg="#ffc107", fg="black").pack(side="left", padx=10)
    tk.Button(btn_frame, text="❌ Видалити", command=delete_pat, bg="#dc3545", fg="white").pack(side="left", padx=10)

def open_patients_window():
    open_single_window("patients", _build_patients_window)

def open_doctors_window():
    open_single_window("doctors", _build_doctors_window)

def _build_patients_window(initial_search=""):
    c = COLORS[THEME_MODE]
    win = tk.Toplevel(root)
    win.title("Пацієнти")
    win.geometry("900x600")
    win.configure(bg=c["bg"])

    # Таблиця
    cols = ("ID", "Логін", "Прізвище та Ім'я", "Телефон", "Дата народження", "Сімейний лікар")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
        if col == "ID": tree.column(col, width=50)
        elif col == "Логін": tree.column(col, width=110)
        elif col == "Прізвище та Ім'я": tree.column(col, width=200)
        elif col == "Телефон": tree.column(col, width=160)
        elif col == "Сімейний лікар": tree.column(col, width=160)
        else: tree.column(col, width=130)
    tree.pack(fill="both", expand=True, padx=10, pady=(10, 0))

    def refresh(search_text="", highlight_name=""):
        for i in tree.get_children():
            tree.delete(i)
        rows = fetch_patient_rows(search_text)
        first_match = None
        for row in rows:
            fam_doc = row[5] if len(row) > 5 else "—"
            r = (row[0], row[1] if row[1] else "Немає акаунта", row[2], row[3], row[4], fam_doc or "—")
            iid = tree.insert("", "end", values=r)
            if highlight_name and first_match is None:
                if highlight_name.lower() in str(row[2]).lower() or highlight_name.lower() in str(row[1] or "").lower():
                    first_match = iid
        if first_match:
            tree.selection_set(first_match)
            tree.see(first_match)

    if initial_search:
        refresh(f"%{initial_search}%", highlight_name=initial_search)
    else:
        refresh()

    # ── Пошук (знизу) ──
    search_frame = tk.Frame(win, bg=c["bg"])
    search_frame.pack(pady=6)

    tk.Label(search_frame, text="Пошук (ID, Логін, ПІБ, Телефон):",
             bg=c["bg"], fg=c["text"], font=("Segoe UI", 10)).pack(side="left", padx=(0, 6))
    _ent_bg = c["panel"] if THEME_MODE == "dark" else "#FFFFFF"
    search_entry = tk.Entry(search_frame, width=22, font=("Segoe UI", 10),
                            relief="flat", bg=_ent_bg, fg=c["text"],
                            insertbackground=c["text"],
                            highlightbackground="#007BFF", highlightthickness=1)
    search_entry.pack(side="left")
    if initial_search:
        search_entry.insert(0, initial_search)

    def search_data():
        raw = search_entry.get().strip()
        if raw:
            q = f"%{raw}%"
            # Якщо це число — шукаємо по ID теж
            if raw.isdigit():
                cur.execute("""
                    SELECT p.patient_id, u.username,
                           p.last_name || ' ' || p.first_name AS full_name,
                           COALESCE(u.phone, p.phone), p.dob
                    FROM Patients p
                    LEFT JOIN Users u ON u.patient_id = p.patient_id
                    WHERE CAST(p.patient_id AS TEXT) LIKE ?
                       OR p.last_name LIKE ? OR p.first_name LIKE ?
                       OR p.phone LIKE ? OR COALESCE(u.phone,'') LIKE ?
                       OR COALESCE(u.username,'') LIKE ?
                    ORDER BY p.last_name, p.first_name
                """, (q, q, q, q, q, q))
                rows = cur.fetchall()
                for i in tree.get_children(): tree.delete(i)
                first_match = None
                for row in rows:
                    r2 = (row[0], row[1] if row[1] else "Немає акаунта", row[2], row[3], row[4])
                    iid = tree.insert("", "end", values=r2)
                    if first_match is None:
                        first_match = iid
                if first_match:
                    tree.selection_set(first_match)
                    tree.see(first_match)
            else:
                refresh(q, highlight_name=raw)
        else:
            refresh()

    search_entry.bind("<Return>", lambda e: search_data())

    tk.Button(search_frame, text="Знайти", command=search_data,
              bg="#007BFF", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=8).pack(side="left", padx=(6, 3))
    tk.Button(search_frame, text="Скинути",
              command=lambda: (search_entry.delete(0, tk.END), refresh()),
              bg="#6c757d", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=8).pack(side="left", padx=3)

    # ── Кнопки керування ──
    btn_frame = tk.Frame(win, bg=c["bg"])
    btn_frame.pack(pady=8)

    def delete_pat():
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть пацієнта!", parent=win)
        pat_id = tree.item(item_id)['values'][0]
        if messagebox.askyesno("Видалення", "Точно видалити пацієнта?", parent=win):
            cur.execute("DELETE FROM Patients WHERE patient_id=?", (pat_id,))
            conn.commit()
            refresh()

    def edit_pat():
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть пацієнта!", parent=win)
        row_data = tree.item(item_id)['values']
        pat_id, old_phone = row_data[0], row_data[3]
        edit_win = tk.Toplevel(win)
        edit_win.title("Редагування телефону")
        edit_win.geometry("300x150")
        edit_win.configure(bg=c["panel"])
        tk.Label(edit_win, text="Новий телефон:", bg=c["panel"], fg=c["text"]).pack(pady=10)
        ent_phone = tk.Entry(edit_win, width=22)
        ent_phone.insert(0, old_phone)
        ent_phone.pack()
        def save_edit():
            try:
                update_patient_phone(pat_id, ent_phone.get())
            except ValueError as e:
                messagebox.showerror("Помилка", str(e), parent=edit_win)
                return
            refresh()
            edit_win.destroy()
        tk.Button(edit_win, text="💾 Зберегти", command=save_edit,
                  bg="#28a745", fg="white", relief="flat").pack(pady=15)

    tk.Button(btn_frame, text="➕ Додати", command=register_process,
              bg="#007BFF", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)
    tk.Button(btn_frame, text="✏️ Редагувати номер", command=edit_pat,
              bg="#ffc107", fg="black", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)
    tk.Button(btn_frame, text="❌ Видалити", command=delete_pat,
              bg="#dc3545", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)

    def assign_family_doctor():
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть пацієнта!", parent=win)
        row_data = tree.item(item_id)['values']
        pat_username = row_data[1]
        if pat_username == "Немає акаунта":
            messagebox.showwarning("Увага", "Пацієнт не має облікового запису!", parent=win)
            return
        import datetime as _fd_dt
        _min_hire = (_fd_dt.date.today() - _fd_dt.timedelta(days=365*2)).isoformat()
        FAMILY_SPECS = ("Терапевт", "Сімейний лікар", "Загальна практика",
                        "Лікар загальної практики", "Family doctor")
        cur.execute("""
            SELECT u.username, u.full_name, u.specialization, s.hire_date
            FROM Users u
            LEFT JOIN Staff s ON u.staff_id = s.staff_id
            WHERE u.role='doctor'
              AND (
                u.specialization IN ({})
                OR s.hire_date IS NULL
              )
              AND (s.hire_date IS NULL OR s.hire_date <= ?)
            ORDER BY u.full_name
        """.format(",".join("?"*len(FAMILY_SPECS))), (*FAMILY_SPECS, _min_hire))
        docs = cur.fetchall()
        if not docs:
            messagebox.showwarning("Увага",
                "Немає лікарів, які можуть бути сімейними\n"
                "(потрібна спеціальність: Терапевт / Сімейний лікар\n"
                "та стаж не менше 2 років)", parent=win)
            return
        fd_win = tk.Toplevel(win)
        fd_win.title("Призначити сімейного лікаря")
        fd_win.geometry("380x200")
        fd_win.configure(bg=c["panel"])
        tk.Label(fd_win, text=f"Пацієнт: {row_data[2]}", bg=c["panel"], fg=c["text"],
                 font=("Segoe UI", 10, "bold")).pack(pady=(12, 4))
        tk.Label(fd_win, text="Оберіть сімейного лікаря:", bg=c["panel"], fg=c["text"]).pack()
        doc_labels = [f"{d[1]} ({d[2] or 'Терапевт'})" for d in docs]
        doc_map = {f"{d[1]} ({d[2] or 'Терапевт'})": d[0] for d in docs}
        fd_var = tk.StringVar()
        combo_fd = ttk.Combobox(fd_win, textvariable=fd_var, values=["— Без сімейного лікаря —"] + doc_labels,
                                 state="readonly", width=36)
        cur.execute("SELECT family_doctor FROM Users WHERE username=?", (pat_username,))
        current_fd = cur.fetchone()
        combo_fd.set(current_fd[0] if current_fd and current_fd[0] else "— Без сімейного лікаря —")
        combo_fd.pack(pady=6)
        def save_fd():
            chosen = fd_var.get()
            doc_username = doc_map.get(chosen, None)
            cur.execute("UPDATE Users SET family_doctor=? WHERE username=?",
                        (doc_username, pat_username))
            conn.commit()
            refresh()
            fd_win.destroy()
            messagebox.showinfo("Готово", "Сімейного лікаря призначено!" if doc_username else "Сімейного лікаря знято!")
        tk.Button(fd_win, text="💾 Зберегти", bg="#28a745", fg="white", relief="flat",
                  command=save_fd).pack(pady=12)

    tk.Button(btn_frame, text="👨‍⚕️ Сімейний лікар", command=assign_family_doctor,
              bg="#6f42c1", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)

    # Кнопка масового створення аккаунтів (тільки для адміна)
    if get_user_role(curr_user) == "admin":
        def bulk_create_accounts():
            """Масове створення акаунтів через текстовий список"""
            bulk_win = tk.Toplevel(win)
            bulk_win.title("Масове створення акаунтів")
            bulk_win.geometry("600x560")
            bulk_win.configure(bg=c["panel"])
            tk.Label(bulk_win, text="📋 Масове створення акаунтів", font=("Segoe UI", 13, "bold"),
                     bg=c["panel"], fg=c["text"]).pack(pady=(12, 4))

            role_bk = tk.StringVar(value="patient")
            rf = tk.Frame(bulk_win, bg=c["panel"])
            rf.pack()
            tk.Radiobutton(rf, text="Пацієнти", variable=role_bk, value="patient",
                           bg=c["panel"], fg=c["text"], selectcolor=c["bg"]).pack(side="left", padx=10)
            tk.Radiobutton(rf, text="Лікарі", variable=role_bk, value="doctor",
                           bg=c["panel"], fg=c["text"], selectcolor=c["bg"]).pack(side="left", padx=10)

            tk.Label(bulk_win,
                     text="Формат: ПІБ | логін | пароль | телефон | email | дата(РРРР-ММ-ДД) | стать(M/F)",
                     bg=c["panel"], fg="#6c757d", font=("Segoe UI", 8), wraplength=560).pack()
            tk.Label(bulk_win,
                     text="Якщо пароль не вказати — пароль буде = логін (рекомендуємо змінити після входу).",
                     bg=c["panel"], fg="#e67e22", font=("Segoe UI", 8), wraplength=560).pack()
            tk.Label(bulk_win,
                     text="Наприклад: Іваненко Іван Іванович | ivan01 | pass123 | +380991234567 | ivan@mail.com | 1990-05-15 | M",
                     bg=c["panel"], fg="#6c757d", font=("Segoe UI", 7), wraplength=560).pack(pady=(0,4))

            txt = tk.Text(bulk_win, height=12, font=("Courier New", 9),
                          bg="#F8F9FA" if THEME_MODE == "light" else "#3a3a3a",
                          fg=c["text"], relief="solid", bd=1)
            txt.pack(fill="x", padx=12, pady=4)

            result_lbl = tk.Label(bulk_win, text="", bg=c["panel"], fg=c["text"],
                                  font=("Segoe UI", 9), wraplength=560, justify="left")
            result_lbl.pack(padx=12, fill="x")

            def do_bulk():
                lines = txt.get("1.0", tk.END).strip().splitlines()
                created, errors, created_info = 0, [], []
                for i, line in enumerate(lines, 1):
                    line = line.strip()
                    if not line: continue
                    parts = [p.strip() for p in line.split("|")]
                    if len(parts) < 7:
                        errors.append(f"Рядок {i}: замало полів (потрібно 7)")
                        continue
                    f_name = parts[0]
                    uname = parts[1] if len(parts) > 1 else ""
                    pwd_raw = parts[2].strip() if len(parts) > 2 else ""
                    ph = parts[3].strip() if len(parts) > 3 else ""
                    em = parts[4].strip() if len(parts) > 4 else ""
                    dob_str = parts[5].strip() if len(parts) > 5 else ""
                    gender = parts[6].strip() if len(parts) > 6 else "Інше"
                    # Якщо пароль не вказано — генеруємо з перших 4 цифр телефону
                    phone_clean = normalize_patient_phone(ph)
                    if not phone_clean:
                        errors.append(f"Рядок {i}: неправильний телефон"); continue
                    pwd = pwd_raw if pwd_raw else uname
                    # Перевірки
                    if cur.execute("SELECT 1 FROM Users WHERE username=?", (uname,)).fetchone():
                        errors.append(f"Рядок {i}: логін «{uname}» вже існує"); continue
                    gender_clean = normalize_patient_gender(gender)
                    try:
                        dob_clean = normalize_patient_dob(dob_str)
                    except Exception:
                        errors.append(f"Рядок {i}: неправильна дата"); continue
                    # Обмеження кількості
                    chosen_role = role_bk.get()
                    if chosen_role == "patient":
                        cur.execute("SELECT COUNT(*) FROM Patients")
                        if cur.fetchone()[0] >= MAX_TOTAL_PATIENTS:
                            errors.append(f"Рядок {i}: досягнуто ліміт пацієнтів ({MAX_TOTAL_PATIENTS})"); continue
                    else:
                        cur.execute("SELECT COUNT(*) FROM Users WHERE role='doctor'")
                        if cur.fetchone()[0] >= MAX_TOTAL_DOCTORS:
                            errors.append(f"Рядок {i}: досягнуто ліміт лікарів ({MAX_TOTAL_DOCTORS})"); continue
                    try:
                        patient_id = None
                        if chosen_role == "patient":
                            last, first, middle = split_full_name(f_name)
                            cur.execute("""INSERT INTO Patients (first_name, middle_name, last_name, dob, gender, phone)
                                           VALUES (?,?,?,?,?,?)""",
                                        (first, middle, last, dob_clean, gender_clean, phone_clean))
                            patient_id = cur.lastrowid
                        db_role = chosen_role if chosen_role == "doctor" else "patient"
                        cur.execute("""INSERT INTO Users (username, password_hash, role, patient_id, full_name, phone, email)
                                       VALUES (?,?,?,?,?,?,?)""",
                                    (uname, hash_password(pwd), db_role, patient_id, f_name,
                                     format_user_phone(ph), em))
                        conn.commit()
                        created += 1
                        auto_note = " [= логін]" if not pwd_raw else ""
                        created_info.append(f"  {uname} — пароль: {pwd}{auto_note}")
                    except Exception as e:
                        conn.rollback()
                        errors.append(f"Рядок {i}: {e}")
                msg = f"✅ Створено: {created}"
                if created_info:
                    msg += "\n\n🔑 Паролі (зберегти!):\n" + "\n".join(created_info[:15])
                if errors:
                    msg += "\n\n⚠️ Помилки:\n" + "\n".join(errors[:10])
                result_lbl.config(text=msg)
                refresh()

            tk.Button(bulk_win, text="🚀 Створити акаунти", bg="#007BFF", fg="white",
                      font=("Segoe UI", 11, "bold"), relief="flat", command=do_bulk).pack(pady=8)

        tk.Button(btn_frame, text="📋 Масове створення", command=bulk_create_accounts,
                  bg="#17a2b8", fg="white", font=("Segoe UI", 10),
                  relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)

    update_widget_theme(win, c)
    return win

def _build_doctors_window(initial_search=""):
    c = COLORS[THEME_MODE]
    win = tk.Toplevel(root)
    win.title("Лікарі та Заявки")
    win.geometry("900x600")
    win.configure(bg=c["bg"])

    # ── Пошук зверху ──
    search_frame = tk.Frame(win, bg=c["bg"])
    search_frame.pack(side="top", pady=6, fill="x", padx=10)
    tk.Label(search_frame, text="Пошук (ID, Логін, ПІБ, Спеціальність, Телефон):",
             bg=c["bg"], fg=c["text"], font=("Segoe UI", 10)).pack(side="left", padx=(0, 6))
    _doc_ent_bg = c["panel"] if THEME_MODE == "dark" else "#FFFFFF"
    search_entry = tk.Entry(search_frame, width=22, font=("Segoe UI", 10),
                            relief="flat", bg=_doc_ent_bg, fg=c["text"],
                            insertbackground=c["text"],
                            highlightbackground="#007BFF", highlightthickness=1)
    search_entry.pack(side="left")
    if initial_search:
        search_entry.insert(0, initial_search)

    # ── Кнопки керування знизу ──
    btn_frame = tk.Frame(win, bg=c["bg"])
    btn_frame.pack(side="bottom", pady=8)

    # Таблиця — займає решту простору (між пошуком та кнопками)
    cols = ("ID", "Логін", "ПІБ", "Спеціальність", "Телефон", "Статус")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for c_name in cols:
        tree.heading(c_name, text=c_name)
        if c_name == "ID": tree.column(c_name, width=50)
        elif c_name == "Логін": tree.column(c_name, width=90)
        elif c_name == "ПІБ": tree.column(c_name, width=200)
        elif c_name == "Спеціальність": tree.column(c_name, width=150)
        elif c_name == "Телефон": tree.column(c_name, width=150)
        else: tree.column(c_name, width=100)
    tree.pack(fill="both", expand=True, padx=10, pady=(0, 0))

    def refresh(search_text="", highlight_name=""):
        for i in tree.get_children(): tree.delete(i)
        if not search_text:
            cur.execute("""SELECT user_id, username, full_name, specialization, phone, role
                           FROM Users WHERE role IN ('doctor','pending_doctor')
                           ORDER BY full_name""")
        else:
            cur.execute("""SELECT user_id, username, full_name, specialization, phone, role
                           FROM Users WHERE role IN ('doctor','pending_doctor')
                           AND (full_name LIKE ? OR phone LIKE ? OR specialization LIKE ?
                                OR username LIKE ?)
                           ORDER BY full_name""",
                        (search_text, search_text, search_text, search_text))
        first_match = None
        for row in cur.fetchall():
            status = "⏳ Очікує" if row[5] == 'pending_doctor' else "✅ Активний"
            spec = row[3] if row[3] else "Не вказано"
            iid = tree.insert("", "end", values=(row[0], row[1], row[2], spec, row[4], status))
            if highlight_name and first_match is None:
                if highlight_name.lower() in str(row[2] or "").lower() \
                   or highlight_name.lower() in str(row[1] or "").lower():
                    first_match = iid
        if first_match:
            tree.selection_set(first_match)
            tree.see(first_match)

    if initial_search:
        refresh(f"%{initial_search}%", highlight_name=initial_search)
    else:
        refresh()

    # Пошук 
    def search_data():
        raw = search_entry.get().strip()
        if raw and raw.isdigit():
            # Search by user_id
            for i in tree.get_children(): tree.delete(i)
            cur.execute("""SELECT user_id, username, full_name, specialization, phone, role
                           FROM Users WHERE role IN ('doctor','pending_doctor')
                           AND user_id = ?""", (int(raw),))
            for row in cur.fetchall():
                status = "⏳ Очікує" if row[5] == 'pending_doctor' else "✅ Активний"
                spec = row[3] if row[3] else "Не вказано"
                iid = tree.insert("", "end", values=(row[0], row[1], row[2], spec, row[4], status))
                tree.selection_set(iid)
        else:
            refresh(f"%{raw}%" if raw else "", highlight_name=raw)

    search_entry.bind("<Return>", lambda e: search_data())

    tk.Button(search_frame, text="Знайти", command=search_data,
              bg="#007BFF", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=8).pack(side="left", padx=(6, 3))
    tk.Button(search_frame, text="Скинути",
              command=lambda: (search_entry.delete(0, tk.END), refresh()),
              bg="#6c757d", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=8).pack(side="left", padx=3)

    def action(act_type):
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть рядок!", parent=win)
        user = tree.item(item_id)['values'][1]  # index 1 = Логін (username)
        if act_type == "approve":
            cur.execute("SELECT COUNT(*) FROM Users WHERE role='doctor'")
            total_docs = cur.fetchone()[0]
            if total_docs >= MAX_TOTAL_DOCTORS:
                messagebox.showerror("Ліміт", f"Досягнуто максимум лікарів ({MAX_TOTAL_DOCTORS})!", parent=win)
                return
            cur.execute("SELECT specialization FROM Users WHERE username=?", (user,))
            spec_row = cur.fetchone()
            if spec_row and spec_row[0]:
                cur.execute("SELECT COUNT(*) FROM Users WHERE role='doctor' AND specialization=?", (spec_row[0],))
                spec_count = cur.fetchone()[0]
                if spec_count >= MAX_DOCTORS_PER_SPECIALIZATION:
                    messagebox.showerror("Ліміт", f"Вже є {MAX_DOCTORS_PER_SPECIALIZATION} лікарів зі спеціальністю «{spec_row[0]}»!\nМаксимум {MAX_DOCTORS_PER_SPECIALIZATION} лікарів однієї спеціалізації.", parent=win)
                    return
            cur.execute("UPDATE Users SET role='doctor' WHERE username=?", (user,))
        elif act_type == "delete" and messagebox.askyesno("Видалення", "Видалити лікаря?", parent=win):
            cur.execute("DELETE FROM Users WHERE username=?", (user,))
        conn.commit()
        refresh()
        update_navigation("admin")

    def edit_doctor():
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id: return messagebox.showwarning("Увага", "Виберіть лікаря!", parent=win)
        row_data = tree.item(item_id)['values']
        username = row_data[1]
        old_name = row_data[2]
        old_spec = row_data[3]
        edit_win = tk.Toplevel(win)
        edit_win.title("Спеціальність")
        edit_win.geometry("300x200")
        edit_win.configure(bg=c["panel"])
        tk.Label(edit_win, text=f"Лікар: {old_name}", bg=c["panel"], fg=c["text"]).pack(pady=10)
        professions = ["Терапевт", "Педіатр", "Дерматолог", "Окуліст", "Хірург",
                       "Стоматолог", "Кардіолог", "Невролог", "ЛОР"]
        combo_spec = ttk.Combobox(edit_win, values=professions, width=30)
        combo_spec.set(old_spec if old_spec != "Не вказано" else "Терапевт")
        combo_spec.pack()
        def save_doc():
            cur.execute("UPDATE Users SET specialization=? WHERE username=?",
                        (combo_spec.get(), username))
            conn.commit()
            refresh()
            edit_win.destroy()
        tk.Button(edit_win, text="💾 Зберегти", command=save_doc,
                  bg="#28a745", fg="white", relief="flat").pack(pady=20)

    tk.Button(btn_frame, text="➕ Додати", command=register_process,
              bg="#007BFF", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)
    tk.Button(btn_frame, text="✅ Підтвердити заявку",
              command=lambda: action("approve"),
              bg="#28a745", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)
    tk.Button(btn_frame, text="✏️ Професія", command=edit_doctor,
              bg="#ffc107", fg="black", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)
    tk.Button(btn_frame, text="❌ Видалити",
              command=lambda: action("delete"),
              bg="#dc3545", fg="white", font=("Segoe UI", 10),
              relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)

    if get_user_role(curr_user) == "admin":
        def bulk_create_doctors():
            bulk_win = tk.Toplevel(win)
            bulk_win.title("Масове створення лікарів")
            bulk_win.geometry("620x520")
            bulk_win.configure(bg=c["panel"])
            tk.Label(bulk_win, text="👨‍⚕️ Масове створення лікарів", font=("Segoe UI", 13, "bold"),
                     bg=c["panel"], fg=c["text"]).pack(pady=(12, 4))
            tk.Label(bulk_win, text="Формат: ПІБ | логін | пароль | телефон | email | спеціальність",
                     bg=c["panel"], fg="#6c757d", font=("Segoe UI", 8)).pack()
            tk.Label(bulk_win, text="Наприклад: Петренко Петро Петрович | petro01 | pass123 | +380991234567 | p@mail.com | Кардіолог",
                     bg=c["panel"], fg="#6c757d", font=("Segoe UI", 7), wraplength=580).pack(pady=(0,4))
            txt = tk.Text(bulk_win, height=12, font=("Courier New", 9),
                          bg="#F8F9FA" if THEME_MODE == "light" else "#3a3a3a",
                          fg=c["text"], relief="solid", bd=1)
            txt.pack(fill="x", padx=12, pady=4)
            result_lbl = tk.Label(bulk_win, text="", bg=c["panel"], fg=c["text"],
                                  font=("Segoe UI", 9), wraplength=580, justify="left")
            result_lbl.pack(padx=12, fill="x")

            def do_bulk_docs():
                lines = txt.get("1.0", tk.END).strip().splitlines()
                created, errors, created_info = 0, [], []
                for i, line in enumerate(lines, 1):
                    line = line.strip()
                    if not line: continue
                    parts = [p.strip() for p in line.split("|")]
                    if len(parts) < 6:
                        errors.append(f"Рядок {i}: замало полів (потрібно 6)"); continue
                    f_name, uname, pwd, ph, em, spec = parts[:6]
                    if cur.execute("SELECT 1 FROM Users WHERE username=?", (uname,)).fetchone():
                        errors.append(f"Рядок {i}: логін «{uname}» вже існує"); continue
                    cur.execute("SELECT COUNT(*) FROM Users WHERE role='doctor'")
                    if cur.fetchone()[0] >= MAX_TOTAL_DOCTORS:
                        errors.append(f"Рядок {i}: досягнуто ліміт лікарів ({MAX_TOTAL_DOCTORS})"); continue
                    cur.execute("SELECT COUNT(*) FROM Users WHERE role='doctor' AND specialization=?", (spec,))
                    if cur.fetchone()[0] >= MAX_DOCTORS_PER_SPECIALIZATION:
                        errors.append(f"Рядок {i}: ліміт по спеціалізації «{spec}» ({MAX_DOCTORS_PER_SPECIALIZATION})"); continue
                    phone_clean = normalize_patient_phone(ph)
                    if not phone_clean:
                        errors.append(f"Рядок {i}: неправильний телефон"); continue
                    try:
                        cur.execute("""INSERT INTO Users (username, password_hash, role, full_name, phone, email, specialization)
                                       VALUES (?,?,?,?,?,?,?)""",
                                    (uname, hash_password(pwd), "doctor", f_name,
                                     format_user_phone(ph), em, spec))
                        conn.commit()
                        created += 1
                    except Exception as e:
                        conn.rollback()
                        errors.append(f"Рядок {i}: {e}")
                msg = f"✅ Створено лікарів: {created}"
                if errors:
                    msg += "\n\n⚠️ Помилки:\n" + "\n".join(errors[:10])
                result_lbl.config(text=msg)
                refresh()
                update_navigation("admin")

            tk.Button(bulk_win, text="🚀 Створити лікарів", bg="#28a745", fg="white",
                      font=("Segoe UI", 11, "bold"), relief="flat", command=do_bulk_docs).pack(pady=8)

        tk.Button(btn_frame, text="📋 Масове створення", command=bulk_create_doctors,
                  bg="#17a2b8", fg="white", font=("Segoe UI", 10),
                  relief="flat", cursor="hand2", padx=10).pack(side="left", padx=8)

    update_widget_theme(win, c)
    return win

def open_audit_window():
    open_single_window("audit", _build_audit_window)

def _build_audit_window():
    win = tk.Toplevel(root)
    win.title("Аудит")
    win.geometry("980x560")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])

    tk.Label(win, text="📜 Журнал аудиту", font=("Segoe UI", 14, "bold"),
             bg=c["bg"], fg=c["text"]).pack(pady=(12, 2))

    filter_audit_frame = tk.Frame(win, bg=c["bg"])
    filter_audit_frame.pack(pady=(0, 6))
    tk.Label(filter_audit_frame, text="Фільтр по таблиці:", bg=c["bg"], fg=c["text"]).pack(side="left")
    audit_table_var = tk.StringVar(value="Всі")
    combo_audit = ttk.Combobox(filter_audit_frame, textvariable=audit_table_var,
                                values=["Всі", "Patients", "Users", "Appointments"],
                                state="readonly", width=16)
    combo_audit.pack(side="left", padx=6)
    tk.Label(filter_audit_frame, text="Операція:", bg=c["bg"], fg=c["text"]).pack(side="left", padx=(10,0))
    audit_op_var = tk.StringVar(value="Всі")
    combo_op = ttk.Combobox(filter_audit_frame, textvariable=audit_op_var,
                             values=["Всі", "INSERT", "UPDATE", "DELETE"],
                             state="readonly", width=12)
    combo_op.pack(side="left", padx=6)

    cols = ("ID", "Таблиця", "Запис", "Операція", "Коли", "Хто")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
    tree.column("ID", width=50)
    tree.column("Таблиця", width=110)
    tree.column("Запис", width=70)
    tree.column("Операція", width=90)
    tree.column("Коли", width=160)
    tree.column("Хто", width=110)
    tree.pack(fill="both", expand=True, padx=12, pady=6)

    details = tk.Text(win, height=8, wrap="word", font=("Segoe UI", 10),
                      bg=c["panel"], fg=c["text"], relief="solid", bd=1)
    details.pack(fill="x", padx=12, pady=(0, 10))

    rows_cache = {}

    def refresh():
        rows_cache.clear()
        for item in tree.get_children():
            tree.delete(item)

        table_f = audit_table_var.get()
        op_f = audit_op_var.get()
        query = "SELECT log_id, table_name, record_id, operation, changed_at, changed_by, old_data, new_data FROM Audit_Logs WHERE 1=1"
        params = []
        if table_f != "Всі":
            query += " AND table_name=?"; params.append(table_f)
        if op_f != "Всі":
            query += " AND operation=?"; params.append(op_f)
        query += " ORDER BY log_id DESC"

        cur.execute(query, params)
        rows = cur.fetchall()
        for row in rows:
            rows_cache[row["log_id"]] = row
            tree.insert("", "end", values=(
                row["log_id"],
                row["table_name"],
                row["record_id"],
                row["operation"],
                row["changed_at"],
                row["changed_by"] or "system",
            ))

        details.configure(state="normal")
        details.delete("1.0", tk.END)
        if rows:
            details.insert("1.0", "Оберіть запис, щоб побачити old_data / new_data.")
        else:
            details.insert("1.0", "У журналі аудиту ще немає записів.")
        details.configure(state="disabled")

    def show_details(_event=None):
        item_id = tree.selection()[0] if tree.selection() else tree.focus()
        if not item_id:
            return

        log_id = tree.item(item_id)["values"][0]
        row = rows_cache.get(log_id)
        if row is None:
            return

        old_data = row["old_data"] or "—"
        new_data = row["new_data"] or "—"
        payload = (
            f"Операція: {row['operation']}\n"
            f"Таблиця: {row['table_name']}\n"
            f"Запис ID: {row['record_id']}\n"
            f"Коли: {row['changed_at']}\n"
            f"Хто: {row['changed_by'] or 'system'}\n\n"
            f"Було:\n{old_data}\n\n"
            f"Стало:\n{new_data}"
        )
        details.configure(state="normal")
        details.delete("1.0", tk.END)
        details.insert("1.0", payload)
        details.configure(state="disabled")

    tree.bind("<<TreeviewSelect>>", show_details)
    audit_table_var.trace_add("write", lambda *a: refresh())
    audit_op_var.trace_add("write", lambda *a: refresh())
    tk.Button(win, text="🔄 Оновити", bg="#007BFF", fg="white",
              relief="flat", command=refresh).pack(pady=(0, 10))

    refresh()
    update_widget_theme(win, c)
    return win

def open_services_window():
    open_single_window("services", _build_services_window)

def _load_services_from_db():
    """Завантажити послуги з таблиці Procedures. Якщо порожня — повернути дефолтні."""
    cur.execute("SELECT proc_id, name, cost FROM Procedures ORDER BY proc_id")
    rows = cur.fetchall()
    if not rows:
        return None  

    # Категорії визначаємо за назвою (зберігаємо у форматі "Категорія||Назва" в полі name)
    cat_dict = {}
    for row in rows:
        full_name = row[1] or ""
        if "||" in full_name:
            cat, name = full_name.split("||", 1)
        else:
            cat, name = "🩺 Консультації", full_name
        cost = row[2]
        price_str = "Безкоштовно" if cost == 0 else f"{int(cost)} грн"
        if cat not in cat_dict:
            cat_dict[cat] = []
        cat_dict[cat].append((name, price_str))
    return [(cat, items) for cat, items in cat_dict.items()]

def _save_services_to_db():
    """Зберегти поточний SERVICES у таблицю Procedures."""
    cur.execute("DELETE FROM Procedures")
    for category, items in SERVICES:
        for name, price_str in items:
            digits = "".join(ch for ch in price_str if ch.isdigit())
            cost = float(digits) if digits else 0.0
            cur.execute("INSERT INTO Procedures (name, cost) VALUES (?, ?)",
                        (f"{category}||{name}", cost))
    conn.commit()

# Дефолтні послуги — використовуються якщо БД порожня
_DEFAULT_SERVICES = [
    ("🩺 Консультації (загальні)", [
        ("Первинний огляд лікаря", "150 грн"),
        ("Повторна консультація", "100 грн"),
        ("Діагностика симптомів", "180 грн"),
        ("Ведення хронічних хвороб", "200 грн"),
    ]),
    ("👁️ Окуліст", [
        ("Огляд органів зору", "200 грн"),
        ("Вимірювання внутрішньоочного тиску", "120 грн"),
        ("Корекція зору (підбір лінз/окулярів)", "180 грн"),
        ("Лікування захворювань рогівки", "300 грн"),
        ("Огляд очного дна", "250 грн"),
    ]),
    ("🫀 Кардіолог", [
        ("ЕКГ (електрокардіографія)", "200 грн"),
        ("Консультація кардіолога", "280 грн"),
        ("Добовий моніторинг артеріального тиску", "350 грн"),
        ("Ехокардіографія (УЗД серця)", "500 грн"),
    ]),
    ("🦴 Хірург", [
        ("Хірургічна консультація", "250 грн"),
        ("Перев'язка рани", "80 грн"),
        ("Видалення новоутворень (малі)", "600 грн"),
        ("Зняття швів", "60 грн"),
    ]),
    ("🧠 Невролог", [
        ("Консультація невролога", "260 грн"),
        ("Рефлексотерапія", "320 грн"),
        ("Електроенцефалографія (ЕЕГ)", "400 грн"),
    ]),
    ("🦷 Стоматолог", [
        ("Огляд та консультація", "100 грн"),
        ("Лікування карієсу", "700 грн"),
        ("Видалення зуба", "500 грн"),
        ("Чищення зубів (ультразвук)", "600 грн"),
    ]),
    ("🧪 Аналізи та діагностика", [
        ("Загальний аналіз крові", "120 грн"),
        ("Загальний аналіз сечі", "90 грн"),
        ("Рівень цукру в крові (глюкоза)", "80 грн"),
        ("Біохімічний аналіз крові", "260 грн"),
        ("Аналіз на холестерин", "130 грн"),
        ("Пікфлоуметрія (функція легень)", "110 грн"),
    ]),
    ("💉 Процедури", [
        ("Внутрішньом'язова ін'єкція", "60 грн"),
        ("Внутрішньовенна крапельниця", "180 грн"),
        ("Вимірювання артеріального тиску", "Безкоштовно"),
    ]),
]

_loaded = _load_services_from_db()
SERVICES = _loaded if _loaded is not None else [
    (cat, list(items)) for cat, items in _DEFAULT_SERVICES
]

if _loaded is None:
    _save_services_to_db()

def _build_services_window():
    win = tk.Toplevel(root)
    win.title("Послуги клініки GoodLife")
    win.geometry("700x600")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])

    tk.Label(win, text="💊 Послуги клініки GoodLife", font=("Segoe UI", 15, "bold"),
             bg=c["bg"], fg="#007BFF").pack(pady=(18, 5))
    tk.Label(win, text="Ми дбаємо про ваше здоров'я — якісно та доступно",
             font=("Segoe UI", 10), bg=c["bg"], fg=c["text"]).pack(pady=(0, 14))

    # Перевіряємо роль для показу кнопок редагування
    user_role = get_user_role(curr_user) if curr_user else None
    can_edit = user_role in ("admin", "doctor")

    canvas = tk.Canvas(win, bg=c["bg"], highlightthickness=0)
    scrollbar = ttk.Scrollbar(win, orient="vertical", command=canvas.yview)
    scroll_frame = tk.Frame(canvas, bg=c["bg"])

    scroll_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
    canvas.configure(yscrollcommand=scrollbar.set)

    canvas.pack(side="left", fill="both", expand=True, padx=10)
    scrollbar.pack(side="right", fill="y")

    # Зберігаємо всі послуги у списку для редагування
    service_entries = []  # [(category_idx, item_idx, name_label, price_label)]

    def rebuild_services():
        _save_services_to_db()
        for widget in scroll_frame.winfo_children():
            widget.destroy()
        service_entries.clear()

        for cat_idx, (category, items) in enumerate(SERVICES):
            cat_frame = tk.Frame(scroll_frame, bg=c["panel"], relief="solid", bd=1)
            cat_frame.pack(fill="x", padx=10, pady=8)

            cat_header = tk.Frame(cat_frame, bg=c["panel"])
            cat_header.pack(fill="x", padx=14, pady=(10, 4))

            tk.Label(cat_header, text=category, font=("Segoe UI", 12, "bold"),
                     bg=c["panel"], fg="#007BFF", anchor="w").pack(side="left")

            if can_edit:
                def add_service(ci=cat_idx):
                    add_win = tk.Toplevel(win)
                    add_win.title("Додати послугу")
                    add_win.geometry("360x320")
                    add_win.configure(bg=c["panel"])
                    add_win.resizable(False, False)

                    tk.Label(add_win, text="Назва послуги:", bg=c["panel"], fg=c["text"]).pack(pady=(12,0))
                    ent_name = tk.Entry(add_win, width=38, font=("Segoe UI", 10),
                                        highlightthickness=1, highlightbackground="#007BFF", relief="flat")
                    ent_name.pack(pady=4, padx=10)

                    # Блок підказок — список збігів з існуючих послуг
                    suggest_frame = tk.Frame(add_win, bg=c["panel"])
                    suggest_frame.pack(fill="x", padx=10)
                    suggest_lbl = tk.Label(suggest_frame, text="", font=("Segoe UI", 8),
                                           bg=c["panel"], fg="#6c757d", anchor="w", justify="left")
                    suggest_lbl.pack(fill="x")

                    # Список усіх існуючих назв по всіх категоріях
                    def get_all_service_names():
                        names = []
                        for _, items in SERVICES:
                            for nm, pr in items:
                                names.append((nm, pr))
                        return names

                    suggestion_buttons = []

                    def clear_suggestions():
                        for btn in suggestion_buttons:
                            btn.destroy()
                        suggestion_buttons.clear()
                        suggest_lbl.config(text="")

                    selected_existing = [None]  # [None] або [(name, price)] якщо вибрали з підказки

                    def on_name_type(event=None):
                        typed = ent_name.get().strip().lower()
                        clear_suggestions()
                        selected_existing[0] = None
                        if not typed:
                            return
                        matches = [(nm, pr) for nm, pr in get_all_service_names()
                                   if typed in nm.lower()]
                        if matches:
                            suggest_lbl.config(text="Вже є в базі — клікни щоб редагувати або додай нову:")
                            for nm, pr in matches[:5]:
                                def pick(n=nm, p=pr):
                                    ent_name.delete(0, tk.END)
                                    ent_name.insert(0, n)
                                    digits = "".join(ch for ch in p if ch.isdigit())
                                    ent_price.delete(0, tk.END)
                                    ent_price.insert(0, digits)
                                    clear_suggestions()
                                    selected_existing[0] = (n, p)
                                btn_s = tk.Button(suggest_frame,
                                                  text=f"  {nm}   {pr}",
                                                  font=("Segoe UI", 9), bg="#e8f5e9",
                                                  fg="#155724", relief="flat", anchor="w",
                                                  cursor="hand2", command=pick)
                                btn_s.pack(fill="x", pady=1)
                                suggestion_buttons.append(btn_s)

                    def on_tab_complete(event):
                        typed = ent_name.get().strip().lower()
                        if not typed:
                            return
                        for nm, pr in get_all_service_names():
                            if nm.lower().startswith(typed) and nm.lower() != typed:
                                ent_name.delete(0, tk.END)
                                ent_name.insert(0, nm)
                                ent_name.select_range(len(typed), tk.END)
                                digits = "".join(ch for ch in pr if ch.isdigit())
                                ent_price.delete(0, tk.END)
                                ent_price.insert(0, digits)
                                selected_existing[0] = (nm, pr)
                                clear_suggestions()
                                return "break"

                    ent_name.bind("<KeyRelease>", on_name_type)
                    ent_name.bind("<Tab>", on_tab_complete)

                    tk.Label(add_win, text="Ціна (тільки цифри, грн додається автоматично):",
                             bg=c["panel"], fg=c["text"]).pack(pady=(6,0))
                    price_frame = tk.Frame(add_win, bg=c["panel"])
                    price_frame.pack(pady=4)
                    ent_price = tk.Entry(price_frame, width=10, font=("Segoe UI", 10))
                    ent_price.pack(side="left")
                    tk.Label(price_frame, text=" грн", font=("Segoe UI", 10), bg=c["panel"], fg="#28a745").pack(side="left")

                    def only_digits_add(event):
                        if event.keysym in ("Left", "Right", "Home", "End", "BackSpace", "Delete"):
                            return
                        pos = ent_price.index(tk.INSERT)
                        raw = ent_price.get()
                        val = "".join(c2 for c2 in raw if c2.isdigit())
                        if val != raw:
                            ent_price.delete(0, tk.END)
                            ent_price.insert(0, val)
                            ent_price.icursor(min(pos, len(val)))
                    ent_price.bind("<KeyRelease>", only_digits_add)

                    def do_add():
                        nm = ent_name.get().strip()
                        pr_digits = ent_price.get().strip()
                        if not nm or not pr_digits:
                            messagebox.showwarning("Увага", "Заповніть обидва поля!", parent=add_win)
                            return
                        # Якщо вибрали існуючу — редагуємо її (знаходимо і оновлюємо)
                        if selected_existing[0] is not None:
                            old_nm = selected_existing[0][0]
                            for sc_idx, (_, sc_items) in enumerate(SERVICES):
                                for sc_ii, (sc_nm, _) in enumerate(sc_items):
                                    if sc_nm == old_nm:
                                        SERVICES[sc_idx][1][sc_ii] = (nm, f"{pr_digits} грн")
                                        add_win.destroy()
                                        rebuild_services()
                                        return
                        SERVICES[ci][1].append((nm, f"{pr_digits} грн"))
                        add_win.destroy()
                        rebuild_services()

                    tk.Button(add_win, text="➕ Додати / 💾 Зберегти", bg="#28a745", fg="white",
                              relief="flat", command=do_add).pack(pady=10)

                tk.Button(cat_header, text="➕ Додати послугу", font=("Segoe UI", 9),
                          bg="#28a745", fg="white", relief="flat", cursor="hand2",
                          command=add_service).pack(side="right")

            for item_idx, (name, price) in enumerate(items):
                row = tk.Frame(cat_frame, bg=c["panel"])
                row.pack(fill="x", padx=14, pady=2)
                tk.Label(row, text=f"• {name}", font=("Segoe UI", 10),
                         bg=c["panel"], fg=c["text"], anchor="w").pack(side="left")
                price_lbl = tk.Label(row, text=price, font=("Segoe UI", 10, "bold"),
                         bg=c["panel"], fg="#28a745", anchor="e")
                price_lbl.pack(side="right" if not can_edit else "left", padx=(8,0))

                if can_edit:
                    def edit_price(ci=cat_idx, ii=item_idx):
                        old_name, old_price = SERVICES[ci][1][ii]
                        # Витягуємо тільки цифри зі старої ціни
                        old_digits = "".join(ch for ch in old_price if ch.isdigit())
                        edit_win = tk.Toplevel(win)
                        edit_win.title("Редагування послуги")
                        edit_win.geometry("320x210")
                        edit_win.configure(bg=c["panel"])
                        tk.Label(edit_win, text="Назва:", bg=c["panel"], fg=c["text"]).pack(pady=(12,0))
                        ent_n = tk.Entry(edit_win, width=35, font=("Segoe UI", 10))
                        ent_n.insert(0, old_name)
                        ent_n.pack(pady=3)
                        tk.Label(edit_win, text="Ціна (тільки цифри):", bg=c["panel"], fg=c["text"]).pack()
                        pf = tk.Frame(edit_win, bg=c["panel"])
                        pf.pack(pady=3)
                        ent_p = tk.Entry(pf, width=10, font=("Segoe UI", 10))
                        ent_p.insert(0, old_digits)
                        ent_p.pack(side="left")
                        tk.Label(pf, text=" грн", font=("Segoe UI", 10), bg=c["panel"], fg="#28a745").pack(side="left")
                        def only_digits_edit(event, ep=ent_p):
                            # Пропускаємо навігаційні клавіші — не чіпаємо вміст
                            if event.keysym in ("Left", "Right", "Home", "End", "BackSpace", "Delete"):
                                return
                            pos = ep.index(tk.INSERT)
                            raw = ep.get()
                            val = "".join(ch for ch in raw if ch.isdigit())
                            if val != raw:
                                ep.delete(0, tk.END)
                                ep.insert(0, val)
                                ep.icursor(min(pos, len(val)))
                        ent_p.bind("<KeyRelease>", only_digits_edit)
                        def do_save(ci=ci, ii=ii):
                            nn = ent_n.get().strip()
                            np_ = ent_p.get().strip()
                            if not nn or not np_:
                                messagebox.showwarning("Увага", "Заповніть поля!", parent=edit_win)
                                return
                            SERVICES[ci][1][ii] = (nn, f"{np_} грн")
                            edit_win.destroy()
                            rebuild_services()
                        tk.Button(edit_win, text="💾 Зберегти", bg="#007BFF", fg="white",
                                  relief="flat", command=do_save).pack(pady=10)

                    def delete_service(ci=cat_idx, ii=item_idx):
                        sname = SERVICES[ci][1][ii][0]
                        if messagebox.askyesno("Видалення", f"Видалити послугу «{sname}»?", parent=win):
                            SERVICES[ci][1].pop(ii)
                            rebuild_services()

                    tk.Button(row, text="🗑️", font=("Segoe UI", 9), bg=c["panel"],
                              fg="#dc3545", relief="flat", cursor="hand2",
                              command=delete_service).pack(side="right", padx=(2, 0))
                    tk.Button(row, text="✏️", font=("Segoe UI", 9), bg=c["panel"],
                              fg="#007BFF", relief="flat", cursor="hand2",
                              command=edit_price).pack(side="right")

            tk.Frame(cat_frame, bg=c["panel"], height=8).pack()

    rebuild_services()

    # Кнопка запису для пацієнта
    if curr_user:
        cur.execute("SELECT role FROM Users WHERE username=?", (curr_user,))
        res = cur.fetchone()
        if res and res[0] == "patient":
            tk.Button(win, text="📅 Записатись до лікаря", font=("Segoe UI", 11, "bold"),
                      bg="#007BFF", fg="white", relief="flat", cursor="hand2",
                      command=lambda: (win.destroy(), open_booking())).pack(pady=12)

    return win


def open_booking(preselect_doctor=None):
    """Вікно запису пацієнта до лікаря"""
    if not curr_user:
        messagebox.showwarning("Увага", "Треба увійти!")
        return
    open_single_window("booking", lambda: _build_booking_window(preselect_doctor))

def _build_booking_window(preselect_doctor=None):
    _real_win = tk.Toplevel(root)
    _real_win.title("Запис до лікаря")
    _real_win.geometry("560x680")
    _real_win.resizable(False, True)
    c = COLORS[THEME_MODE]
    _real_win.configure(bg=c["panel"])

    # ── Скролюємий контент ──
    _main_canvas = tk.Canvas(_real_win, bg=c["panel"], highlightthickness=0)
    _main_sb = ttk.Scrollbar(_real_win, orient="vertical", command=_main_canvas.yview)
    _scroll_frame = tk.Frame(_main_canvas, bg=c["panel"])
    _scroll_frame.bind("<Configure>", lambda e: _main_canvas.configure(
        scrollregion=_main_canvas.bbox("all")))
    _main_canvas.create_window((0, 0), window=_scroll_frame, anchor="nw")
    _main_canvas.configure(yscrollcommand=_main_sb.set)
    _main_canvas.pack(side="left", fill="both", expand=True)
    _main_sb.pack(side="right", fill="y")
    _real_win.bind("<MouseWheel>",
        lambda e: _main_canvas.yview_scroll(-1 * (e.delta // 120), "units"))

    win = _scroll_frame  # alias для зручності

    from datetime import date as _date_cls, timedelta as _tdelta, datetime as _dt_cls
    import calendar as _cal_mod

    tk.Label(win, text="📅 Запис до лікаря", font=("Segoe UI", 14, "bold"),
             bg=c["panel"], fg=c["text"]).pack(pady=(14, 6))

    # ── Крок 1: вибір лікаря ──
    tk.Label(win, text="Оберіть лікаря:", bg=c["panel"], fg=c["text"],
             font=("Segoe UI", 10)).pack()
    cur.execute("""SELECT username, full_name, specialization FROM Users
                   WHERE role='doctor' ORDER BY full_name""")
    doctors = cur.fetchall()
    doctor_labels = [f"{r[1]} ({r[2] or 'Лікар'})" for r in doctors]
    doctor_map = {f"{r[1]} ({r[2] or 'Лікар'})": r[0] for r in doctors}

    doctor_var = tk.StringVar()
    combo_doc = ttk.Combobox(win, textvariable=doctor_var, values=doctor_labels,
                              state="readonly", width=38, font=("Segoe UI", 11))
    combo_doc.pack(pady=5)

    # ── Розділювач (спочатку прихований) ──
    sep_lbl = tk.Label(win, text="", bg=c["panel"])

    # ── Крок 2+: дата, час, послуги, причина — спочатку приховані ──
    steps_frame = tk.Frame(win, bg=c["panel"])
    # НЕ pack'аємо — з'явиться після вибору лікаря

    _today = _date_cls.today()
    _max_date = _today + _tdelta(days=30)
    _cal_month = [_today.year, _today.month]
    _selected_date = [None]

    # ── Міні-календар ──
    tk.Label(steps_frame, text="Оберіть дату прийому:", bg=c["panel"], fg=c["text"],
             font=("Segoe UI", 10)).pack(pady=(10, 0))

    cal_outer = tk.Frame(steps_frame, bg=c["panel"])
    cal_outer.pack(pady=1)
    cal_header = tk.Frame(cal_outer, bg=c["panel"])
    cal_header.pack(fill="x")
    cal_title = tk.Label(cal_header, text="", bg=c["panel"], fg=c["text"],
                         font=("Segoe UI", 9, "bold"), width=14)
    cal_title.pack(side="left", padx=4)
    cal_grid = tk.Frame(cal_outer, bg=c["panel"])
    cal_grid.pack()

    ent_date_var = tk.StringVar()

    def _count_slots_taken_day(doc_username, iso_date):
        cur.execute(
            "SELECT COUNT(*) FROM Appointments WHERE doctor_username=? AND appt_date=? AND status!='cancelled'",
            (doc_username, iso_date))
        return cur.fetchone()[0]

    def _day_color(doc_username, d):
        TOTAL_SLOTS = 18
        iso = d.isoformat()
        taken = _count_slots_taken_day(doc_username, iso) if doc_username else 0
        if taken >= TOTAL_SLOTS:
            return "#dc3545", "white"
        elif taken >= TOTAL_SLOTS // 2:
            return "#fd7e14", "white"
        else:
            return "#28a745", "white"

    def _rebuild_calendar(*_args):
        for w in cal_grid.winfo_children():
            w.destroy()
        yr, mo = _cal_month
        cal_title.config(text=_date_cls(yr, mo, 1).strftime("%B %Y"))
        for col, wd in enumerate(["Пн","Вт","Ср","Чт","Пт","Сб","Нд"]):
            tk.Label(cal_grid, text=wd, font=("Segoe UI", 8, "bold"),
                     bg=c["panel"], fg="#6c757d", width=3).grid(row=0, column=col, padx=1)
        doc_label = doctor_var.get()
        doc_username = doctor_map.get(doc_label)
        weeks = _cal_mod.monthcalendar(yr, mo)
        for r, week in enumerate(weeks, 1):
            for col, day_n in enumerate(week):
                if day_n == 0:
                    tk.Label(cal_grid, text="", bg=c["panel"], width=3).grid(row=r, column=col)
                    continue
                d = _date_cls(yr, mo, day_n)
                is_selected = _selected_date[0] == d
                is_past = d < _today
                is_too_far = d > _max_date
                is_unavail = is_past or is_too_far
                if is_selected:
                    bg, fg = "#007BFF", "white"
                elif is_unavail:
                    bg, fg = c["panel"], "#adb5bd"
                else:
                    bg, fg = _day_color(doc_username, d)
                state = "disabled" if is_unavail else "normal"
                cursor_ = "arrow" if is_unavail else "hand2"
                def _pick(dt=d):
                    _selected_date[0] = dt
                    ent_date_var.set(dt.strftime("%d.%m.%Y"))
                    _rebuild_calendar()
                    update_time_slots()
                btn_d = tk.Button(cal_grid, text=str(day_n),
                                  font=("Segoe UI", 7, "bold" if is_selected else "normal"),
                                  bg=bg, fg=fg, width=2,
                                  relief="flat" if not is_selected else "solid",
                                  bd=1, state=state, cursor=cursor_, command=_pick)
                btn_d.grid(row=r, column=col, padx=1, pady=0, ipady=0)

    def _prev_month():
        yr, mo = _cal_month
        if mo == 1: _cal_month[0] -= 1; _cal_month[1] = 12
        else: _cal_month[1] -= 1
        _rebuild_calendar()

    def _next_month():
        yr, mo = _cal_month
        if mo == 12: _cal_month[0] += 1; _cal_month[1] = 1
        else: _cal_month[1] += 1
        _rebuild_calendar()

    tk.Button(cal_header, text="◀", bg=c["panel"], fg=c["text"], relief="flat",
              cursor="hand2", font=("Segoe UI", 10), command=_prev_month).pack(side="left")
    tk.Button(cal_header, text="▶", bg=c["panel"], fg=c["text"], relief="flat",
              cursor="hand2", font=("Segoe UI", 10), command=_next_month).pack(side="right")

    # Легенда дат
    leg_cal = tk.Frame(cal_outer, bg=c["panel"])
    leg_cal.pack(pady=(2, 0))
    for lbg, lfg, ltxt in [("#28a745","white","🟢 Вільно"), ("#fd7e14","white","🟠 Майже повний"),
                             ("#dc3545","white","🔴 Зайнятий"), ("#adb5bd",c["text"],"⬜ Недоступно")]:
        tk.Label(leg_cal, text=ltxt, bg=lbg, fg=lfg, font=("Segoe UI", 6), padx=2,
                 relief="flat").pack(side="left", padx=1)

    _bk_bg = c["panel"] if THEME_MODE == "dark" else "#FFFFFF"
    ent_date = tk.Entry(steps_frame, font=("Segoe UI", 10), width=16,
                        textvariable=ent_date_var,
                        bg=_bk_bg, fg=c["text"], insertbackground=c["text"],
                        relief="solid", highlightbackground="#007BFF", highlightthickness=1,
                        state="readonly")
    ent_date.pack(pady=(1, 0))

    # ── Слоти часу ──
    ALL_TIME_SLOTS = ["08:00","08:30","09:00","09:30","10:00","10:30",
                      "11:00","11:30","12:00","13:00","13:30","14:00",
                      "14:30","15:00","15:30","16:00","16:30","17:00"]

    tk.Label(steps_frame, text="Час прийому:", bg=c["panel"], fg=c["text"],
             font=("Segoe UI", 10)).pack()

    time_var = tk.StringVar()
    slots_outer = tk.Frame(steps_frame, bg=c["panel"])
    slots_outer.pack(pady=2)
    slots_frame = tk.Frame(slots_outer, bg=c["panel"],
                           highlightbackground="#dee2e6", highlightthickness=1, pady=6)
    slots_frame.pack(padx=10)
    _slot_buttons = {}

    def update_time_slots(*_):
        for w2 in slots_frame.winfo_children():
            w2.destroy()
        _slot_buttons.clear()

        doc_label = doctor_var.get()
        doc_username = doctor_map.get(doc_label)
        iso_date = _selected_date[0].isoformat() if _selected_date[0] else None

        taken_by_doc = set()
        taken_by_pat = set()
        shift_blocked = set()
        now_time = None
        MORNING_SLOTS = {"08:00","08:30","09:00","09:30","10:00","10:30","11:00","11:30","12:00"}
        EVENING_SLOTS = {"13:00","13:30","14:00","14:30","15:00","15:30","16:00","16:30","17:00"}
        shift_alt_name = None

        if doc_username and iso_date:
            cur.execute("SELECT appt_time FROM Appointments WHERE doctor_username=? AND appt_date=? AND status!='cancelled'",
                        (doc_username, iso_date))
            taken_by_doc = {r[0] for r in cur.fetchall()}
            cur.execute("SELECT appt_time FROM Appointments WHERE patient_username=? AND appt_date=? AND status!='cancelled'",
                        (curr_user, iso_date))
            taken_by_pat = {r[0] for r in cur.fetchall()}

            if _selected_date[0] == _today:
                from datetime import datetime as _dtn
                now_time = _dtn.now().time()

            cur.execute("SELECT username FROM Users WHERE role='doctor' AND username!=?", (doc_username,))
            other_docs = [r[0] for r in cur.fetchall()]
            morning_taken = 0; evening_taken = 0
            for od in other_docs:
                cur.execute("SELECT appt_time FROM Appointments WHERE doctor_username=? AND appt_date=? AND status!='cancelled'",
                            (od, iso_date))
                od_slots = {r[0] for r in cur.fetchall()}
                morning_taken += len(od_slots & MORNING_SLOTS)
                evening_taken += len(od_slots & EVENING_SLOTS)

            doc_taken_morning = len(taken_by_doc & MORNING_SLOTS)
            doc_taken_evening = len(taken_by_doc & EVENING_SLOTS)

            if doc_taken_morning >= doc_taken_evening:
                shift_blocked = EVENING_SLOTS
            else:
                shift_blocked = MORNING_SLOTS

        if not iso_date:
            tk.Label(slots_frame, text="Оберіть дату для перегляду слотів",
                     font=("Segoe UI", 9), bg=c["panel"], fg="#6c757d").grid(row=0, column=0, columnspan=6, pady=8)
            return

        cols_per_row = 6
        for idx, slot in enumerate(ALL_TIME_SLOTS):
            row_i = idx // cols_per_row
            col_i = idx % cols_per_row
            is_taken = slot in taken_by_doc or slot in taken_by_pat
            is_shift_off = slot in shift_blocked
            is_past = False
            if now_time:
                try:
                    sh, sm = map(int, slot.split(":"))
                    from datetime import time as _time
                    is_past = _time(sh, sm) < now_time
                except Exception:
                    pass
            if is_taken:
                bg_color, fg_color, state, cursor = "#dc3545", "white", "disabled", "arrow"
            elif is_past:
                bg_color, fg_color, state, cursor = "#adb5bd", "#6c757d", "disabled", "arrow"
            elif is_shift_off:
                bg_color, fg_color, state, cursor = "#dee2e6", "#adb5bd", "disabled", "arrow"
            else:
                bg_color, fg_color, state, cursor = "#e8f5e9", "#155724", "normal", "hand2"

            selected_bg = "#007BFF"

            def make_select(s=slot, b_normal=bg_color, b_state=state):
                def on_click():
                    if b_state == "disabled": return
                    time_var.set(s)
                    for sl, btn in _slot_buttons.items():
                        if sl == s:
                            btn.configure(bg=selected_bg, fg="white", relief="solid")
                        else:
                            _restore_btn(sl)
                return on_click

            def _restore_btn(sl):
                if sl not in _slot_buttons: return
                btn = _slot_buttons[sl]
                if sl in taken_by_doc or sl in taken_by_pat:
                    btn.configure(bg="#dc3545", fg="white", relief="flat")
                elif sl in shift_blocked:
                    btn.configure(bg="#dee2e6", fg="#adb5bd", relief="flat")
                elif now_time:
                    try:
                        sh2, sm2 = map(int, sl.split(":"))
                        from datetime import time as _time2
                        if _time2(sh2, sm2) < now_time:
                            btn.configure(bg="#adb5bd", fg="#6c757d", relief="flat")
                            return
                    except Exception:
                        pass
                    btn.configure(bg="#e8f5e9", fg="#155724", relief="flat")
                else:
                    btn.configure(bg="#e8f5e9", fg="#155724", relief="flat")

            btn = tk.Button(slots_frame, text=slot,
                            font=("Segoe UI", 9, "bold"), width=6,
                            bg=selected_bg if time_var.get() == slot else bg_color,
                            fg="white" if time_var.get() == slot else fg_color,
                            relief="solid" if time_var.get() == slot else "flat",
                            bd=1, state=state, cursor=cursor,
                            command=make_select(slot))
            btn.grid(row=row_i, column=col_i, padx=3, pady=3, ipady=2)
            _slot_buttons[slot] = btn

        if time_var.get() in (taken_by_doc | taken_by_pat | shift_blocked):
            time_var.set("")

        for w2 in slots_outer.winfo_children():
            if hasattr(w2, '_is_legend'): w2.destroy()
        legend = tk.Frame(slots_outer, bg=c["panel"])
        legend._is_legend = True
        legend.pack(pady=(2, 0))
        for leg_bg, leg_fg, leg_txt in [
            ("#e8f5e9","#155724","🟢 Вільний"),
            ("#dc3545","white","🔴 Зайнятий"),
            ("#dee2e6","#adb5bd","◻️ Чужа зміна"),
            ("#adb5bd","#6c757d","⬜ Минув/Недост."),
        ]:
            tk.Label(legend, text=leg_txt, bg=leg_bg, fg=leg_fg,
                     font=("Segoe UI", 7), padx=3, pady=1,
                     relief="flat").pack(side="left", padx=2)

    # ── Послуги ──
    SPEC_CAT_MAP = {
        "окуліст": "👁️", "офтальмолог": "👁️",
        "кардіолог": "🫀", "хірург": "🦴",
        "невролог": "🧠", "стоматолог": "🦷",
        "лор": "🫁", "отоларинголог": "🫁",
    }

    services_frame = tk.LabelFrame(steps_frame, text="💊 Оберіть послуги (необов'язково)",
                                    bg=c["panel"], fg=c["text"], font=("Segoe UI", 9, "bold"),
                                    padx=8, pady=4)
    services_frame.pack(fill="x", padx=15, pady=(8, 2))

    selected_services = []
    total_lbl = tk.Label(steps_frame, text="", font=("Segoe UI", 10, "bold"),
                          bg=c["panel"], fg="#28a745")
    total_lbl.pack()

    def refresh_total():
        total = sum(cost for _, cost in selected_services)
        total_lbl.config(text=f"Сума: {total} грн" if total > 0 else "")

    def open_service_picker():
        picker = tk.Toplevel(_real_win)
        picker.title("Вибір послуг")
        picker.geometry("600x650")
        picker.minsize(520, 500)
        picker.configure(bg=c["panel"])
        picker.grab_set()
        tk.Label(picker, text="Оберіть послуги:", font=("Segoe UI", 12, "bold"),
                 bg=c["panel"], fg=c["text"]).pack(pady=(10, 4))
        canvas_p = tk.Canvas(picker, bg=c["panel"], highlightthickness=0)
        sb_p = ttk.Scrollbar(picker, orient="vertical", command=canvas_p.yview)
        sf_p = tk.Frame(canvas_p, bg=c["panel"])
        sf_p.bind("<Configure>", lambda e: canvas_p.configure(scrollregion=canvas_p.bbox("all")))
        canvas_p.create_window((0, 0), window=sf_p, anchor="nw")
        canvas_p.configure(yscrollcommand=sb_p.set)
        canvas_p.pack(side="left", fill="both", expand=True, padx=6, pady=4)
        sb_p.pack(side="right", fill="y")
        picker.bind("<MouseWheel>", lambda e: canvas_p.yview_scroll(-1*(e.delta//120), "units"))

        live_total_lbl = tk.Label(picker, text="", font=("Segoe UI", 11, "bold"),
                                  bg=c["panel"], fg="#28a745")
        live_total_lbl.pack(pady=(4, 0))

        check_vars = []
        _doc_lbl = doctor_var.get()
        _doc_uname = doctor_map.get(_doc_lbl) if _doc_lbl else None
        _doc_spec = ""
        if _doc_uname:
            _sr = cur.execute("SELECT specialization FROM Users WHERE username=?",
                               (_doc_uname,)).fetchone()
            _doc_spec = (_sr[0] or "").lower() if _sr else ""

        _show_emoji = None
        for spec_key, emoji in SPEC_CAT_MAP.items():
            if spec_key in _doc_spec:
                _show_emoji = emoji
                break

        ALWAYS_CATS = {"🧪 аналізи та діагностика", "💉 процедури",
                       "🩺 консультації (загальні)", "🩺 консультації"}

        def update_live_total(*args):
            total = sum(cost for nm, cost, v in check_vars if v.get())
            live_total_lbl.config(text=f"Обрано: {total} грн" if total > 0 else "")

        for cat, items in SERVICES:
            cat_lower = cat.lower()
            is_general = any(ac in cat_lower for ac in ALWAYS_CATS)
            is_spec_cat = _show_emoji and cat.startswith(_show_emoji)
            if not is_general and not is_spec_cat and _show_emoji:
                continue
            tk.Label(sf_p, text=cat, font=("Segoe UI", 10, "bold"),
                     bg=c["panel"], fg="#007BFF").pack(anchor="w", padx=8, pady=(6, 2))
            for name, price_str in items:
                digits = "".join(ch for ch in price_str if ch.isdigit())
                cost = int(digits) if digits else 0
                var = tk.BooleanVar(value=any(n == name for n, _ in selected_services))
                var.trace_add("write", update_live_total)
                row_f = tk.Frame(sf_p, bg=c["panel"], cursor="hand2")
                row_f.pack(fill="x", padx=10, pady=2)
                chk = tk.Checkbutton(row_f, variable=var, bg=c["panel"], fg=c["text"],
                                     activebackground=c["panel"], selectcolor=c["bg"],
                                     font=("Segoe UI", 11))
                chk.pack(side="left")
                name_lbl = tk.Label(row_f, text=name, font=("Segoe UI", 10),
                                    bg=c["panel"], fg=c["text"], anchor="w", cursor="hand2")
                name_lbl.pack(side="left", fill="x", expand=True)
                price_color = "#6c757d" if cost == 0 else "#28a745"
                tk.Label(row_f, text=price_str, font=("Segoe UI", 10, "bold"),
                         bg=c["panel"], fg=price_color).pack(side="right", padx=8)
                def _toggle(v=var): v.set(not v.get())
                row_f.bind("<Button-1>", lambda e, v=var: _toggle(v))
                name_lbl.bind("<Button-1>", lambda e, v=var: _toggle(v))
                check_vars.append((name, cost, var))

        update_live_total()

        def confirm_services():
            selected_services.clear()
            for name, cost, var in check_vars:
                if var.get():
                    selected_services.append((name, cost))
            refresh_total()
            if selected_services:
                names = ", ".join(n for n, _ in selected_services[:2])
                if len(selected_services) > 2:
                    names += f" +{len(selected_services)-2}"
                services_btn.config(text=f"✏️ Послуги: {names}")
            else:
                services_btn.config(text="➕ Обрати послуги")
            picker.destroy()

        tk.Button(picker, text="✅ Підтвердити вибір", font=("Segoe UI", 11, "bold"),
                  bg="#28a745", fg="white", relief="flat", command=confirm_services).pack(pady=10)

    services_btn = tk.Button(services_frame, text="➕ Обрати послуги",
                              font=("Segoe UI", 10), bg="#007BFF", fg="white",
                              relief="flat", cursor="hand2", command=open_service_picker)
    services_btn.pack(pady=4)

    # ── Причина ──
    tk.Label(steps_frame, text="Причина звернення:", bg=c["panel"], fg=c["text"],
             font=("Segoe UI", 10)).pack(pady=(6, 0))
    _bk_bg2 = c["panel"] if THEME_MODE == "dark" else "#FFFFFF"
    ent_reason = tk.Text(steps_frame, font=("Segoe UI", 10), width=38, height=3,
                          relief="solid", bd=1, bg=_bk_bg2, fg=c["text"],
                          insertbackground=c["text"])
    ent_reason.pack(pady=4)

    # ── Показуємо кроки 2+ після вибору лікаря ──
    def _on_doctor_selected(*_):
        if doctor_var.get():
            steps_frame.pack(fill="x")
            _rebuild_calendar()
            update_time_slots()
        else:
            steps_frame.pack_forget()

    doctor_var.trace_add("write", _on_doctor_selected)

    # ── Кнопка Submit — прилипає знизу реального вікна ──
    def submit_booking():
        doc_label = doctor_var.get()
        date_str = ent_date_var.get().strip()
        time_str = time_var.get()
        reason = ent_reason.get("1.0", tk.END).strip()

        if not doc_label:
            messagebox.showerror("Помилка", "Оберіть лікаря!", parent=_real_win)
            return
        if not date_str or len(date_str) < 8:
            messagebox.showerror("Помилка", "Оберіть дату на календарі!", parent=_real_win)
            return
        if not time_str:
            messagebox.showerror("Помилка", "Оберіть час прийому!", parent=_real_win)
            return
        try:
            parts = date_str.replace("/", ".").replace("-", ".").split(".")
            day, month, year = int(parts[0]), int(parts[1]), int(parts[2])
            appt_date = f"{year:04d}-{month:02d}-{day:02d}"
        except Exception:
            messagebox.showerror("Помилка", "Неправильний формат дати!", parent=_real_win)
            return

        doc_username = doctor_map[doc_label]
        cur.execute("SELECT appt_id FROM Appointments WHERE doctor_username=? AND appt_date=? AND appt_time=? AND status!='cancelled'",
                    (doc_username, appt_date, time_str))
        if cur.fetchone():
            messagebox.showerror("Зайнято", f"На {date_str} о {time_str} цей лікар вже зайнятий!\nОберіть інший час.",
                                 parent=_real_win)
            return
        cur.execute("SELECT appt_id FROM Appointments WHERE patient_username=? AND appt_date=? AND appt_time=? AND status!='cancelled'",
                    (curr_user, appt_date, time_str))
        if cur.fetchone():
            messagebox.showerror("Конфлікт", f"Ви вже маєте запис на {date_str} о {time_str}!\nОберіть інший час.",
                                 parent=_real_win)
            return

        total_cost = sum(cost for _, cost in selected_services)
        services_note = "; ".join(f"{n} ({c2} грн)" for n, c2 in selected_services)
        full_reason = reason
        if services_note:
            suffix = f"\n[Послуги: {services_note}]\n[Сума: {total_cost} грн]" if total_cost > 0 else f"\n[Послуги: {services_note}]"
            full_reason = (reason + suffix).strip()

        if total_cost > 0:
            pay_win = tk.Toplevel(_real_win)
            pay_win.title("Оплата")
            pay_win.configure(bg=c["panel"])
            pay_win.grab_set()
            pay_win.resizable(False, True)
            pay_win.minsize(380, 300)
            tk.Label(pay_win, text="💳 Оплата послуг", font=("Segoe UI", 13, "bold"),
                     bg=c["panel"], fg=c["text"]).pack(pady=(14, 4))
            tk.Label(pay_win, text="Обрані послуги:", font=("Segoe UI", 10),
                     bg=c["panel"], fg=c["text"]).pack()
            list_outer = tk.Frame(pay_win, bg=c["panel"])
            list_outer.pack(fill="both", expand=True, padx=20)
            svc_canvas = tk.Canvas(list_outer, bg=c["panel"], highlightthickness=0)
            svc_sb = ttk.Scrollbar(list_outer, orient="vertical", command=svc_canvas.yview)
            svc_inner = tk.Frame(svc_canvas, bg=c["panel"])
            svc_inner.bind("<Configure>", lambda e: svc_canvas.configure(scrollregion=svc_canvas.bbox("all")))
            svc_canvas.create_window((0, 0), window=svc_inner, anchor="nw")
            svc_canvas.configure(yscrollcommand=svc_sb.set)
            for sname, scost in selected_services:
                price_txt = f"{scost} грн" if scost > 0 else "Безкоштовно"
                row_f = tk.Frame(svc_inner, bg=c["panel"])
                row_f.pack(fill="x", pady=1)
                tk.Label(row_f, text=f"  • {sname}", font=("Segoe UI", 9),
                         bg=c["panel"], fg=c["text"], anchor="w", wraplength=260,
                         justify="left").pack(side="left", fill="x", expand=True)
                tk.Label(row_f, text=f"— {price_txt}", font=("Segoe UI", 9, "bold"),
                         bg=c["panel"], fg="#28a745" if scost > 0 else "#6c757d",
                         anchor="e").pack(side="right")
            MAX_VISIBLE = 8
            canvas_h = min(len(selected_services), MAX_VISIBLE) * 26 + 4
            svc_canvas.configure(width=330, height=canvas_h)
            svc_canvas.pack(side="left", fill="both", expand=True)
            if len(selected_services) > MAX_VISIBLE:
                svc_sb.pack(side="right", fill="y")
            bottom_frame = tk.Frame(pay_win, bg=c["panel"])
            bottom_frame.pack(fill="x", padx=20, pady=(6, 14))
            tk.Label(bottom_frame, text=f"Всього: {total_cost} грн",
                     font=("Segoe UI", 12, "bold"), bg=c["panel"], fg="#28a745").pack(pady=(4, 2))
            tk.Label(bottom_frame, text="Спосіб оплати: готівка при прийомі",
                     font=("Segoe UI", 9), bg=c["panel"], fg="#6c757d").pack(pady=(0, 8))

            def do_pay_and_book():
                cur.execute("""INSERT INTO Appointments (patient_username, doctor_username, appt_date, appt_time, reason, status)
                               VALUES (?, ?, ?, ?, ?, 'pending')""",
                            (curr_user, doc_username, appt_date, time_str, full_reason))
                conn.commit()
                update_time_slots()
                pay_win.destroy()
                messagebox.showinfo("Успіх",
                    f"✅ Запис до {doc_label}\n📅 {date_str} о {time_str}\n"
                    f"💰 Сума до сплати: {total_cost} грн (готівка при прийомі)\n\nЧекайте підтвердження лікаря.")
                _real_win.destroy()

            btn_pay = tk.Button(bottom_frame, text="💵 Оплатити готівкою та записатись",
                      font=("Segoe UI", 11, "bold"), bg="#28a745", fg="white",
                      relief="flat", cursor="hand2", command=do_pay_and_book)
            btn_pay.pack(fill="x", pady=(0, 6))
            btn_pay.bind("<Enter>", lambda e: btn_pay.configure(bg="#1e7e34"))
            btn_pay.bind("<Leave>", lambda e: btn_pay.configure(bg="#28a745"))
            btn_cancel_pay = tk.Button(bottom_frame, text="❌ Скасувати",
                      bg="#dc3545", fg="white", relief="flat", cursor="hand2",
                      command=pay_win.destroy)
            btn_cancel_pay.pack(fill="x")
            btn_cancel_pay.bind("<Enter>", lambda e: btn_cancel_pay.configure(bg="#a71d2a"))
            btn_cancel_pay.bind("<Leave>", lambda e: btn_cancel_pay.configure(bg="#dc3545"))
            pay_win.update_idletasks()
            pay_win.geometry("")
            pay_win.update_idletasks()
            pw = pay_win.winfo_reqwidth(); ph = pay_win.winfo_reqheight()
            sw = pay_win.winfo_screenwidth(); sh = pay_win.winfo_screenheight()
            pay_win.geometry(f"{pw}x{ph}+{(sw-pw)//2}+{(sh-ph)//2}")
        else:
            cur.execute("""INSERT INTO Appointments (patient_username, doctor_username, appt_date, appt_time, reason, status)
                           VALUES (?, ?, ?, ?, ?, 'pending')""",
                        (curr_user, doc_username, appt_date, time_str, full_reason))
            conn.commit()
            messagebox.showinfo("Успіх",
                f"✅ Запис до {doc_label}\n📅 {date_str} о {time_str}\n\nЧекайте підтвердження лікаря.")
            _real_win.destroy()

    # Кнопка прилипає знизу реального вікна
    _btn_footer = tk.Frame(_real_win, bg=c["panel"], pady=8)
    _btn_footer.pack(side="bottom", fill="x")
    tk.Button(_btn_footer, text="📅 Записатись", font=("Segoe UI", 12, "bold"),
              bg="#007BFF", fg="white", relief="flat", cursor="hand2",
              width=28, command=submit_booking).pack()

    # Якщо передали лікаря — одразу вибираємо і показуємо кроки
    if preselect_doctor:
        for label, uname in doctor_map.items():
            if uname == preselect_doctor:
                combo_doc.set(label)
                break
        _on_doctor_selected()

    return _real_win

def open_my_requests():
    """Мої запити (для пацієнта) — список своїх записів"""
    if not curr_user:
        messagebox.showwarning("Увага", "Треба увійти!")
        return
    open_single_window("my_requests", _build_my_requests_window)

def _build_my_requests_window():
    win = tk.Toplevel(root)
    win.title("Мої запити")
    win.geometry("850x500")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])

    tk.Label(win, text="📋 Мої записи до лікарів", font=("Segoe UI", 13, "bold"),
             bg=c["bg"], fg=c["text"]).pack(pady=10)

    STATUS_UA = {"pending": "⏳ Очікує", "confirmed": "✅ Підтверджено", "cancelled": "❌ Скасовано", "done": "✔️ Завершено"}

    cols = ("ID", "Лікар", "Спеціальність", "Дата", "Час", "Причина", "Статус")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
    tree.column("ID", width=40)
    tree.column("Лікар", width=150)
    tree.column("Спеціальність", width=120)
    tree.column("Дата", width=90)
    tree.column("Час", width=60)
    tree.column("Причина", width=200, stretch=True)
    tree.column("Статус", width=120)
    tree.pack(fill="both", expand=True, padx=10, pady=5)

    # Detail panel for full reason text
    req_detail_lbl = tk.Label(win, text="", font=("Segoe UI", 9), wraplength=820,
                              bg=c["bg"], fg=c["text"], anchor="w", justify="left", padx=10)
    req_detail_lbl.pack(fill="x", padx=10, pady=(0, 3))

    def on_req_select(event=None):
        sel = tree.selection()
        if sel:
            vals = tree.item(sel[0])["values"]
            reason = vals[5] if len(vals) > 5 else ""
            req_detail_lbl.config(text=f"Причина: {reason}" if reason and reason != "—" else "")

    tree.bind("<<TreeviewSelect>>", on_req_select)

    def refresh():
        for i in tree.get_children(): tree.delete(i)
        cur.execute("""
            SELECT a.appt_id, u.full_name, u.specialization, a.appt_date, a.appt_time, a.reason, a.status
            FROM Appointments a
            JOIN Users u ON u.username = a.doctor_username
            WHERE a.patient_username = ?
            ORDER BY a.appt_date DESC, a.appt_time DESC
        """, (curr_user,))
        for row in cur.fetchall():
            status_ua = STATUS_UA.get(row[6], row[6])
            tree.insert("", "end", values=(row[0], row[1], row[2] or "—",
                                            row[3], row[4], row[5] or "—", status_ua))

    refresh()

    btn_frame = tk.Frame(win, bg=c["bg"])
    btn_frame.pack(pady=8)

    def cancel_appt():
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("Увага", "Оберіть запис!")
            return
        appt_id = tree.item(sel[0])['values'][0]
        status = tree.item(sel[0])['values'][6]
        if "Скасовано" in str(status) or "Завершено" in str(status):
            messagebox.showwarning("Увага", "Цей запис не можна скасувати.")
            return
        if messagebox.askyesno("Скасування", "Скасувати цей запис?"):
            cur.execute("UPDATE Appointments SET status='cancelled' WHERE appt_id=?", (appt_id,))
            conn.commit()
            refresh()

    tk.Button(btn_frame, text="📅 Новий запис", bg="#007BFF", fg="white",
              relief="flat", command=lambda: (win.destroy(), open_booking())).pack(side="left", padx=8)
    tk.Button(btn_frame, text="❌ Скасувати запис", bg="#dc3545", fg="white",
              relief="flat", command=cancel_appt).pack(side="left", padx=8)
    tk.Button(btn_frame, text="🔄 Оновити", bg="gray", fg="white",
              relief="flat", command=refresh).pack(side="left", padx=8)
    return win

def open_doctor_appointments():
    """Записи до лікаря (для ролі doctor) — лікар бачить своїх пацієнтів"""
    if not curr_user:
        messagebox.showwarning("Увага", "Треба увійти!")
        return
    open_single_window("doctor_appts", _build_doctor_appointments_window)

def _build_doctor_appointments_window():
    win = tk.Toplevel(root)
    win.title("Мої записи пацієнтів")
    win.geometry("900x530")
    c = COLORS[THEME_MODE]
    win.configure(bg=c["bg"])

    tk.Label(win, text="📅 Записи пацієнтів до мене", font=("Segoe UI", 13, "bold"),
             bg=c["bg"], fg=c["text"]).pack(pady=10)

    STATUS_UA = {"pending": "⏳ Очікує", "confirmed": "✅ Підтверджено", "cancelled": "❌ Скасовано", "done": "✔️ Завершено"}

    # Фільтр по статусу
    filter_frame = tk.Frame(win, bg=c["bg"])
    filter_frame.pack()
    tk.Label(filter_frame, text="Фільтр:", bg=c["bg"], fg=c["text"]).pack(side="left")
    status_filter = tk.StringVar(value="Всі")
    combo_status = ttk.Combobox(filter_frame, textvariable=status_filter,
                                 values=["Всі", "⏳ Очікує", "✅ Підтверджено", "❌ Скасовано", "✔️ Завершено"],
                                 state="readonly", width=18)
    combo_status.pack(side="left", padx=8)

    cols = ("ID", "Пацієнт", "ПІБ пацієнта", "Дата", "Час", "Причина", "Статус")
    tree = ttk.Treeview(win, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=col)
    tree.column("ID", width=40)
    tree.column("Пацієнт", width=100)
    tree.column("ПІБ пацієнта", width=170)
    tree.column("Дата", width=90)
    tree.column("Час", width=60)
    tree.column("Причина", width=240, stretch=True)
    tree.column("Статус", width=130)
    tree.pack(fill="both", expand=True, padx=10, pady=(8, 2))

    # Detail panel — shows full reason text on row select
    detail_lbl = tk.Label(win, text="", font=("Segoe UI", 9), wraplength=860,
                          bg=c["bg"], fg=c["text"], anchor="w", justify="left",
                          relief="flat", padx=10)
    detail_lbl.pack(fill="x", padx=10, pady=(0, 4))

    def on_tree_select(event=None):
        sel = tree.selection()
        if sel:
            vals = tree.item(sel[0])["values"]
            reason = vals[5] if len(vals) > 5 else ""
            detail_lbl.config(text=f"Причина: {reason}" if reason and reason != "—" else "")

    tree.bind("<<TreeviewSelect>>", on_tree_select)

    STATUS_EN = {"Всі": None, "⏳ Очікує": "pending", "✅ Підтверджено": "confirmed",
                 "❌ Скасовано": "cancelled", "✔️ Завершено": "done"}

    def refresh(*args):
        for i in tree.get_children(): tree.delete(i)
        sf = STATUS_EN.get(status_filter.get())
        if sf:
            cur.execute("""
                SELECT a.appt_id, a.patient_username, u.full_name,
                       a.appt_date, a.appt_time, a.reason, a.status
                FROM Appointments a
                LEFT JOIN Users u ON u.username = a.patient_username
                WHERE a.doctor_username = ? AND a.status = ?
                ORDER BY a.appt_date, a.appt_time
            """, (curr_user, sf))
        else:
            cur.execute("""
                SELECT a.appt_id, a.patient_username, u.full_name,
                       a.appt_date, a.appt_time, a.reason, a.status
                FROM Appointments a
                LEFT JOIN Users u ON u.username = a.patient_username
                WHERE a.doctor_username = ?
                ORDER BY a.appt_date, a.appt_time
            """, (curr_user,))
        for row in cur.fetchall():
            status_ua = STATUS_UA.get(row[6], row[6])
            tree.insert("", "end", values=(row[0], row[1], row[2] or "—",
                                            row[3], row[4], row[5] or "—", status_ua))

    status_filter.trace_add("write", refresh)
    refresh()

    btn_frame = tk.Frame(win, bg=c["bg"])
    btn_frame.pack(pady=8)

    # Дозволені переходи статусів для лікаря
    _ALLOWED_TRANSITIONS = {
        "pending":   {"confirmed", "cancelled"},
        "confirmed": {"done", "cancelled"},
        "done":      set(),   # фінальний — нічого
        "cancelled": set(),   # фінальний — нічого
    }
    _STATUS_LABELS_UA = {
        "pending": "⏳ Очікує", "confirmed": "✅ Підтверджено",
        "done": "✔️ Завершено", "cancelled": "❌ Скасовано"
    }

    def set_status(new_status):
        sel = tree.selection()
        if not sel:
            messagebox.showwarning("Увага", "Оберіть запис!", parent=win)
            return
        appt_id = tree.item(sel[0])["values"][0]
        # Отримуємо поточний статус з БД (не з відображення)
        cur.execute("SELECT status FROM Appointments WHERE appt_id=?", (appt_id,))
        row_db = cur.fetchone()
        if not row_db:
            messagebox.showerror("Помилка", "Запис не знайдено!", parent=win)
            return
        current_status = row_db[0]
        allowed = _ALLOWED_TRANSITIONS.get(current_status, set())
        if new_status not in allowed:
            cur_label = _STATUS_LABELS_UA.get(current_status, current_status)
            new_label = _STATUS_LABELS_UA.get(new_status, new_status)
            if not allowed:
                messagebox.showwarning(
                    "Неможливо змінити",
                    f"Статус «{cur_label}» є фінальним і не може бути змінений.",
                    parent=win)
            else:
                allowed_labels = ", ".join(_STATUS_LABELS_UA.get(s, s) for s in allowed)
                messagebox.showwarning(
                    "Заборонений перехід",
                    f"Зі статусу «{cur_label}» не можна перейти до «{new_label}».\n"
                    f"Дозволені переходи: {allowed_labels}.",
                    parent=win)
            return
        cur.execute("UPDATE Appointments SET status=? WHERE appt_id=?", (new_status, appt_id))
        conn.commit()
        refresh()

    tk.Button(btn_frame, text="✅ Підтвердити", bg="#28a745", fg="white",
              relief="flat", command=lambda: set_status("confirmed")).pack(side="left", padx=6)
    tk.Button(btn_frame, text="✔️ Завершити", bg="#007BFF", fg="white",
              relief="flat", command=lambda: set_status("done")).pack(side="left", padx=6)
    tk.Button(btn_frame, text="❌ Скасувати", bg="#dc3545", fg="white",
              relief="flat", command=lambda: set_status("cancelled")).pack(side="left", padx=6)
    tk.Button(btn_frame, text="🔄 Оновити", bg="gray", fg="white",
              relief="flat", command=refresh).pack(side="left", padx=6)
    return win


def update_navigation(role=None):
    # Чистимо кнопки
    for widget in cards_frame.winfo_children():
        widget.destroy()

    if not role:
        search_bar.pack_forget()
        label_title.config(text="Ласкаво просимо до GoodLife Clinic", fg="#007BFF")
        label_subtitle.config(text="Увійдіть або зареєструйтесь, щоб отримати доступ до послуг", fg="#6c757d")
        label_subtitle.pack()
        return

    # 3. Увійшли тоді показуємо меню залежно від ролі
    label_subtitle.pack_forget()

    if role in ("admin", "doctor"):
        # Адмін і лікар бачать фільтр Пацієнти і Лікарі
        combo_filter.pack(side="left", padx=(10, 0), before=ent_search)
        label_title.config(text="Пошук у базі клініки", fg="#212529")
    else:
        # Пацієнт бачить лише пошук лікарів немає фільтру
        combo_filter.pack_forget()
        filter_var.set("Лікарі")
        label_title.config(text="Знайдіть свого лікаря", fg="#212529")

    search_bar.pack(ipadx=10, ipady=5)

    # 4. Кнопки залежно від ролі
    if role == "admin":
        cur.execute("SELECT COUNT(*) FROM Users WHERE role = 'pending_doctor'")
        count = cur.fetchone()[0]
        doc_btn_text = f"👨‍⚕️ Лікарі ({count} ⚠️)" if count > 0 else "👨‍⚕️ Лікарі"
        btns = [
            ("👥 Пацієнти", open_patients_window),
            (doc_btn_text, open_doctors_window),
            ("💊 Послуги", open_services_window),
            ("📜 Аудит", open_audit_window)
        ]
    elif role == "doctor":
        btns = [
            ("👥 Пацієнти", open_patients_window),
            ("📅 Мої записи", open_doctor_appointments),
            ("💊 Послуги", open_services_window)
        ]
    else:  # Пацієнт
        btns = [
            ("📅 Записатись", open_booking),
            ("📋 Мої запити", open_my_requests),
            ("💊 Послуги", open_services_window)
        ]

    for txt, cmd in btns:
        nav_bg = "#007BFF" if THEME_MODE == "light" else "#3E3E3F"
        btn = tk.Button(cards_frame, text=txt, bg=nav_bg, fg="white",
                        font=("Segoe UI", 11, "bold"), width=18, height=3,
                        relief="flat", bd=0, cursor="hand2", command=cmd)
        btn.pack(side="left", padx=10)

        def _nav_enter(e, b=btn):
            # Read theme at hover time — always correct even after theme switch
            if THEME_MODE == "dark":
                b.configure(bg="#555555", fg="white")
            else:
                b.configure(bg="#0056b3", fg="white")

        def _nav_leave(e, b=btn):
            b.configure(bg="#007BFF" if THEME_MODE == "light" else "#3E3E3F", fg="white")

        btn.bind("<Enter>", _nav_enter)
        btn.bind("<Leave>", _nav_leave)
    _apply_ttk_style()
    c = COLORS[THEME_MODE]
    cards_frame.configure(bg=c["bg"])
    main_frame.configure(bg=c["bg"])
    label_title.configure(bg=c["bg"], fg="#007BFF")

update_navigation(None)

def _on_app_close():
    """Graceful shutdown — commit any pending DB changes and close connection."""
    try:
        conn.commit()
    except Exception:
        pass
    try:
        conn.close()
    except Exception:
        pass
    root.destroy()

root.protocol("WM_DELETE_WINDOW", _on_app_close)
root.mainloop()
