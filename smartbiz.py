import sqlite3
import hashlib
import re
from datetime import datetime, date, timedelta

import customtkinter as ctk
import tkinter as tk
from tkinter import messagebox

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

DB_NAME = "smartbiz.db"


# ----------------- Helpers -----------------
def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def rupiah(n: int) -> str:
    s = f"{int(n):,}".replace(",", ".")
    return f"Rp {s}"


def parse_rupiah(text: str) -> int:
    """
    Menerima input seperti:
    - 15000
    - 15.000
    - Rp 15.000
    - 15,000
    -> output int 15000
    """
    if text is None:
        return 0
    cleaned = re.sub(r"[^0-9]", "", str(text))
    return int(cleaned) if cleaned else 0


def hash_password(store_name: str, owner_name: str, password: str) -> str:
    salt = (store_name.strip().lower() + "|" + owner_name.strip().lower()).encode("utf-8")
    return hashlib.sha256(salt + b"|" + password.encode("utf-8")).hexdigest()


def maximize_window(win):
    """
    Maximize window (Windows) tapi tetap bisa restore/kecilkan.
    """
    try:
        win.state("zoomed")
    except Exception:
        try:
            win.attributes("-zoomed", True)
        except Exception:
            pass


# ----------------- Database -----------------
class SmartBizDB:
    def __init__(self, db_name=DB_NAME):
        self.conn = sqlite3.connect(db_name)
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.init_schema()
        self.migrate_if_needed()

    def init_schema(self):
        cur = self.conn.cursor()

        cur.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            price INTEGER NOT NULL CHECK(price >= 0),
            stock INTEGER NOT NULL CHECK(stock >= 0),
            created_at TEXT NOT NULL
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS transaction_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transaction_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            qty INTEGER NOT NULL CHECK(qty > 0),
            price_each INTEGER NOT NULL CHECK(price_each >= 0),
            FOREIGN KEY(transaction_id) REFERENCES transactions(id) ON DELETE CASCADE,
            FOREIGN KEY(product_id) REFERENCES products(id)
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS profile (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            store_name TEXT,
            owner_name TEXT,
            phone TEXT,
            email TEXT,
            address TEXT,
            low_stock_threshold INTEGER NOT NULL DEFAULT 5,
            password_hash TEXT,
            updated_at TEXT NOT NULL
        );
        """)

        cur.execute("SELECT COUNT(*) FROM profile WHERE id=1;")
        (cnt,) = cur.fetchone()
        if cnt == 0:
            cur.execute("""
                INSERT INTO profile(
                    id, store_name, owner_name, phone, email, address,
                    low_stock_threshold, password_hash, updated_at
                ) VALUES (1, 'SMARTBIZ', 'Owner', '', '', '', 5, NULL, ?)
            """, (now_iso(),))
        self.conn.commit()

    def migrate_if_needed(self):
        cur = self.conn.cursor()
        cur.execute("PRAGMA table_info(profile);")
        cols = [r[1] for r in cur.fetchall()]
        if "password_hash" not in cols:
            cur.execute("ALTER TABLE profile ADD COLUMN password_hash TEXT;")
            self.conn.commit()

    def seed_if_empty(self):
        pass

    # -------- profile/auth --------
    def get_profile(self):
        cur = self.conn.cursor()
        cur.execute("""
            SELECT store_name, owner_name, phone, email, address, low_stock_threshold, password_hash
            FROM profile WHERE id=1
        """)
        return cur.fetchone()

    def update_profile(self, store_name, owner_name, phone, email, address, low_stock_threshold: int):
        self.conn.execute("""
            UPDATE profile
            SET store_name=?, owner_name=?, phone=?, email=?, address=?, low_stock_threshold=?, updated_at=?
            WHERE id=1
        """, (store_name, owner_name, phone, email, address, low_stock_threshold, now_iso()))
        self.conn.commit()

    def set_password(self, store_name: str, owner_name: str, password: str):
        pwh = hash_password(store_name, owner_name, password)
        self.conn.execute("""
            UPDATE profile
            SET password_hash=?, updated_at=?
            WHERE id=1
        """, (pwh, now_iso()))
        self.conn.commit()

    def verify_login(self, store_name: str, owner_name: str, password: str) -> bool:
        p = self.get_profile()
        if not p:
            return False
        password_hash = p[-1]
        if not password_hash:
            return False
        return password_hash == hash_password(store_name, owner_name, password)

    def is_password_set(self) -> bool:
        p = self.get_profile()
        return bool(p and p[-1])

    # -------- products --------
    def add_product(self, name: str, price: int, stock: int):
        self.conn.execute(
            "INSERT INTO products(name, price, stock, created_at) VALUES (?,?,?,?)",
            (name, int(price), int(stock), now_iso()),
        )
        self.conn.commit()

    def delete_product(self, product_id: int):
        self.conn.execute("DELETE FROM products WHERE id=?", (int(product_id),))
        self.conn.commit()

    def list_products(self, keyword: str = ""):
        cur = self.conn.cursor()
        kw = f"%{keyword.strip()}%"
        cur.execute(
            "SELECT id, name, price, stock FROM products WHERE name LIKE ? ORDER BY name ASC",
            (kw,),
        )
        return cur.fetchall()

    def get_product(self, product_id: int):
        cur = self.conn.cursor()
        cur.execute("SELECT id, name, price, stock FROM products WHERE id=?", (int(product_id),))
        return cur.fetchone()

    # -------- transactions --------
    def create_transaction(self, items: list[tuple[int, int]]):
        if not items:
            raise ValueError("Tidak ada item yang dipilih.")

        cur = self.conn.cursor()

        # validate stock
        for pid, qty in items:
            row = self.get_product(pid)
            if not row:
                raise ValueError("Produk tidak ditemukan.")
            _, name, _price, stock = row
            if qty <= 0:
                raise ValueError("Qty harus > 0.")
            if stock < qty:
                raise ValueError(f"Stok tidak cukup untuk '{name}'. Sisa stok: {stock}")

        cur.execute("INSERT INTO transactions(created_at) VALUES (?)", (now_iso(),))
        tx_id = cur.lastrowid

        for pid, qty in items:
            _pid, _name, price, stock = self.get_product(pid)
            cur.execute("""
                INSERT INTO transaction_items(transaction_id, product_id, qty, price_each)
                VALUES (?,?,?,?)
            """, (tx_id, pid, qty, price))
            cur.execute("UPDATE products SET stock=? WHERE id=?", (stock - qty, pid))

        self.conn.commit()
        return int(tx_id)

    def stats_today(self, low_stock_threshold: int):
        cur = self.conn.cursor()
        today = date.today().isoformat()

        cur.execute("""
        SELECT COALESCE(SUM(ti.qty * ti.price_each), 0)
        FROM transactions t
        JOIN transaction_items ti ON ti.transaction_id = t.id
        WHERE DATE(t.created_at) = ?
        """, (today,))
        (total_sales,) = cur.fetchone()

        cur.execute("SELECT COUNT(*) FROM transactions WHERE DATE(created_at)=?", (today,))
        (tx_count,) = cur.fetchone()

        cur.execute("SELECT COUNT(*) FROM products WHERE stock <= ?", (int(low_stock_threshold),))
        (low_stock_count,) = cur.fetchone()

        return int(total_sales), int(tx_count), int(low_stock_count)

    def sales_by_product_today(self):
        cur = self.conn.cursor()
        today = date.today().isoformat()
        cur.execute("""
            SELECT p.name, SUM(ti.qty) as qty_total, SUM(ti.qty * ti.price_each) as total
            FROM transactions t
            JOIN transaction_items ti ON ti.transaction_id = t.id
            JOIN products p ON p.id = ti.product_id
            WHERE DATE(t.created_at) = ?
            GROUP BY p.id
            ORDER BY total DESC
        """, (today,))
        return [(name, int(qty or 0), int(total or 0)) for (name, qty, total) in cur.fetchall()]

    def transactions_today(self):
        cur = self.conn.cursor()
        today = date.today().isoformat()
        cur.execute("""
            SELECT t.id, t.created_at, COALESCE(SUM(ti.qty * ti.price_each), 0) as total
            FROM transactions t
            LEFT JOIN transaction_items ti ON ti.transaction_id = t.id
            WHERE DATE(t.created_at) = ?
            GROUP BY t.id
            ORDER BY t.id DESC
        """, (today,))
        return [(int(i), ca, int(total)) for (i, ca, total) in cur.fetchall()]

    def transaction_items(self, tx_id: int):
        cur = self.conn.cursor()
        cur.execute("""
            SELECT p.name, ti.qty, ti.price_each
            FROM transaction_items ti
            JOIN products p ON p.id = ti.product_id
            WHERE ti.transaction_id = ?
            ORDER BY ti.id ASC
        """, (int(tx_id),))
        return [(n, int(q), int(pe)) for (n, q, pe) in cur.fetchall()]

    def low_stock_products(self, threshold: int):
        cur = self.conn.cursor()
        cur.execute("""
            SELECT id, name, price, stock
            FROM products
            WHERE stock <= ?
            ORDER BY stock ASC, name ASC
        """, (int(threshold),))
        return [(int(i), n, int(p), int(s)) for (i, n, p, s) in cur.fetchall()]

    def sales_last_7_days(self):
        cur = self.conn.cursor()
        end = date.today()
        start = end - timedelta(days=6)

        cur.execute("""
        SELECT DATE(t.created_at) as d, COALESCE(SUM(ti.qty * ti.price_each), 0) as total
        FROM transactions t
        JOIN transaction_items ti ON ti.transaction_id = t.id
        WHERE DATE(t.created_at) BETWEEN ? AND ?
        GROUP BY DATE(t.created_at)
        ORDER BY DATE(t.created_at) ASC
        """, (start.isoformat(), end.isoformat()))
        rows = {d: int(total) for (d, total) in cur.fetchall()}

        result = []
        map_id = {"Mon": "Sen", "Tue": "Sel", "Wed": "Rab", "Thu": "Kam", "Fri": "Jum", "Sat": "Sab", "Sun": "Min"}
        for i in range(7):
            d = start + timedelta(days=i)
            label = map_id.get(d.strftime("%a"), d.strftime("%a"))
            result.append((label, rows.get(d.isoformat(), 0)))
        return result


# ----------------- UI Setup -----------------
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class Modal(ctk.CTkToplevel):
    def __init__(self, master, title="Detail"):
        super().__init__(master)
        self.title(title)
        maximize_window(self)
        self.grab_set()

        self.wrap = ctk.CTkFrame(self, corner_radius=18)
        self.wrap.pack(fill="both", expand=True, padx=14, pady=14)

        self.lbl = ctk.CTkLabel(self.wrap, text=title, font=ctk.CTkFont(size=16, weight="bold"))
        self.lbl.pack(anchor="w", padx=14, pady=(14, 10))

        self.body = ctk.CTkScrollableFrame(self.wrap, corner_radius=18)
        self.body.pack(fill="both", expand=True, padx=14, pady=(0, 14))


class AuthWindow(ctk.CTkToplevel):
    """
    Login/Register dulu. Kalau belum punya akun (password_hash kosong) -> otomatis register.
    """
    def __init__(self, master, db: SmartBizDB, on_authed):
        super().__init__(master)
        self.db = db
        self.on_authed = on_authed

        self.title("SmartBiz - Login")
        maximize_window(self)
        self.grab_set()

        wrap = ctk.CTkFrame(self, corner_radius=18)
        wrap.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(wrap, text="SMARTBIZ", font=ctk.CTkFont(size=22, weight="bold")).pack(pady=(18, 4))
        self.subtitle = ctk.CTkLabel(wrap, text="", font=ctk.CTkFont(size=13))
        self.subtitle.pack(pady=(0, 12))

        self.body = ctk.CTkFrame(wrap, corner_radius=18)
        self.body.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        if not self.db.is_password_set():
            self.show_register()
        else:
            self.show_login()

    def clear_body(self):
        for w in self.body.winfo_children():
            w.destroy()

    # ---------- LOGIN ----------
    def show_login(self):
        self.subtitle.configure(text="Login")
        self.clear_body()

        self.e_store = ctk.CTkEntry(self.body, placeholder_text="Nama Usaha")
        self.e_owner = ctk.CTkEntry(self.body, placeholder_text="Nama Owner")

        self.e_store.pack(fill="x", padx=14, pady=(16, 10))
        self.e_owner.pack(fill="x", padx=14, pady=10)

        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=10)

        self.e_pass = ctk.CTkEntry(row, placeholder_text="Password", show="*")
        self.e_pass.pack(side="left", fill="x", expand=True)

        self.show_var = tk.BooleanVar(value=False)

        def toggle():
            self.e_pass.configure(show="" if self.show_var.get() else "*")

        ctk.CTkCheckBox(row, text="Lihat", variable=self.show_var, command=toggle).pack(side="left", padx=(10, 0))

        # prefill
        store_name, owner_name, *_ = self.db.get_profile()
        if store_name:
            self.e_store.insert(0, store_name)
        if owner_name:
            self.e_owner.insert(0, owner_name)

        ctk.CTkButton(self.body, text="Login", height=46, corner_radius=16, command=self.do_login)\
            .pack(fill="x", padx=14, pady=(16, 10))

        ctk.CTkButton(self.body, text="Belum punya akun? Register", height=46, corner_radius=16,
                      fg_color="#444", command=self.show_register)\
            .pack(fill="x", padx=14, pady=(0, 16))

    def do_login(self):
        store = self.e_store.get().strip()
        owner = self.e_owner.get().strip()
        pw = self.e_pass.get().strip()

        if not store or not owner or not pw:
            messagebox.showerror("Error", "Nama usaha, nama owner, dan password wajib diisi.")
            return

        if self.db.verify_login(store, owner, pw):
            self.destroy()
            self.on_authed()
        else:
            messagebox.showerror("Gagal", "Login salah. Cek nama usaha / owner / password.")

    # ---------- REGISTER ----------
    def show_register(self):
        self.subtitle.configure(text="Register (Buat Akun)")
        self.clear_body()

        self.r_store = ctk.CTkEntry(self.body, placeholder_text="Nama Usaha")
        self.r_owner = ctk.CTkEntry(self.body, placeholder_text="Nama Owner")

        pass_row1 = ctk.CTkFrame(self.body, fg_color="transparent")
        pass_row2 = ctk.CTkFrame(self.body, fg_color="transparent")

        self.r_pass = ctk.CTkEntry(pass_row1, placeholder_text="Password", show="*")
        self.r_pass2 = ctk.CTkEntry(pass_row2, placeholder_text="Konfirmasi Password", show="*")

        self.r_phone = ctk.CTkEntry(self.body, placeholder_text="No HP")
        self.r_email = ctk.CTkEntry(self.body, placeholder_text="Email")
        self.r_addr = ctk.CTkEntry(self.body, placeholder_text="Alamat")
        self.r_low = ctk.CTkEntry(self.body, placeholder_text="Batas stok menipis (misal 5)")

        self.r_store.pack(fill="x", padx=14, pady=(16, 10))
        self.r_owner.pack(fill="x", padx=14, pady=10)

        pass_row1.pack(fill="x", padx=14, pady=10)
        pass_row2.pack(fill="x", padx=14, pady=10)

        self.r_pass.pack(side="left", fill="x", expand=True)

        self.r_show = tk.BooleanVar(value=False)

        def toggle2():
            show = "" if self.r_show.get() else "*"
            self.r_pass.configure(show=show)
            self.r_pass2.configure(show=show)

        ctk.CTkCheckBox(pass_row1, text="Lihat", variable=self.r_show, command=toggle2)\
            .pack(side="left", padx=(10, 0))

        self.r_pass2.pack(in_=pass_row2, side="left", fill="x", expand=True)

        self.r_phone.pack(fill="x", padx=14, pady=10)
        self.r_email.pack(fill="x", padx=14, pady=10)
        self.r_addr.pack(fill="x", padx=14, pady=10)
        self.r_low.pack(fill="x", padx=14, pady=10)

        # prefill profile
        store_name, owner_name, phone, email, address, low, _ = self.db.get_profile()
        if store_name:
            self.r_store.insert(0, store_name)
        if owner_name:
            self.r_owner.insert(0, owner_name)
        if phone:
            self.r_phone.insert(0, phone)
        if email:
            self.r_email.insert(0, email)
        if address:
            self.r_addr.insert(0, address)
        self.r_low.insert(0, str(low or 5))

        ctk.CTkButton(self.body, text="Daftar", height=46, corner_radius=16, command=self.do_register)\
            .pack(fill="x", padx=14, pady=(16, 10))

        ctk.CTkButton(self.body, text="Sudah punya akun? Login", height=46, corner_radius=16,
                      fg_color="#444", command=self.show_login)\
            .pack(fill="x", padx=14, pady=(0, 16))

    def do_register(self):
        store = self.r_store.get().strip()
        owner = self.r_owner.get().strip()
        pw = self.r_pass.get().strip()
        pw2 = self.r_pass2.get().strip()
        phone = self.r_phone.get().strip()
        email = self.r_email.get().strip()
        addr = self.r_addr.get().strip()
        low = self.r_low.get().strip()

        if not store or not owner or not pw or not pw2:
            messagebox.showerror("Error", "Nama usaha, nama owner, dan password wajib diisi.")
            return
        if pw != pw2:
            messagebox.showerror("Error", "Password dan konfirmasi password tidak sama.")
            return

        try:
            low_val = int(re.sub(r"[^0-9]", "", low) or "5")
            low_val = max(0, low_val)
        except ValueError:
            messagebox.showerror("Error", "Batas stok menipis harus angka.")
            return

        self.db.update_profile(store, owner, phone, email, addr, low_val)
        self.db.set_password(store, owner, pw)

        messagebox.showinfo("Berhasil", "Akun berhasil dibuat. Silakan login.")
        self.show_login()


# ----------------- Main App Widgets -----------------
class StatCard(ctk.CTkFrame):
    def __init__(self, master, title, value=""):
        super().__init__(master, corner_radius=18)
        self.title = ctk.CTkLabel(self, text=title, font=ctk.CTkFont(size=12))
        self.value = ctk.CTkLabel(self, text=value, font=ctk.CTkFont(size=18, weight="bold"))
        self.title.pack(anchor="w", padx=14, pady=(12, 2))
        self.value.pack(anchor="w", padx=14, pady=(0, 12))

    def set_value(self, value: str):
        self.value.configure(text=value)


# ----------------- Home -----------------
class HomeFrame(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, corner_radius=18)
        self.app = app

        ctk.CTkLabel(self, text="Dashboard", font=ctk.CTkFont(size=16, weight="bold"))\
            .pack(anchor="w", padx=16, pady=(16, 10))

        self.card_sales = StatCard(self, "Total Penjualan Hari Ini", rupiah(0))
        self.card_sales.pack(fill="x", padx=16, pady=6)
        self.card_sales.bind("<Button-1>", lambda e: self.open_sales_by_product())

        self.card_tx = StatCard(self, "Transaksi Hari Ini", "0 Transaksi")
        self.card_tx.pack(fill="x", padx=16, pady=6)
        self.card_tx.bind("<Button-1>", lambda e: self.open_transactions_today())

        self.card_low = StatCard(self, "Stok Menipis", "0 Produk")
        self.card_low.pack(fill="x", padx=16, pady=6)
        self.card_low.bind("<Button-1>", lambda e: self.open_low_stock())

        self.action = ctk.CTkFrame(self, corner_radius=18)
        self.action.pack(fill="x", padx=16, pady=(14, 16))

        ctk.CTkButton(self.action, text="+ Tambah Transaksi", height=44, corner_radius=14,
                      command=lambda: self.app.show("transaksi"))\
            .pack(fill="x", padx=14, pady=(14, 8))
        ctk.CTkButton(self.action, text="Kelola Produk", height=44, corner_radius=14,
                      command=lambda: self.app.show("produk"))\
            .pack(fill="x", padx=14, pady=8)
        ctk.CTkButton(self.action, text="Laporan Harian", height=44, corner_radius=14,
                      command=lambda: self.app.show("laporan"))\
            .pack(fill="x", padx=14, pady=(8, 14))

    def on_show(self):
        _store, _owner, _phone, _email, _address, low, _pwh = self.app.db.get_profile()
        total, tx_count, low_count = self.app.db.stats_today(low)
        self.card_sales.set_value(rupiah(total))
        self.card_tx.set_value(f"{tx_count} Transaksi")
        self.card_low.set_value(f"{low_count} Produk")

    def open_sales_by_product(self):
        modal = Modal(self, title="Penjualan Hari Ini (per Produk)")
        data = self.app.db.sales_by_product_today()
        if not data:
            ctk.CTkLabel(modal.body, text="Belum ada penjualan hari ini.").pack(padx=14, pady=14)
            return

        total_all = 0
        for name, qty, total in data:
            total_all += total
            row = ctk.CTkFrame(modal.body, corner_radius=16)
            row.pack(fill="x", padx=10, pady=8)
            ctk.CTkLabel(row, text=name, font=ctk.CTkFont(size=14, weight="bold"))\
                .pack(anchor="w", padx=12, pady=(10, 2))
            ctk.CTkLabel(row, text=f"Terjual: {qty} • Total: {rupiah(total)}")\
                .pack(anchor="w", padx=12, pady=(0, 10))

        foot = ctk.CTkFrame(modal.body, corner_radius=16)
        foot.pack(fill="x", padx=10, pady=(10, 8))
        ctk.CTkLabel(foot, text=f"TOTAL HARI INI: {rupiah(total_all)}",
                     font=ctk.CTkFont(size=14, weight="bold"))\
            .pack(padx=12, pady=12)

    def open_transactions_today(self):
        modal = Modal(self, title="Daftar Transaksi Hari Ini")
        txs = self.app.db.transactions_today()
        if not txs:
            ctk.CTkLabel(modal.body, text="Belum ada transaksi hari ini.").pack(padx=14, pady=14)
            return

        for tx_id, created_at, total in txs:
            box = ctk.CTkFrame(modal.body, corner_radius=16)
            box.pack(fill="x", padx=10, pady=8)

            header = ctk.CTkFrame(box, fg_color="transparent")
            header.pack(fill="x", padx=12, pady=(10, 6))
            ctk.CTkLabel(header, text=f"TX #{tx_id}", font=ctk.CTkFont(size=14, weight="bold")).pack(side="left")
            ctk.CTkLabel(header, text=rupiah(total), font=ctk.CTkFont(size=14, weight="bold")).pack(side="right")

            ctk.CTkLabel(box, text=f"Waktu: {created_at}").pack(anchor="w", padx=12)

            items = self.app.db.transaction_items(tx_id)
            for n, q, pe in items:
                ctk.CTkLabel(box, text=f"• {n} x{q} ({rupiah(pe)})").pack(anchor="w", padx=12)

            ctk.CTkLabel(box, text=" ").pack(pady=(0, 8))

    def open_low_stock(self):
        _store, _owner, _phone, _email, _address, low, _pwh = self.app.db.get_profile()
        modal = Modal(self, title="Produk Stok Menipis")
        items = self.app.db.low_stock_products(low)
        if not items:
            ctk.CTkLabel(modal.body, text=f"Tidak ada stok menipis (<= {low}).").pack(padx=14, pady=14)
            return

        for _pid, name, price, stock in items:
            row = ctk.CTkFrame(modal.body, corner_radius=16)
            row.pack(fill="x", padx=10, pady=8)
            ctk.CTkLabel(row, text=name, font=ctk.CTkFont(size=14, weight="bold"))\
                .pack(anchor="w", padx=12, pady=(10, 2))
            ctk.CTkLabel(row, text=f"{rupiah(price)} • stok tersisa: {stock}")\
                .pack(anchor="w", padx=12, pady=(0, 10))


# ----------------- Produk Page ------------------------------
class AddProductDialog(ctk.CTkToplevel):
    def __init__(self, master, app, on_saved=None):
        super().__init__(master)
        self.app = app
        self.on_saved = on_saved

        self.title("Tambah Produk")
        maximize_window(self)
        self.grab_set()

        wrap = ctk.CTkFrame(self, corner_radius=18)
        wrap.pack(fill="both", expand=True, padx=14, pady=14)

        ctk.CTkLabel(wrap, text="Tambah Produk", font=ctk.CTkFont(size=16, weight="bold"))\
            .pack(anchor="w", padx=14, pady=(14, 8))

        self.ent_name = ctk.CTkEntry(wrap, placeholder_text="Nama produk")
        self.ent_price = ctk.CTkEntry(wrap, placeholder_text="Harga (contoh: 15.000)")
        self.ent_stock = ctk.CTkEntry(wrap, placeholder_text="Stok (angka)")

        self.ent_name.pack(fill="x", padx=14, pady=8)
        self.ent_price.pack(fill="x", padx=14, pady=8)
        self.ent_stock.pack(fill="x", padx=14, pady=8)

        def format_price(_e=None):
            v = parse_rupiah(self.ent_price.get())
            self.ent_price.delete(0, tk.END)
            self.ent_price.insert(0, f"{v:,}".replace(",", "."))

        self.ent_price.bind("<FocusOut>", format_price)

        ctk.CTkButton(wrap, text="Simpan", height=44, corner_radius=14, command=self.save)\
            .pack(fill="x", padx=14, pady=(12, 14))

        self.ent_name.focus_set()

    def save(self):
        name = self.ent_name.get().strip()
        price = parse_rupiah(self.ent_price.get().strip())
        try:
            stock = int(re.sub(r"[^0-9]", "", self.ent_stock.get().strip()) or "0")
        except ValueError:
            messagebox.showerror("Error", "Stok harus angka.")
            return

        if not name:
            messagebox.showerror("Error", "Nama produk tidak boleh kosong.")
            return
        if price < 0 or stock < 0:
            messagebox.showerror("Error", "Harga/stok tidak boleh negatif.")
            return

        self.app.db.add_product(name, price, stock)
        messagebox.showinfo("Berhasil", "Produk berhasil ditambahkan.")
        if self.on_saved:
            self.on_saved()
        self.destroy()


class ProdukFrame(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, corner_radius=18)
        self.app = app
        self.selected_pid = None

        ctk.CTkLabel(self, text="Produk", font=ctk.CTkFont(size=16, weight="bold"))\
            .pack(anchor="w", padx=16, pady=(16, 10))

        top = ctk.CTkFrame(self, corner_radius=18)
        top.pack(fill="x", padx=16, pady=(0, 10))

        self.search = ctk.CTkEntry(top, placeholder_text="Cari produk...")
        self.search.pack(side="left", fill="x", expand=True, padx=12, pady=12)
        self.search.bind("<KeyRelease>", lambda e: self.refresh_list())

        ctk.CTkButton(top, text="+", width=46, height=38, corner_radius=12, command=self.open_add)\
            .pack(side="left", padx=(0, 12), pady=12)

        self.list_wrap = ctk.CTkScrollableFrame(self, corner_radius=18)
        self.list_wrap.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        bottom = ctk.CTkFrame(self, corner_radius=18)
        bottom.pack(fill="x", padx=16, pady=(0, 16))

        self.btn_delete = ctk.CTkButton(bottom, text="Hapus Produk Terpilih", height=44, corner_radius=14,
                                        command=self.delete_selected)
        self.btn_delete.pack(fill="x", padx=12, pady=12)

    def on_show(self):
        self.search.delete(0, tk.END)
        self.refresh_list()

    def open_add(self):
        AddProductDialog(self, self.app, on_saved=self.refresh_list)

    def refresh_list(self):
        for w in self.list_wrap.winfo_children():
            w.destroy()
        self.selected_pid = None

        rows = self.app.db.list_products(self.search.get().strip())
        if not rows:
            ctk.CTkLabel(self.list_wrap, text="Belum ada produk. Klik tombol + untuk menambah.")\
                .pack(padx=14, pady=14)
            return

        for pid, name, price, stock in rows:
            card = ctk.CTkFrame(self.list_wrap, corner_radius=18)
            card.pack(fill="x", padx=10, pady=8)

            left = ctk.CTkFrame(card, fg_color="transparent")
            left.pack(side="left", fill="both", expand=True, padx=12, pady=12)

            ctk.CTkLabel(left, text=name, font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w")
            ctk.CTkLabel(left, text=f"{rupiah(price)} • stok {stock}").pack(anchor="w", pady=(4, 0))

            def select_this(_e=None, pid_=pid, widget=card):
                self.selected_pid = pid_
                for child in self.list_wrap.winfo_children():
                    child.configure(border_width=0)
                widget.configure(border_width=2)

            card.bind("<Button-1>", select_this)
            for child in card.winfo_children():
                child.bind("<Button-1>", select_this)

    def delete_selected(self):
        if not self.selected_pid:
            messagebox.showwarning("Info", "Klik dulu produk yang mau dihapus.")
            return

        prod = self.app.db.get_product(self.selected_pid)
        if not prod:
            messagebox.showerror("Error", "Produk tidak ditemukan.")
            return

        _, name, _, _ = prod
        if messagebox.askyesno("Konfirmasi", f"Hapus produk '{name}'?"):
            self.app.db.delete_product(self.selected_pid)
            self.refresh_list()
            self.app.frames["home"].on_show()
            messagebox.showinfo("Berhasil", "Produk berhasil dihapus.")


# ----------------- Tambah Transaksi ------------------------------
class TambahTransaksiFrame(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, corner_radius=18)
        self.app = app
        self.qty: dict[int, tk.IntVar] = {}
        self.qty_labels = {}

        ctk.CTkLabel(self, text="Tambah Transaksi", font=ctk.CTkFont(size=16, weight="bold"))\
            .pack(anchor="w", padx=16, pady=(16, 10))

        self.search = ctk.CTkEntry(self, placeholder_text="Cari produk...")
        self.search.pack(fill="x", padx=16, pady=(0, 10))
        self.search.bind("<KeyRelease>", lambda e: self.refresh_list())

        # bottom bar (tombol simpan) -> selalu kelihatan
        self.bottom_bar = ctk.CTkFrame(self, corner_radius=18)
        self.bottom_bar.pack(fill="x", padx=16, pady=(0, 16), side="bottom")

        self.btn_save = ctk.CTkButton(
            self.bottom_bar,
            text="Simpan Transaksi",
            height=48,
            corner_radius=16,
            command=self.save_transaction
        )
        self.btn_save.pack(fill="x", padx=12, pady=12)

        # list -> ambil sisa ruang
        self.list_wrap = ctk.CTkScrollableFrame(self, corner_radius=18)
        self.list_wrap.pack(fill="both", expand=True, padx=16, pady=(0, 10))

    def on_show(self):
        self.search.delete(0, tk.END)
        self.refresh_list()

    def refresh_list(self):
        for w in self.list_wrap.winfo_children():
            w.destroy()
        self.qty.clear()
        self.qty_labels.clear()

        rows = self.app.db.list_products(self.search.get().strip())
        if not rows:
            ctk.CTkLabel(self.list_wrap, text="Produk tidak ditemukan. Tambahkan produk dulu ya.")\
                .pack(padx=14, pady=14)
            return

        for pid, name, price, stock in rows:
            row = ctk.CTkFrame(self.list_wrap, corner_radius=18)
            row.pack(fill="x", padx=10, pady=8)

            left = ctk.CTkFrame(row, fg_color="transparent")
            left.pack(side="left", fill="both", expand=True, padx=12, pady=12)

            ctk.CTkLabel(left, text=name, font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w")
            ctk.CTkLabel(left, text=f"{rupiah(price)} • stok {stock}", font=ctk.CTkFont(size=12))\
                .pack(anchor="w", pady=(4, 0))

            right = ctk.CTkFrame(row, fg_color="transparent")
            right.pack(side="right", padx=12, pady=12)

            var = tk.IntVar(value=0)
            self.qty[int(pid)] = var

            step = ctk.CTkFrame(right, corner_radius=14)
            step.pack()

            ctk.CTkButton(step, text="−", width=38, height=34, corner_radius=10,
                          command=lambda pid_=int(pid): self.change_qty(pid_, -1))\
                .pack(side="left", padx=(0, 6), pady=6)

            lbl = ctk.CTkLabel(step, text="0", width=50, font=ctk.CTkFont(size=14, weight="bold"))
            lbl.pack(side="left", padx=6)
            self.qty_labels[int(pid)] = lbl

            ctk.CTkButton(step, text="+", width=38, height=34, corner_radius=10,
                          command=lambda pid_=int(pid): self.change_qty(pid_, +1))\
                .pack(side="left", padx=(6, 0), pady=6)

            ctk.CTkLabel(right, text="Qty", font=ctk.CTkFont(size=11)).pack(pady=(4, 0))

    def change_qty(self, pid: int, delta: int):
        current = self.qty[pid].get()
        newv = max(0, current + delta)
        self.qty[pid].set(newv)
        self.qty_labels[pid].configure(text=str(newv))

    def save_transaction(self):
        items = [(pid, v.get()) for pid, v in self.qty.items() if v.get() > 0]
        if not items:
            messagebox.showwarning("Info", "Pilih minimal 1 produk dengan qty > 0.")
            return

        try:
            tx_id = self.app.db.create_transaction(items)
        except Exception as e:
            messagebox.showerror("Gagal", str(e))
            return

        # reset
        for pid in self.qty:
            self.qty[pid].set(0)
            if pid in self.qty_labels:
                self.qty_labels[pid].configure(text="0")

        self.app.frames["home"].on_show()
        messagebox.showinfo("Berhasil", f"Transaksi tersimpan (ID: {tx_id}).")


# ----------------- Laporan -----------------
class LaporanFrame(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, corner_radius=18)
        self.app = app

        ctk.CTkLabel(self, text="Laporan Harian", font=ctk.CTkFont(size=16, weight="bold"))\
            .pack(anchor="w", padx=16, pady=(16, 10))

        self.card_today = StatCard(self, "Total Hari Ini", rupiah(0))
        self.card_today.pack(fill="x", padx=16, pady=(0, 10))

        self.chart_box = ctk.CTkFrame(self, corner_radius=18)
        self.chart_box.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def on_show(self):
        _store, _owner, _phone, _email, _addr, low, _pwh = self.app.db.get_profile()
        total, _, _ = self.app.db.stats_today(low)
        self.card_today.set_value(rupiah(total))
        self.render_chart()

    def render_chart(self):
        for w in self.chart_box.winfo_children():
            w.destroy()

        data = self.app.db.sales_last_7_days()
        labels = [x[0] for x in data]
        values = [x[1] for x in data]

        fig = Figure(figsize=(6.5, 3.5), dpi=110)
        ax = fig.add_subplot(111)
        ax.bar(labels, values)
        ax.set_title("7 Hari Terakhir")
        ax.set_ylabel("Rp")
        ax.ticklabel_format(style="plain", axis="y")

        canvas = FigureCanvasTkAgg(fig, master=self.chart_box)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True, padx=12, pady=12)


# ----------------- Profil -----------------------
class ProfilFrame(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, corner_radius=18)
        self.app = app
        self.mode = "view"

        ctk.CTkLabel(self, text="Profil", font=ctk.CTkFont(size=16, weight="bold"))\
            .pack(anchor="w", padx=16, pady=(16, 10))

        self.container = ctk.CTkFrame(self, corner_radius=18)
        self.container.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        self.view_frame = ctk.CTkFrame(self.container, corner_radius=18)
        self.edit_frame = ctk.CTkFrame(self.container, corner_radius=18)

        self.view_frame.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.edit_frame.place(relx=0, rely=0, relwidth=1, relheight=1)

        self._build_view()
        self._build_edit()

    def _build_view(self):
        ctk.CTkLabel(self.view_frame, text="Identitas Usaha", font=ctk.CTkFont(size=15, weight="bold"))\
            .pack(anchor="w", padx=14, pady=(14, 10))

        self.card = ctk.CTkFrame(self.view_frame, corner_radius=18)
        self.card.pack(fill="x", padx=14, pady=(0, 12))

        self.lbl_store = ctk.CTkLabel(self.card, text="", font=ctk.CTkFont(size=16, weight="bold"))
        self.lbl_owner = ctk.CTkLabel(self.card, text="")
        self.lbl_phone = ctk.CTkLabel(self.card, text="")
        self.lbl_email = ctk.CTkLabel(self.card, text="")
        self.lbl_addr = ctk.CTkLabel(self.card, text="")
        self.lbl_low = ctk.CTkLabel(self.card, text="")

        self.lbl_store.pack(anchor="w", padx=12, pady=(12, 4))
        self.lbl_owner.pack(anchor="w", padx=12)
        self.lbl_phone.pack(anchor="w", padx=12)
        self.lbl_email.pack(anchor="w", padx=12)
        self.lbl_addr.pack(anchor="w", padx=12)
        self.lbl_low.pack(anchor="w", padx=12, pady=(0, 12))

        ctk.CTkButton(self.view_frame, text="Edit Profil", height=48, corner_radius=16, command=self.switch_to_edit)\
            .pack(fill="x", padx=14, pady=(0, 14))

    def _build_edit(self):
        ctk.CTkLabel(self.edit_frame, text="Edit Profil", font=ctk.CTkFont(size=15, weight="bold"))\
            .pack(anchor="w", padx=14, pady=(14, 10))

        self.e_store = ctk.CTkEntry(self.edit_frame, placeholder_text="Nama Toko")
        self.e_owner = ctk.CTkEntry(self.edit_frame, placeholder_text="Nama Owner")
        self.e_phone = ctk.CTkEntry(self.edit_frame, placeholder_text="No HP")
        self.e_email = ctk.CTkEntry(self.edit_frame, placeholder_text="Email")
        self.e_addr = ctk.CTkEntry(self.edit_frame, placeholder_text="Alamat")
        self.e_low = ctk.CTkEntry(self.edit_frame, placeholder_text="Batas stok menipis (misal 5)")

        for w in (self.e_store, self.e_owner, self.e_phone, self.e_email, self.e_addr, self.e_low):
            w.pack(fill="x", padx=14, pady=8)

        row = ctk.CTkFrame(self.edit_frame, fg_color="transparent")
        row.pack(fill="x", padx=14, pady=(10, 14))

        ctk.CTkButton(row, text="Simpan", height=48, corner_radius=16, command=self.save)\
            .pack(side="left", expand=True, fill="x", padx=(0, 8))
        ctk.CTkButton(row, text="Batal", height=48, corner_radius=16, fg_color="#444", command=self.switch_to_view)\
            .pack(side="left", expand=True, fill="x", padx=(8, 0))

    def on_show(self):
        self.load_profile()
        self.switch_to_view()

    def load_profile(self):
        store_name, owner, phone, email, address, low, _pwh = self.app.db.get_profile()

        self.lbl_store.configure(text=store_name or "SMARTBIZ")
        self.lbl_owner.configure(text=f"Owner: {owner or '-'}")
        self.lbl_phone.configure(text=f"No HP: {phone or '-'}")
        self.lbl_email.configure(text=f"Email: {email or '-'}")
        self.lbl_addr.configure(text=f"Alamat: {address or '-'}")
        self.lbl_low.configure(text=f"Batas stok menipis: {low}")

        self._set_entry(self.e_store, store_name or "")
        self._set_entry(self.e_owner, owner or "")
        self._set_entry(self.e_phone, phone or "")
        self._set_entry(self.e_email, email or "")
        self._set_entry(self.e_addr, address or "")
        self._set_entry(self.e_low, str(low))

    @staticmethod
    def _set_entry(entry, value: str):
        entry.delete(0, tk.END)
        entry.insert(0, value)

    def switch_to_view(self):
        self.mode = "view"
        self.view_frame.lift()

    def switch_to_edit(self):
        self.mode = "edit"
        self.edit_frame.lift()

    def save(self):
        store = self.e_store.get().strip() or "SMARTBIZ"
        owner = self.e_owner.get().strip()
        phone = self.e_phone.get().strip()
        email = self.e_email.get().strip()
        addr = self.e_addr.get().strip()

        try:
            low = int(re.sub(r"[^0-9]", "", self.e_low.get().strip()) or "5")
            low = max(0, low)
        except ValueError:
            messagebox.showerror("Error", "Batas stok menipis harus angka.")
            return

        self.app.db.update_profile(store, owner, phone, email, addr, low)
        self.app.refresh_header()
        self.app.frames["home"].on_show()
        self.load_profile()

        messagebox.showinfo("Berhasil", "Profil tersimpan.")
        self.switch_to_view()


# ----------------- Main App -----------------
class MobileApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.db = SmartBizDB()
        self.db.seed_if_empty()

        self.title("SmartBiz")
        maximize_window(self)

        # header
        self.header = ctk.CTkFrame(self, corner_radius=18)
        self.header.pack(fill="x", padx=14, pady=(14, 10))

        self.lbl_title = ctk.CTkLabel(self.header, text="SMARTBIZ", font=ctk.CTkFont(size=20, weight="bold"))
        self.lbl_title.pack(side="left", padx=16, pady=12)

        # content
        self.content = ctk.CTkFrame(self, corner_radius=18)
        self.content.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        # bottom nav
        self.nav = ctk.CTkFrame(self, corner_radius=18)
        self.nav.pack(fill="x", padx=14, pady=(0, 14))

        self.frames = {
            "home": HomeFrame(self.content, self),
            "produk": ProdukFrame(self.content, self),
            "transaksi": TambahTransaksiFrame(self.content, self),
            "laporan": LaporanFrame(self.content, self),
            "profil": ProfilFrame(self.content, self),
        }

        for fr in self.frames.values():
            fr.place(relx=0, rely=0, relwidth=1, relheight=1)

        self.btn_home = ctk.CTkButton(self.nav, text="Home", command=lambda: self.show("home"))
        self.btn_produk = ctk.CTkButton(self.nav, text="Produk", command=lambda: self.show("produk"))
        self.btn_tx = ctk.CTkButton(self.nav, text="Tambah Transaksi", command=lambda: self.show("transaksi"))
        self.btn_rep = ctk.CTkButton(self.nav, text="Laporan", command=lambda: self.show("laporan"))
        self.btn_prof = ctk.CTkButton(self.nav, text="Profil", command=lambda: self.show("profil"))

        for b in (self.btn_home, self.btn_produk, self.btn_tx, self.btn_rep, self.btn_prof):
            b.configure(height=44, corner_radius=14)

        self.btn_home.pack(side="left", expand=True, fill="x", padx=6, pady=10)
        self.btn_produk.pack(side="left", expand=True, fill="x", padx=6, pady=10)
        self.btn_tx.pack(side="left", expand=True, fill="x", padx=6, pady=10)
        self.btn_rep.pack(side="left", expand=True, fill="x", padx=6, pady=10)
        self.btn_prof.pack(side="left", expand=True, fill="x", padx=6, pady=10)

        # login/register 
        self.withdraw()
        self.after(50, self.open_auth)

    def open_auth(self):
        def on_authed():
            self.deiconify()
            self.after(50, lambda: maximize_window(self))  
            self.refresh_header()
            self.show("home")
        AuthWindow(self, self.db, on_authed)

    def refresh_header(self):
        store_name, *_ = self.db.get_profile()
        self.lbl_title.configure(text=store_name or "SMARTBIZ")

    def show(self, key: str):
        fr = self.frames[key]
        fr.lift()
        if hasattr(fr, "on_show"):
            fr.on_show()


if __name__ == "__main__":
    app = MobileApp()
    app.mainloop()