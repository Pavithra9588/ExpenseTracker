from flask import Flask, render_template, request, redirect, session, send_file, flash, url_for, jsonify
import mysql.connector
import sqlite3
import csv
import os
import uuid
import io
import re
from flask import make_response
from datetime import datetime
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = "secret123"

UPLOAD_FOLDER = 'static/uploads'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

# ==========================================
# SQLITE CONFIGURATION
# ==========================================

def is_strong_password(password):
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Za-z]", password):
        return False, "Password must contain at least one letter."
    if not re.search(r"\d", password):
        return False, "Password must contain at least one number."
    if not re.search(r"[^A-Za-z0-9]", password):
        return False, "Password must contain at least one special character."
    return True, ""

def is_valid_email(email):
    if not email or "@" not in email:
        return False
    email_lower = email.lower()
    allowed_domains = ('@gmail.com', '@yahoo.com', '@outlook.com', '@icloud.com', '@hotmail.com')
    allowed_suffixes = ('.ac.in', '.in', '.org')
    
    parts = email_lower.split('@')
    if len(parts) != 2:
        return False
    domain = parts[1]
    
    if ('@' + domain) in allowed_domains:
        return True
    
    for suffix in allowed_suffixes:
        if domain.endswith(suffix):
            return True
            
    return False

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

class SQLiteCursorWrapper:
    def __init__(self, cursor, dict_mode=False):
        self.cursor = cursor
        self.dict_mode = dict_mode

    def execute(self, query, params=None):
        query = query.replace('%s', '?')
        query = query.replace("DATE_FORMAT(date, '%%Y-%%m')", "strftime('%Y-%m', date)")
        if params:
            self.cursor.execute(query, params)
        else:
            self.cursor.execute(query)

    def fetchone(self):
        row = self.cursor.fetchone()
        if not row: return None
        return dict(row) if self.dict_mode else row

    def fetchall(self):
        rows = self.cursor.fetchall()
        if self.dict_mode:
            return [dict(row) for row in rows]
        return rows

    def close(self):
        self.cursor.close()

    @property
    def lastrowid(self):
        return self.cursor.lastrowid

class SQLiteConnWrapper:
    def __init__(self, conn):
        self.conn = conn

    def cursor(self, dictionary=False):
        self.conn.row_factory = sqlite3.Row if dictionary else None
        return SQLiteCursorWrapper(self.conn.cursor(), dictionary)

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()

def get_db():
    conn = sqlite3.connect('expense_tracker.db', check_same_thread=False)
    return SQLiteConnWrapper(conn)

def init_db():
    conn = sqlite3.connect('expense_tracker.db')
    conn.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            email TEXT UNIQUE,
            password TEXT NOT NULL,
            profile_pic TEXT DEFAULT 'default.png',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT NOT NULL,
            icon TEXT DEFAULT 'fas fa-tag',
            color TEXT DEFAULT '#000000',
            type TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            amount REAL NOT NULL,
            category_id INTEGER,
            date TEXT NOT NULL,
            payment_method TEXT DEFAULT 'Cash',
            notes TEXT,
            receipt_path TEXT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE SET NULL
        );
        CREATE TABLE IF NOT EXISTS income (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            amount REAL NOT NULL,
            category_id INTEGER,
            date TEXT NOT NULL,
            notes TEXT,
            receipt_path TEXT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE SET NULL
        );
        CREATE TABLE IF NOT EXISTS keeper (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            type TEXT NOT NULL,
            date TEXT NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            is_read BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category_id INTEGER,
            amount REAL NOT NULL,
            month TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
        );
    ''')
    conn.commit()
    conn.close()

    # Safely alter database schema to support income receipt uploads on existing installations
    conn = sqlite3.connect('expense_tracker.db')
    try:
        conn.execute("ALTER TABLE income ADD COLUMN receipt_path TEXT DEFAULT NULL")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    finally:
        conn.close()

init_db()

def ensure_default_categories(cursor, user_id):
    # Insert default categories for new users if they don't have any
    cursor.execute("SELECT COUNT(*) FROM categories WHERE user_id=%s", (user_id,))
    if cursor.fetchone()[0] == 0:
        default_expenses = [('Food', 'fas fa-utensils', '#ff6b6b', 'expense'),
                            ('Travel', 'fas fa-plane', '#4ecdc4', 'expense'),
                            ('Shopping', 'fas fa-shopping-bag', '#45b7d1', 'expense'),
                            ('Bills', 'fas fa-file-invoice-dollar', '#f9ca24', 'expense'),
                            ('Health', 'fas fa-heartbeat', '#eb4d4b', 'expense'),
                            ('Entertainment', 'fas fa-film', '#686de0', 'expense'),
                            ('Education', 'fas fa-book', '#f0932b', 'expense'),
                            ('Others', 'fas fa-ellipsis-h', '#95afc0', 'expense')]
        
        default_incomes = [('Salary', 'fas fa-money-bill-wave', '#27ae60', 'income'),
                           ('Side Income', 'fas fa-briefcase', '#f39c12', 'income'),
                           ('Others', 'fas fa-ellipsis-h', '#95afc0', 'income')]
        
        sql = "INSERT INTO categories (user_id, name, icon, color, type) VALUES (%s, %s, %s, %s, %s)"
        for cat in default_expenses + default_incomes:
            cursor.execute(sql, (user_id, cat[0], cat[1], cat[2], cat[3]))

# ---------------- MIDDLEWARE ----------------
@app.context_processor
def inject_user():
    if "user_id" in session:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE id=%s", (session["user_id"],))
        user = cursor.fetchone()
        
        cursor.execute("SELECT COUNT(*) as count FROM notifications WHERE user_id=%s AND is_read=FALSE", (session["user_id"],))
        notifs = cursor.fetchone()
        unread_notifications = notifs['count'] if notifs else 0
        
        cursor.close()
        db.close()
        return dict(current_user=user, unread_notifications=unread_notifications)
    return dict(current_user=None, unread_notifications=0)

# ---------------- HOME / AUTH ----------------
@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route("/register", methods=["GET","POST"])
def register():
    if request.method == "POST":
        u = request.form["username"]
        e = request.form["email"]
        p = request.form["password"]

        if not is_valid_email(e):
            flash("Email is not valid.", "danger")
            return redirect(url_for('register'))

        is_strong, msg = is_strong_password(p)
        if not is_strong:
            flash(msg, "danger")
            return redirect(url_for('register'))

        db = get_db()
        cursor = db.cursor(dictionary=True)
        
        # Check if user already exists
        cursor.execute("SELECT * FROM users WHERE username=%s OR email=%s", (u, e))
        existing_user = cursor.fetchone()
        
        if existing_user:
            flash("User ID is already exists.", "danger")
            cursor.close()
            db.close()
            return redirect(url_for('register'))

        hashed_p = generate_password_hash(p)
        try:
            # Recreate non-dictionary cursor for backward compatibility of insertion logic
            cursor.close()
            cursor = db.cursor()
            cursor.execute("INSERT INTO users (username, email, password) VALUES (%s,%s,%s)", (u, e, hashed_p))
            db.commit()
            user_id = cursor.lastrowid
            ensure_default_categories(cursor, user_id)
            db.commit()
            flash("Registration successful. Please login.", "success")
            return redirect(url_for('login'))
        except sqlite3.Error as err:
            flash(f"Error: {err}", "danger")
        finally:
            cursor.close()
            db.close()
            
    return render_template("register.html")

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        u = request.form["username"]
        p = request.form["password"]

        if not is_valid_email(u):
            flash("Email is not valid.", "danger")
            return redirect(url_for('login'))

        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE username=%s OR email=%s", (u, u))
        user = cursor.fetchone()
        cursor.close()
        db.close()

        if user:
            if check_password_hash(user['password'], p) or user['password'] == p:
                session["user_id"] = user['id']
                session.permanent = True
                return redirect(url_for('dashboard'))
            else:
                flash("Incorrect password.", "danger")
        else:
            flash("User does not exist.", "danger")
            
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for('login'))

@app.route("/forgot_password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        u = request.form["username"]
        e = request.form["email"]
        new_p = request.form["new_password"]
        
        if not is_valid_email(e):
            flash("Email is not valid.", "danger")
            return redirect(url_for('forgot_password'))
        
        is_strong, msg = is_strong_password(new_p)
        if not is_strong:
            flash(msg, "danger")
            return redirect(url_for('forgot_password'))
        
        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute("SELECT * FROM users WHERE username=%s AND email=%s", (u, e))
        user = cursor.fetchone()
        
        if user:
            hashed_p = generate_password_hash(new_p)
            cursor.close()
            cursor = db.cursor()
            cursor.execute("UPDATE users SET password=%s WHERE id=%s", (hashed_p, user['id']))
            db.commit()
            flash("Password updated successfully. Please login.", "success")
            cursor.close()
            db.close()
            return redirect(url_for('login'))
        else:
            flash("User details do not match.", "danger")
            cursor.close()
            db.close()
            
    return render_template("forgot_password.html")

# ---------------- DASHBOARD ----------------
@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for('login'))

    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)

    # Get totals
    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total FROM expenses WHERE user_id=%s", (user_id,))
    total_expenses = float(cursor.fetchone()['total'])

    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total FROM income WHERE user_id=%s", (user_id,))
    total_income = float(cursor.fetchone()['total'])

    # Keeper Savings Balance
    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total_deposit FROM keeper WHERE user_id=%s AND type='deposit'", (user_id,))
    total_deposit = cursor.fetchone()['total_deposit']
    
    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total_withdraw FROM keeper WHERE user_id=%s AND type='withdraw'", (user_id,))
    total_withdraw = cursor.fetchone()['total_withdraw']
    
    keeper_balance = total_deposit - total_withdraw

    # Current Balance = Income - Expenses - Saved in Keeper
    balance = total_income - total_expenses - keeper_balance

    # Recent Transactions (Combined)
    cursor.execute("""
        SELECT 'expense' as type, e.id, e.title, e.amount, e.date, c.name as category, c.icon, c.color
        FROM expenses e LEFT JOIN categories c ON e.category_id = c.id
        WHERE e.user_id=%s
        UNION ALL
        SELECT 'income' as type, i.id, i.title, i.amount, i.date, c.name as category, c.icon, c.color
        FROM income i LEFT JOIN categories c ON i.category_id = c.id
        WHERE i.user_id=%s
        UNION ALL
        SELECT 'keeper_deposit' as type, k.id, CASE WHEN k.notes IS NOT NULL AND k.notes != '' THEN k.notes ELSE 'Keeper Deposit' END as title, k.amount, k.date, 'Vault' as category, 'fas fa-piggy-bank' as icon, '#fdcb6e' as color
        FROM keeper k WHERE k.user_id=%s AND k.type='deposit'
        UNION ALL
        SELECT 'keeper_withdraw' as type, k.id, CASE WHEN k.notes IS NOT NULL AND k.notes != '' THEN k.notes ELSE 'Keeper Withdraw' END as title, k.amount, k.date, 'Vault' as category, 'fas fa-piggy-bank' as icon, '#fdcb6e' as color
        FROM keeper k WHERE k.user_id=%s AND k.type='withdraw'
        ORDER BY date DESC LIMIT 6
    """, (user_id, user_id, user_id, user_id))
    recent_transactions = cursor.fetchall()

    # Chart Data (Expenses by Category)
    cursor.execute("""
        SELECT c.name, SUM(e.amount) as total, c.color
        FROM expenses e
        JOIN categories c ON e.category_id = c.id
        WHERE e.user_id=%s
        GROUP BY c.name, c.color
    """, (user_id,))
    chart_expenses = cursor.fetchall()

    # Monthly Summary (Last 6 Months)
    cursor.execute("""
        SELECT DATE_FORMAT(date, '%%Y-%%m') as month, 
               SUM(CASE WHEN type='expense' THEN amount ELSE 0 END) as expenses,
               SUM(CASE WHEN type='income' THEN amount ELSE 0 END) as income
        FROM (
            SELECT date, amount, 'expense' as type FROM expenses WHERE user_id=%s
            UNION ALL
            SELECT date, amount, 'income' as type FROM income WHERE user_id=%s
        ) as combined
        GROUP BY month
        ORDER BY month DESC LIMIT 6
    """, (user_id, user_id))
    monthly_summary = cursor.fetchall()
    monthly_summary.reverse() # Chronological

    warning = ""

    cursor.close()
    db.close()

    return render_template("dashboard.html",
                           total_income=total_income,
                           total_expenses=total_expenses,
                           balance=balance,
                           recent_transactions=recent_transactions,
                           chart_expenses=chart_expenses,
                           monthly_summary=monthly_summary,
                           keeper_balance=keeper_balance,
                           warning=warning)

# ---------------- EXPENSES ----------------
@app.route("/expenses")
def expenses():
    if "user_id" not in session: return redirect(url_for('login'))
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    # Filters
    cat_filter = request.args.get('category')
    from_date = request.args.get('from_date')
    to_date = request.args.get('to_date')
    
    query = """
        SELECT e.*, c.name as category_name, c.icon, c.color 
        FROM expenses e 
        LEFT JOIN categories c ON e.category_id = c.id 
        WHERE e.user_id = %s
    """
    params = [user_id]
    
    if cat_filter:
        query += " AND c.name = %s"
        params.append(cat_filter)
    if from_date:
        query += " AND e.date >= %s"
        params.append(from_date)
    if to_date:
        query += " AND e.date <= %s"
        params.append(to_date)
        
    query += " ORDER BY e.date DESC"
    
    cursor.execute(query, tuple(params))
    expenses_list = cursor.fetchall()
    
    cursor.execute("SELECT * FROM categories WHERE user_id=%s AND type='expense'", (user_id,))
    categories = cursor.fetchall()
    
    cursor.close()
    db.close()
    
    return render_template("expenses.html", expenses=expenses_list, categories=categories)

@app.route("/add_expense", methods=["POST"])
def add_expense():
    if "user_id" not in session: return redirect(url_for('login'))
    
    title = request.form.get("title")
    amount = float(request.form.get("amount"))
    category_id = request.form.get("category_id")
    date = request.form.get("date")
    payment_method = request.form.get("payment_method")
    notes = request.form.get("notes")
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor()
    
    # Calculate current balance before this expense
    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE user_id=%s", (user_id,))
    total_expenses = float(cursor.fetchone()[0] or 0)
    
    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM income WHERE user_id=%s", (user_id,))
    total_income = float(cursor.fetchone()[0] or 0)
    
    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM keeper WHERE user_id=%s AND type='deposit'", (user_id,))
    total_deposit = float(cursor.fetchone()[0] or 0)
    
    cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM keeper WHERE user_id=%s AND type='withdraw'", (user_id,))
    total_withdraw = float(cursor.fetchone()[0] or 0)
    
    keeper_balance = total_deposit - total_withdraw
    available_balance = total_income - total_expenses - keeper_balance
    
    if amount > available_balance:
        cursor.close()
        db.close()
        flash("Expense limit exceeded. Unable to add.", "danger")
        return redirect(url_for('expenses'))
        
    receipt_path = None
    if 'receipt' in request.files:
        file = request.files['receipt']
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            unique_filename = str(uuid.uuid4()) + "_" + filename
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], unique_filename)
            file.save(file_path)
            receipt_path = unique_filename
            
    cursor.execute("""
        INSERT INTO expenses (user_id, title, amount, category_id, date, payment_method, notes, receipt_path)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """, (user_id, title, amount, category_id, date, payment_method, notes, receipt_path))
    db.commit()
    cursor.close()
    db.close()
    flash("Expense added successfully", "success")
    return redirect(url_for('expenses'))

@app.route("/delete_expense/<int:id>", methods=["POST"])
def delete_expense(id):
    if "user_id" not in session: return redirect(url_for('login'))
    
    db = get_db()
    cursor = db.cursor(dictionary=True)
    cursor.execute("SELECT receipt_path FROM expenses WHERE id=%s AND user_id=%s", (id, session["user_id"]))
    row = cursor.fetchone()
    
    if row and row['receipt_path']:
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], row['receipt_path'])
        if os.path.exists(file_path):
            os.remove(file_path)
            
    cursor.execute("DELETE FROM expenses WHERE id=%s AND user_id=%s", (id, session["user_id"]))
    db.commit()
    cursor.close()
    db.close()
    flash("Expense deleted.", "info")
    return redirect(url_for('expenses'))

# ---------------- INCOMES ----------------
@app.route("/incomes")
def incomes():
    if "user_id" not in session: return redirect(url_for('login'))
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    cursor.execute("""
        SELECT i.*, c.name as category_name, c.icon, c.color 
        FROM income i 
        LEFT JOIN categories c ON i.category_id = c.id 
        WHERE i.user_id = %s ORDER BY i.date DESC
    """, (user_id,))
    incomes_list = cursor.fetchall()
    
    cursor.execute("SELECT * FROM categories WHERE user_id=%s AND type='income'", (user_id,))
    categories = cursor.fetchall()
    
    cursor.close()
    db.close()
    return render_template("incomes.html", incomes=incomes_list, categories=categories)

@app.route("/add_income", methods=["POST"])
def add_income():
    if "user_id" not in session: return redirect(url_for('login'))
    
    title = request.form.get("title")
    amount_str = request.form.get("amount")
    
    # Check if amount digits exceed 17
    if amount_str:
        digits_only = "".join(c for c in amount_str if c.isdigit())
        if len(digits_only) > 17:
            flash("amount is exceed", "danger")
            return redirect(url_for('incomes'))
            
    try:
        amount = float(amount_str)
    except (ValueError, TypeError):
        flash("Invalid amount format.", "danger")
        return redirect(url_for('incomes'))
        
    category_id = request.form.get("category_id")
    date = request.form.get("date")
    notes = request.form.get("notes")
    
    receipt_path = None
    if 'receipt' in request.files:
        file = request.files['receipt']
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            unique_filename = str(uuid.uuid4()) + "_" + filename
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], unique_filename)
            file.save(file_path)
            receipt_path = unique_filename
            
    db = get_db()
    cursor = db.cursor()
    cursor.execute("""
        INSERT INTO income (user_id, title, amount, category_id, date, notes, receipt_path)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """, (session["user_id"], title, amount, category_id, date, notes, receipt_path))
    db.commit()
    cursor.close()
    db.close()
    flash("Income added successfully", "success")
    return redirect(url_for('incomes'))

@app.route("/delete_income/<int:id>", methods=["POST"])
def delete_income(id):
    if "user_id" not in session: return redirect(url_for('login'))
    
    db = get_db()
    cursor = db.cursor(dictionary=True)
    cursor.execute("SELECT receipt_path FROM income WHERE id=%s AND user_id=%s", (id, session["user_id"]))
    row = cursor.fetchone()
    
    if row and row['receipt_path']:
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], row['receipt_path'])
        if os.path.exists(file_path):
            os.remove(file_path)
            
    cursor.execute("DELETE FROM income WHERE id=%s AND user_id=%s", (id, session["user_id"]))
    db.commit()
    cursor.close()
    db.close()
    flash("Income deleted.", "info")
    return redirect(url_for('incomes'))

# ---------------- KEEPER ----------------
@app.route("/keeper")
def keeper():
    if "user_id" not in session: return redirect(url_for('login'))
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    # Calculate balance
    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total_deposit FROM keeper WHERE user_id=%s AND type='deposit'", (user_id,))
    total_deposit = cursor.fetchone()['total_deposit']
    
    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total_withdraw FROM keeper WHERE user_id=%s AND type='withdraw'", (user_id,))
    total_withdraw = cursor.fetchone()['total_withdraw']
    
    keeper_balance = total_deposit - total_withdraw
    
    # Get transaction history
    cursor.execute("SELECT * FROM keeper WHERE user_id=%s ORDER BY date DESC, id DESC", (user_id,))
    transactions = cursor.fetchall()
    
    cursor.close()
    db.close()
    
    return render_template("keeper.html", balance=keeper_balance, transactions=transactions, current_date=datetime.now().strftime('%Y-%m-%d'))

@app.route("/add_keeper", methods=["POST"])
def add_keeper():
    if "user_id" not in session: return redirect(url_for('login'))
    
    amount = float(request.form.get("amount"))
    type_ = request.form.get("type") # deposit or withdraw
    notes = request.form.get("notes", "")
    
    today_str = datetime.now().strftime('%Y-%m-%d')
    submitted_date = request.form.get("date")
    if submitted_date and submitted_date < today_str:
        flash("You cannot add transactions for a previous date.", "danger")
        return redirect(url_for('keeper'))
        
    date = today_str
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor()
    
    if type_ == 'deposit':
        # Calculate current balance before this deposit
        cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM expenses WHERE user_id=%s", (user_id,))
        total_expenses = float(cursor.fetchone()[0] or 0)
        
        cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM income WHERE user_id=%s", (user_id,))
        total_income = float(cursor.fetchone()[0] or 0)
        
        cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM keeper WHERE user_id=%s AND type='deposit'", (user_id,))
        total_deposit = float(cursor.fetchone()[0] or 0)
        
        cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM keeper WHERE user_id=%s AND type='withdraw'", (user_id,))
        total_withdraw = float(cursor.fetchone()[0] or 0)
        
        keeper_balance = total_deposit - total_withdraw
        current_balance = total_income - total_expenses - keeper_balance
        
        if amount > current_balance:
            cursor.close()
            db.close()
            flash("Error: Insufficient Balance to Deposit.", "danger")
            return redirect(url_for('keeper'))
            
    elif type_ == 'withdraw':
        # Calculate current keeper balance before this withdraw
        cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM keeper WHERE user_id=%s AND type='deposit'", (user_id,))
        total_deposit = float(cursor.fetchone()[0] or 0)
        
        cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM keeper WHERE user_id=%s AND type='withdraw'", (user_id,))
        total_withdraw = float(cursor.fetchone()[0] or 0)
        
        keeper_balance = total_deposit - total_withdraw
        
        if amount > keeper_balance:
            cursor.close()
            db.close()
            flash("Error: Insufficient Keeper Vault balance.", "danger")
            return redirect(url_for('keeper'))

    cursor.execute("INSERT INTO keeper (user_id, amount, type, date, notes) VALUES (%s, %s, %s, %s, %s)", 
                   (user_id, amount, type_, date, notes))
    db.commit()
    cursor.close()
    db.close()
    
    flash("Keeper transaction successful.", "success")
    return redirect(url_for('keeper'))

@app.route("/delete_keeper/<int:id>", methods=["POST"])
def delete_keeper(id):
    if "user_id" not in session: return redirect(url_for('login'))
    
    flash("Deleting Keeper transactions is disabled.", "danger")
    return redirect(url_for('keeper'))

# ---------------- SETTINGS ----------------
@app.route("/settings")
def settings():
    if "user_id" not in session: return redirect(url_for('login'))
    
    db = get_db()
    cursor = db.cursor(dictionary=True)
    cursor.execute("SELECT * FROM categories WHERE user_id=%s", (session["user_id"],))
    categories = cursor.fetchall()
    cursor.close()
    db.close()
    
    return render_template("settings.html", categories=categories)

@app.route("/add_category", methods=["POST"])
def add_category():
    if "user_id" not in session: return redirect(url_for('login'))
    
    name = request.form.get("name")
    icon = request.form.get("icon")
    color = request.form.get("color")
    type_ = request.form.get("type")
    
    db = get_db()
    cursor = db.cursor()
    cursor.execute("INSERT INTO categories (user_id, name, icon, color, type) VALUES (%s, %s, %s, %s, %s)",
                   (session["user_id"], name, icon, color, type_))
    db.commit()
    cursor.close()
    db.close()
    flash("Category added.", "success")
    return redirect(url_for('settings'))

@app.route("/delete_category/<int:id>", methods=["POST"])
def delete_category(id):
    if "user_id" not in session: return redirect(url_for('login'))
    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM categories WHERE id=%s AND user_id=%s", (id, session["user_id"]))
    db.commit()
    cursor.close()
    db.close()
    flash("Category deleted.", "info")
    return redirect(url_for('settings'))

@app.route("/update_profile", methods=["POST"])
def update_profile():
    if "user_id" not in session: return redirect(url_for('login'))
    
    username = request.form.get("username")
    email = request.form.get("email")
    
    db = get_db()
    cursor = db.cursor()
    
    profile_pic = None
    if 'profile_pic' in request.files:
        file = request.files['profile_pic']
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            unique_filename = str(uuid.uuid4()) + "_" + filename
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], unique_filename)
            file.save(file_path)
            profile_pic = unique_filename
            
    if profile_pic:
        cursor.execute("UPDATE users SET username=%s, email=%s, profile_pic=%s WHERE id=%s", (username, email, profile_pic, session["user_id"]))
    else:
        cursor.execute("UPDATE users SET username=%s, email=%s WHERE id=%s", (username, email, session["user_id"]))
        
    db.commit()
    cursor.close()
    db.close()
    flash("Profile updated.", "success")
    return redirect(url_for('settings'))

@app.route("/delete_account", methods=["POST"])
def delete_account():
    if "user_id" not in session: return redirect(url_for('login'))
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    try:
        # 1. Select and delete user's profile picture if not default
        cursor.execute("SELECT profile_pic FROM users WHERE id=%s", (user_id,))
        user_row = cursor.fetchone()
        if user_row and user_row['profile_pic'] and user_row['profile_pic'] != 'default.png':
            file_path = os.path.join(app.config['UPLOAD_FOLDER'], user_row['profile_pic'])
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass
                    
        # 2. Select and delete expense receipts
        cursor.execute("SELECT receipt_path FROM expenses WHERE user_id=%s AND receipt_path IS NOT NULL", (user_id,))
        expense_rows = cursor.fetchall()
        for row in expense_rows:
            if row['receipt_path']:
                file_path = os.path.join(app.config['UPLOAD_FOLDER'], row['receipt_path'])
                if os.path.exists(file_path):
                    try:
                        os.remove(file_path)
                    except OSError:
                        pass
                        
        # 3. Select and delete income receipts
        cursor.execute("SELECT receipt_path FROM income WHERE user_id=%s AND receipt_path IS NOT NULL", (user_id,))
        income_rows = cursor.fetchall()
        for row in income_rows:
            if row['receipt_path']:
                file_path = os.path.join(app.config['UPLOAD_FOLDER'], row['receipt_path'])
                if os.path.exists(file_path):
                    try:
                        os.remove(file_path)
                    except OSError:
                        pass
                        
        # 4. Clean up the database tables manually
        cursor.close()
        cursor = db.cursor()
        
        cursor.execute("DELETE FROM expenses WHERE user_id=%s", (user_id,))
        cursor.execute("DELETE FROM income WHERE user_id=%s", (user_id,))
        cursor.execute("DELETE FROM keeper WHERE user_id=%s", (user_id,))
        cursor.execute("DELETE FROM budgets WHERE user_id=%s", (user_id,))
        cursor.execute("DELETE FROM categories WHERE user_id=%s", (user_id,))
        cursor.execute("DELETE FROM notifications WHERE user_id=%s", (user_id,))
        cursor.execute("DELETE FROM users WHERE id=%s", (user_id,))
        
        db.commit()
        session.clear()
        flash("Your account has been deleted successfully.", "success")
        return redirect(url_for('login'))
        
    except Exception as e:
        flash(f"An error occurred: {e}", "danger")
        return redirect(url_for('settings'))
        
    finally:
        cursor.close()
        db.close()

# ---------------- REPORTS / EXPORT ----------------
@app.route("/export")
def export():
    if "user_id" not in session: return redirect(url_for('login'))
    
    from_date = request.args.get('from_date')
    to_date = request.args.get('to_date')
    
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    date_cond_e = ""
    params_e = []
    if from_date:
        date_cond_e += " AND e.date >= %s"
        params_e.append(from_date)
    if to_date:
        date_cond_e += " AND e.date <= %s"
        params_e.append(to_date)
        
    date_cond_i = ""
    params_i = []
    if from_date:
        date_cond_i += " AND i.date >= %s"
        params_i.append(from_date)
    if to_date:
        date_cond_i += " AND i.date <= %s"
        params_i.append(to_date)
        
    date_cond_k = ""
    params_k = []
    if from_date:
        date_cond_k += " AND k.date >= %s"
        params_k.append(from_date)
    if to_date:
        date_cond_k += " AND k.date <= %s"
        params_k.append(to_date)
        
    query = f"""
        SELECT 'Expense' as Type, e.title as Title, e.amount as Amount, c.name as Category, e.date as Date, e.payment_method as PaymentMethod
        FROM expenses e LEFT JOIN categories c ON e.category_id = c.id 
        WHERE e.user_id = %s {date_cond_e}
        UNION ALL
        SELECT 'Income' as Type, i.title as Title, i.amount as Amount, c.name as Category, i.date as Date, '' as PaymentMethod
        FROM income i LEFT JOIN categories c ON i.category_id = c.id 
        WHERE i.user_id = %s {date_cond_i}
        UNION ALL
        SELECT CASE WHEN k.type = 'deposit' THEN 'Keeper Deposit' ELSE 'Keeper Withdraw' END as Type, 
               CASE WHEN k.notes IS NOT NULL AND k.notes != '' THEN k.notes ELSE 'Keeper Vault Transaction' END as Title,
               k.amount as Amount, 'Vault' as Category, k.date as Date, '' as PaymentMethod
        FROM keeper k 
        WHERE k.user_id = %s {date_cond_k}
        ORDER BY Date DESC
    """
    
    all_params = [user_id] + params_e + [user_id] + params_i + [user_id] + params_k
    cursor.execute(query, tuple(all_params))
    
    data = cursor.fetchall()
    cursor.close()
    db.close()

    # Generate CSV in-memory to prevent caching and sensitive data leakage between logins
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Type", "Title", "Amount", "Category", "Date", "Payment Method"])
    for d in data:
        writer.writerow([d['Type'], d['Title'], d['Amount'], d['Category'], d['Date'], d['PaymentMethod']])
        
    response = make_response(output.getvalue())
    response.headers["Content-Disposition"] = "attachment; filename=Financial_Report.csv"
    response.headers["Content-Type"] = "text/csv"
    # Prevent caching entirely
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

# ---------------- BUDGETS ----------------
@app.route("/budgets")
def budgets():
    if "user_id" not in session: return redirect(url_for('login'))
    user_id = session["user_id"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    
    current_month = datetime.now().strftime('%Y-%m')
    
    # Overall budget
    cursor.execute("SELECT * FROM budgets WHERE user_id=%s AND category_id IS NULL AND month=%s", (user_id, current_month))
    overall = cursor.fetchone()
    
    # Total spent in current month
    cursor.execute("SELECT COALESCE(SUM(amount), 0) as total FROM expenses WHERE user_id=%s AND substr(date, 1, 7) = %s", (user_id, current_month))
    total_spent = float(cursor.fetchone()['total'] or 0)
    
    # Category budgets
    cursor.execute("""
        SELECT b.amount, b.month, c.name, c.icon, c.color 
        FROM budgets b
        JOIN categories c ON b.category_id = c.id
        WHERE b.user_id=%s AND b.month=%s
        ORDER BY b.amount DESC
    """, (user_id, current_month))
    cat_budgets = cursor.fetchall()
    
    # Categories for dropdown
    cursor.execute("SELECT * FROM categories WHERE user_id=%s AND type='expense'", (user_id,))
    categories = cursor.fetchall()
    
    cursor.close()
    db.close()
    
    return render_template("budgets.html", current_month=current_month, overall=overall, total_spent=total_spent, cat_budgets=cat_budgets, categories=categories)

@app.route("/set_budget", methods=["POST"])
def set_budget():
    if "user_id" not in session: return redirect(url_for('login'))
    user_id = session["user_id"]
    month = request.form.get("month")
    category_id = request.form.get("category_id")
    if not category_id: category_id = None
    amount = float(request.form.get("amount"))
    
    db = get_db()
    cursor = db.cursor()
    
    if category_id:
        cursor.execute("DELETE FROM budgets WHERE user_id=%s AND category_id=%s AND month=%s", (user_id, category_id, month))
        cursor.execute("INSERT INTO budgets (user_id, category_id, amount, month) VALUES (%s, %s, %s, %s)", (user_id, category_id, amount, month))
    else:
        cursor.execute("DELETE FROM budgets WHERE user_id=%s AND category_id IS NULL AND month=%s", (user_id, month))
        cursor.execute("INSERT INTO budgets (user_id, amount, month) VALUES (%s, %s, %s)", (user_id, amount, month))
        
    db.commit()
    cursor.close()
    db.close()
    
    flash("Budget saved successfully.", "success")
    return redirect(url_for('budgets'))

if __name__ == "__main__":
    app.run(debug=True)