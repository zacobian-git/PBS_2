"""
Prakash Invoice System - Advanced POS & Billing System
Complete business management suite with 10 advanced features
Includes: Discounts, Loyalty, Barcode, Multi-location, User Roles, Subscriptions, 
Expenses, Purchase Orders, Returns, Advanced Analytics
Requires: Python 3.x, Flask, Flask-CORS, SQLite3
Install: pip install -r requirements.txt
"""

import os
import sys
import io
import webbrowser
import http.server
import threading
import socketserver
import time
import sqlite3
import json
from datetime import datetime, timedelta
import uuid
from decimal import Decimal
from functools import wraps

from flask import render_template
from werkzeug.security import generate_password_hash, check_password_hash

try:
    from .database import (
        get_db_connection as get_db_from_module,
        get_db_path,
        get_project_root,
        get_static_dir,
        get_templates_dir,
        init_database,
    )
except ImportError:
    from database import (
        get_db_connection as get_db_from_module,
        get_db_path,
        get_project_root,
        get_static_dir,
        get_templates_dir,
        init_database,
    )

# Fix Unicode encoding for Windows console
try:
    if sys.stdout and sys.stdout.encoding.lower() != 'utf-8':
        sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

# Get the project root directory (parent of app/)
APP_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = get_project_root()
APP_PORT = 5000

DATABASE_FILE = get_db_path()
TEMPLATES_DIR = get_templates_dir()
STATIC_DIR = get_static_dir()

# Global variable for actual port being used
ACTUAL_PORT = APP_PORT

PAGE_ROUTES = {
    'dashboard': '/',
    'pos': '/pos',
    'products': '/products',
    'inventory': '/inventory',
    'suppliers': '/suppliers',
    'invoices': '/invoices',
    'payments': '/payments',
    'vendors': '/vendors',
    'expenses': '/expenses',
    'staff': '/staff',
    'attendance': '/attendance',
    'customers': '/customers',
    'create': '/create',
    'reports': '/reports',
    'settings': '/settings',
}

def find_available_port(start_port=5000, max_attempts=10):
    """Find an available port starting from start_port"""
    import socket
    for port in range(start_port, start_port + max_attempts):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", port))
            sock.close()
            return port
        except OSError:
            continue
    return None

# Ensure data directory exists
os.makedirs(os.path.dirname(DATABASE_FILE), exist_ok=True)


def get_db_connection():
    """Get a database connection with row factory"""
    return get_db_from_module()


def row_to_dict(row):
    """Convert sqlite3.Row to dictionary"""
    if row is None:
        return None
    return dict(row)


def rows_to_list(rows):
    """Convert list of sqlite3.Row objects to list of dictionaries"""
    if rows is None:
        return []
    return [dict(row) for row in rows]


def clean_settings_payload(settings):
    """Remove legacy settings fields that should no longer be exposed."""
    settings_dict = dict(settings or {})
    return settings_dict


def create_app():
    """Create the unified Flask backend and frontend application."""
    try:
        from flask import Flask, request, jsonify, send_file
        from flask_cors import CORS
    except ImportError:
        print("WARNING: Flask not installed. Installing dependencies...")
        os.system(f"{sys.executable} -m pip install flask flask-cors --quiet")
        from flask import Flask, request, jsonify, send_file
        from flask_cors import CORS

    # Initialize database
    init_database()

    app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR, static_url_path="/static")
    CORS(app, resources={r"/api/*": {"origins": "*"}})

    @app.route('/api/login', methods=['POST'])
    def login():
        data = request.get_json()
        username = data.get('username')
        password = data.get('password')
        
        if not username or not password:
            return jsonify({'success': False, 'message': 'Username and password required'}), 400

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT u.*, ur.name as roleName
            FROM Users u
            LEFT JOIN UserRoles ur ON u.roleId = ur.id
            WHERE u.username = ? AND u.isActive = 1
        ''', (username,))
        user = cursor.fetchone()

        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'Invalid username or password'}), 401

        user_dict = row_to_dict(user)
        stored_password = user_dict.get('password', '')

        # Supports legacy plain password and secure hashed password (pbkdf2, sha256, scrypt)
        valid_password = False
        if stored_password:
            if stored_password.startswith('pbkdf2:') or stored_password.startswith('sha256:') or stored_password.startswith('scrypt:'):
                valid_password = check_password_hash(stored_password, password)
            else:
                valid_password = (stored_password == password)

        if not valid_password:
            conn.close()
            return jsonify({'success': False, 'message': 'Invalid username or password'}), 401

        # Remove password from response
        user_dict.pop('password', None)
        conn.close()
        return jsonify({'success': True, 'user': user_dict})

    def render_frontend(page_name='dashboard'):
        return render_template(
            "app_shell.html",
            initial_page=page_name,
            page_routes=PAGE_ROUTES,
        )

    @app.route("/")
    def index():
        return render_frontend('dashboard')

    @app.route("/pos")
    def pos_page():
        return render_frontend('pos')

    @app.route("/products")
    def products_page():
        return render_frontend('products')

    @app.route("/inventory")
    def inventory_page():
        return render_frontend('inventory')

    @app.route("/suppliers")
    def suppliers_page():
        return render_frontend('suppliers')

    @app.route("/invoices")
    def invoices_page():
        return render_frontend('invoices')

    @app.route("/payments")
    def payments_page():
        return render_frontend('payments')

    @app.route("/vendors")
    def vendors_page():
        return render_frontend('vendors')

    @app.route("/expenses")
    def expenses_page():
        return render_frontend('expenses')

    @app.route("/staff")
    def staff_page():
        return render_frontend('staff')

    @app.route("/attendance")
    def attendance_page():
        return render_frontend('attendance')

    @app.route("/customers")
    def customers_page():
        return render_frontend('customers')

    @app.route("/create")
    def create_invoice_page():
        return render_frontend('create')

    @app.route("/reports")
    def reports_page():
        return render_frontend('reports')

    @app.route("/settings")
    def settings_page():
        return render_frontend('settings')

    # Role-based access control helpers
    ROLE_PERMISSIONS = {
        'admin': {'add_user', 'delete_any', 'add_product', 'manage_all'},
        'manager': {'delete_any', 'add_product', 'manage_all'},
        'warehouse': {'add_product'},
        'accountant': {'add_product', 'manage_all'},
        'cashier': set()
    }

    def get_request_role():
        role = request.headers.get('X-User-Role', '').strip().lower()
        if not role:
            role = request.args.get('role', '').strip().lower()
        if not role:
            role = 'admin'  # Default to admin if no role provided
        return role

    def require_permission(action):
        def decorator(func):
            @wraps(func)
            def wrapper(*args, **kwargs):
                role = get_request_role()
                if not role:
                    return jsonify({'success': False, 'error': 'You dont have access for this action'}), 403

                if role not in ROLE_PERMISSIONS:
                    return jsonify({'success': False, 'error': 'You dont have access for this action'}), 403

                if action not in ROLE_PERMISSIONS[role] and 'manage_all' not in ROLE_PERMISSIONS[role]:
                    return jsonify({'success': False, 'error': 'You dont have access for this action'}), 403

                return func(*args, **kwargs)
            return wrapper
        return decorator

    # ==================== SETTINGS ====================
    @app.route('/api/settings', methods=['GET'])
    def get_settings():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Settings WHERE id = 1')
        settings = cursor.fetchone()
        conn.close()
        if settings:
            return jsonify(clean_settings_payload(row_to_dict(settings)))
        return jsonify({'businessName': 'Prakash Business'})

    @app.route('/api/settings', methods=['POST'])
    def update_settings():
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Settings SET
            businessName = ?, businessEmail = ?, businessPhone = ?,
            businessAddress = ?, invoicePrefix = ?, currency = ?,
            taxRate = ?, taxName = ?, gstNumber = ?,
            enableLoyalty = ?, enableSubscriptions = ?, enableExpenses = ?,
            updatedAt = CURRENT_TIMESTAMP
            WHERE id = 1
        ''', (
            data.get('businessName', 'Prakash Business'),
            data.get('businessEmail', ''),
            data.get('businessPhone', ''),
            data.get('businessAddress', ''),
            data.get('invoicePrefix', 'INV'),
            data.get('currency', '₹'),
            float(data.get('taxRate') or 0),
            data.get('taxName', 'Tax'),
            data.get('gstNumber', ''),
            data.get('enableLoyalty', 1),
            data.get('enableSubscriptions', 1),
            data.get('enableExpenses', 1)
        ))
        conn.commit()
        cursor.execute('SELECT * FROM Settings WHERE id = 1')
        settings = clean_settings_payload(row_to_dict(cursor.fetchone()))
        conn.close()
        return jsonify({'success': True, 'settings': settings})

    # ==================== LOCATIONS ====================
    @app.route('/api/locations', methods=['GET'])
    def get_locations():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Locations WHERE isActive = 1 ORDER BY name')
        locations = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(locations)

    @app.route('/api/locations', methods=['POST'])
    def create_location():
        data = request.get_json()
        location_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO Locations (id, name, address, city, phone, email)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (location_id, data.get('name'), data.get('address'),
              data.get('city'), data.get('phone'), data.get('email')))
        conn.commit()
        cursor.execute('SELECT * FROM Locations WHERE id = ?', (location_id,))
        location = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'location': location})

    @app.route('/api/locations/<location_id>', methods=['PUT'])
    def update_location(location_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Locations SET
            name = ?, address = ?, city = ?, phone = ?, email = ?,
            updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('address'), data.get('city'),
              data.get('phone'), data.get('email'), location_id))
        conn.commit()
        cursor.execute('SELECT * FROM Locations WHERE id = ?', (location_id,))
        location = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'location': location})

    # ==================== USER ROLES & USERS ====================
    @app.route('/api/roles', methods=['GET'])
    def get_roles():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM UserRoles ORDER BY name')
        roles = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(roles)

    @app.route('/api/users', methods=['GET'])
    def get_users():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT u.*, ur.name as roleName
            FROM Users u
            LEFT JOIN UserRoles ur ON u.roleId = ur.id
            WHERE u.isActive = 1
            ORDER BY u.fullName
        ''')
        users = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(users)

    @app.route('/api/users', methods=['POST'])
    @require_permission('add_user')
    def create_user():
        data = request.get_json()
        username = (data.get('username') or '').strip()
        password = (data.get('password') or '').strip()

        if not username or not password:
            return jsonify({'success': False, 'message': 'Username and password are required'}), 400

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('SELECT 1 FROM Users WHERE username = ?', (username,))
        if cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'message': 'Username already exists'}), 409

        user_id = str(uuid.uuid4())
        hashed_password = generate_password_hash(password)

        cursor.execute('''
            INSERT INTO Users (id, username, password, fullName, email, roleId, locationId)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, username, hashed_password, data.get('fullName'),
              data.get('email'), data.get('roleId'), data.get('locationId')))
        conn.commit()
        cursor.execute('''
            SELECT u.*, ur.name as roleName
            FROM Users u
            LEFT JOIN UserRoles ur ON u.roleId = ur.id
            WHERE u.id = ?
        ''', (user_id,))
        user = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'user': user})

    @app.route('/api/users/<user_id>', methods=['PUT'])
    @require_permission('add_user')
    def update_user(user_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Users SET
            username = ?, fullName = ?, email = ?, roleId = ?, locationId = ?,
            updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('username'), data.get('fullName'), data.get('email'),
              data.get('roleId'), data.get('locationId'), user_id))
        conn.commit()
        cursor.execute('''
            SELECT u.*, ur.name as roleName
            FROM Users u
            LEFT JOIN UserRoles ur ON u.roleId = ur.id
            WHERE u.id = ?
        ''', (user_id,))
        user = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'user': user})

    @app.route('/api/users/<user_id>', methods=['DELETE'])
    @require_permission('add_user')
    def delete_user(user_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        # Soft delete by setting isActive to 0
        cursor.execute('UPDATE Users SET isActive = 0, updatedAt = CURRENT_TIMESTAMP WHERE id = ?', (user_id,))
        conn.commit()
        conn.close()
        return jsonify({'success': True})

    @app.route('/api/users/<user_id>/change-password', methods=['POST'])
    @require_permission('add_user')
    def change_user_password(user_id):
        data = request.get_json()
        new_password = data.get('newPassword')
        if not new_password:
            return jsonify({'success': False, 'message': 'New password is required'}), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        hashed_password = generate_password_hash(new_password)
        cursor.execute('''
            UPDATE Users SET password = ?, updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (hashed_password, user_id))
        conn.commit()
        conn.close()
        return jsonify({'success': True})

    # ==================== CUSTOMERS ====================
    @app.route('/api/customers', methods=['GET'])
    def get_customers():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Customers ORDER BY name')
        customers = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(customers)

    @app.route('/api/customers', methods=['POST'])
    def create_customer():
        data = request.get_json()
        customer_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO Customers (id, name, email, phone, city, address, loyaltyTier)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (customer_id, data.get('name'), data.get('email'), data.get('phone'),
              data.get('city'), data.get('address'), 'Bronze'))
        conn.commit()
        cursor.execute('SELECT * FROM Customers WHERE id = ?', (customer_id,))
        customer = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'customer': customer})

    @app.route('/api/customers/<customer_id>', methods=['PUT'])
    def update_customer(customer_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Customers SET
            name = ?, email = ?, phone = ?, city = ?, address = ?,
            loyaltyTier = ?, updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('email'), data.get('phone'),
              data.get('city'), data.get('address'), data.get('loyaltyTier'), customer_id))
        conn.commit()
        cursor.execute('SELECT * FROM Customers WHERE id = ?', (customer_id,))
        customer = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'customer': customer})

    # ==================== PRODUCTS ====================
    @app.route('/api/products', methods=['GET'])
    def get_products():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Products ORDER BY name')
        products = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(products)

    @app.route('/api/products', methods=['POST'])
    @require_permission('add_product')
    def create_product():
        data = request.get_json()
        product_id = str(uuid.uuid4())
        
        # Auto-generate SKU if not provided
        sku = data.get('sku')
        if not sku:
            name = data.get('name', '')
            category = data.get('category', '')
            sku_prefix = f"{name[:3].upper()}{category[:2].upper()}"
            
            # Find the highest existing SKU suffix for this prefix
            conn_check = get_db_connection()
            cursor_check = conn_check.cursor()
            cursor_check.execute("SELECT sku FROM Products WHERE sku LIKE ? ORDER BY sku DESC LIMIT 1", (f"{sku_prefix}%",))
            last_sku = cursor_check.fetchone()
            conn_check.close()
            
            if last_sku and last_sku['sku'] and last_sku['sku'].startswith(sku_prefix):
                try:
                    last_suffix = int(last_sku['sku'][len(sku_prefix):])
                    new_suffix = last_suffix + 1
                except ValueError:
                    new_suffix = 1 # Fallback if suffix is not a number
            else:
                new_suffix = 1
            
            sku = f"{sku_prefix}{new_suffix:04d}"

        # Generate a simple barcode from the SKU
        barcode = data.get('barcode')
        if not barcode:
            barcode = sku # Use SKU as barcode for simplicity

        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute('''
                INSERT INTO Products (id, name, category, unit, price, cost, stock, minStock, sku, barcode)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (product_id, data.get('name'), data.get('category'), data.get('unit', 'Pieces'),
                  data.get('price'), data.get('cost', 0), data.get('stock', 0),
                  data.get('minStock', 10), sku, barcode))
            conn.commit()
        except sqlite3.IntegrityError as e:
            conn.close()
            if 'sku' in str(e).lower():
                return jsonify({'success': False, 'error': 'SKU already exists'}), 400
            elif 'barcode' in str(e).lower():
                return jsonify({'success': False, 'error': 'Barcode already exists'}), 400
            else:
                return jsonify({'success': False, 'error': 'Product data conflict'}), 400
        cursor.execute('SELECT * FROM Products WHERE id = ?', (product_id,))
        product = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'product': product})

    @app.route('/api/products/<product_id>', methods=['PUT'])
    def update_product(product_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Products SET
            name = ?, category = ?, unit = ?, price = ?, cost = ?, stock = ?, minStock = ?,
            sku = ?, barcode = ?, updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('category'), data.get('unit'),
              data.get('price'), data.get('cost'), data.get('stock'),
              data.get('minStock'), data.get('sku'), data.get('barcode'), product_id))
        conn.commit()
        cursor.execute('SELECT * FROM Products WHERE id = ?', (product_id,))
        product = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'product': product})

    @app.route('/api/barcode/<path:barcode_str>', methods=['GET'])
    def generate_barcode_image(barcode_str):
        try:
            import barcode
            from barcode.writer import ImageWriter
            
            # Generate barcode
            code128 = barcode.get_barcode_class('code128')
            barcode_instance = code128(barcode_str, writer=ImageWriter())
            
            # Save to a byte stream
            buffer = io.BytesIO()
            barcode_instance.write(buffer)
            buffer.seek(0)
            
            return send_file(buffer, mimetype='image/png')
        except Exception as e:
            print(f"Error generating barcode: {e}")
            return jsonify({'error': 'Failed to generate barcode'}), 500

    # Find product by barcode
    @app.route('/api/products/barcode/<barcode>', methods=['GET'])
    def get_product_by_barcode(barcode):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Products WHERE barcode = ?', (barcode,))
        product = row_to_dict(cursor.fetchone())
        conn.close()
        if product:
            return jsonify(product)
        return jsonify({'error': 'Product not found'}), 404

    # ==================== SUPPLIERS ====================
    @app.route('/api/suppliers', methods=['GET'])
    def get_suppliers():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Suppliers ORDER BY name')
        suppliers = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(suppliers)

    @app.route('/api/suppliers', methods=['POST'])
    def create_supplier():
        data = request.get_json()
        supplier_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO Suppliers (id, name, contactPerson, email, phone, city)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (supplier_id, data.get('name'), data.get('contactPerson'), 
              data.get('email'), data.get('phone'), data.get('city')))
        conn.commit()
        cursor.execute('SELECT * FROM Suppliers WHERE id = ?', (supplier_id,))
        supplier = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'supplier': supplier})

    @app.route('/api/suppliers/<supplier_id>', methods=['PUT'])
    def update_supplier(supplier_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Suppliers SET
            name = ?, contactPerson = ?, email = ?, phone = ?, city = ?,
            updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('contactPerson'), data.get('email'),
              data.get('phone'), data.get('city'), supplier_id))
        conn.commit()
        cursor.execute('SELECT * FROM Suppliers WHERE id = ?', (supplier_id,))
        supplier = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'supplier': supplier})

    # ==================== PAYMENTS ====================
    @app.route('/api/payments', methods=['GET'])
    def get_payments():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT p.*, i.invoiceNo FROM Payments p
            LEFT JOIN Invoices i ON p.invoiceId = i.id
            ORDER BY p.createdAt DESC
        ''')
        payments = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(payments)

    @app.route('/api/payments', methods=['POST'])
    def create_payment():
        data = request.get_json()
        payment_id = str(uuid.uuid4())
        invoice_id = data.get('invoiceId')
        amount = Decimal(data.get('amount', 0))
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        try:
            # Insert payment
            cursor.execute('''
                INSERT INTO Payments (id, invoiceId, amount, method, status, reference, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (payment_id, invoice_id, float(amount), data.get('method'), 
                  data.get('status', 'Completed'), data.get('reference'), data.get('notes')))

            # Get invoice total and total paid
            cursor.execute('SELECT total FROM Invoices WHERE id = ?', (invoice_id,))
            invoice = cursor.fetchone()
            invoice_total = Decimal(invoice['total']) if invoice else Decimal(0)

            cursor.execute('SELECT SUM(amount) as paid FROM Payments WHERE invoiceId = ?', (invoice_id,))
            total_paid = Decimal(cursor.fetchone()['paid'] or 0)

            # Update invoice status
            new_status = 'Paid' if total_paid >= invoice_total else 'Partial'
            cursor.execute('UPDATE Invoices SET status = ? WHERE id = ?', (new_status, invoice_id))

            conn.commit()
            
            cursor.execute('SELECT * FROM Payments WHERE id = ?', (payment_id,))
            payment = row_to_dict(cursor.fetchone())
            return jsonify({'success': True, 'payment': payment, 'invoiceStatus': new_status})

        except Exception as e:
            conn.rollback()
            print(f"Error in create_payment: {e}")
            return jsonify({'error': str(e)}), 500
        finally:
            conn.close()

    # ==================== STOCK MOVEMENTS ====================
    @app.route('/api/stock-movements', methods=['GET'])
    def get_stock_movements():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT sm.*, p.name as productName FROM StockMovements sm
            LEFT JOIN Products p ON sm.productId = p.id
            ORDER BY sm.createdAt DESC
        ''')
        movements = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(movements)

    @app.route('/api/stock-movements', methods=['POST'])
    def create_stock_movement():
        data = request.get_json()
        movement_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Update product stock
        product_type = data.get('type', 'in')
        quantity = data.get('quantity', 0)
        if product_type == 'in':
            cursor.execute('UPDATE Products SET stock = stock + ? WHERE id = ?',
                          (quantity, data.get('productId')))
        else:
            cursor.execute('UPDATE Products SET stock = stock - ? WHERE id = ?',
                          (quantity, data.get('productId')))
        
        cursor.execute('''
            INSERT INTO StockMovements (id, productId, type, quantity, reason, reference)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (movement_id, data.get('productId'), product_type, quantity,
              data.get('reason'), data.get('reference')))
        conn.commit()
        cursor.execute('SELECT * FROM StockMovements WHERE id = ?', (movement_id,))
        movement = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'stockMovement': movement})

    # ==================== PROMOTIONS & DISCOUNTS ====================
    @app.route('/api/promotions', methods=['GET'])
    def get_promotions():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Promotions WHERE isActive = 1 ORDER BY name')
        promotions = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(promotions)

    @app.route('/api/promotions', methods=['POST'])
    def create_promotion():
        data = request.get_json()
        promo_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO Promotions (id, name, type, value, applicableProducts, 
                                   applicableCustomers, minAmount, startDate, endDate)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (promo_id, data.get('name'), data.get('type'), data.get('value'),
              json.dumps(data.get('applicableProducts', [])),
              json.dumps(data.get('applicableCustomers', [])),
              data.get('minAmount', 0), data.get('startDate'), data.get('endDate')))
        conn.commit()
        cursor.execute('SELECT * FROM Promotions WHERE id = ?', (promo_id,))
        promotion = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'promotion': promotion})

    @app.route('/api/promotions/<promo_id>', methods=['PUT'])
    def update_promotion(promo_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Promotions SET
            name = ?, type = ?, value = ?, minAmount = ?, isActive = ?,
            updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('type'), data.get('value'),
              data.get('minAmount'), data.get('isActive', 1), promo_id))
        conn.commit()
        cursor.execute('SELECT * FROM Promotions WHERE id = ?', (promo_id,))
        promotion = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'promotion': promotion})

    # ==================== LOYALTY & REWARDS ====================
    @app.route('/api/loyalty/<customer_id>', methods=['GET'])
    def get_customer_loyalty(customer_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT loyaltyPoints, loyaltyTier, totalSpent FROM Customers WHERE id = ?', 
                      (customer_id,))
        customer = row_to_dict(cursor.fetchone())
        
        cursor.execute('SELECT * FROM LoyaltyRewards WHERE customerId = ? ORDER BY createdAt DESC', 
                      (customer_id,))
        rewards = rows_to_list(cursor.fetchall())
        conn.close()
        
        if customer:
            return jsonify({
                'loyaltyPoints': customer['loyaltyPoints'],
                'loyaltyTier': customer['loyaltyTier'],
                'totalSpent': customer['totalSpent'],
                'rewards': rewards
            })
        return jsonify({'error': 'Customer not found'}), 404

    @app.route('/api/loyalty/<customer_id>/redeem', methods=['POST'])
    def redeem_loyalty(customer_id):
        data = request.get_json()
        reward_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('SELECT loyaltyPoints FROM Customers WHERE id = ?', (customer_id,))
        row = cursor.fetchone()
        if not row or row['loyaltyPoints'] < data.get('points', 0):
            conn.close()
            return jsonify({'error': 'Insufficient loyalty points'}), 400

        # Deduct points
        cursor.execute('''
            UPDATE Customers SET 
            loyaltyPoints = loyaltyPoints - ?,
            updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('points'), customer_id))

        # Record reward redemption
        cursor.execute('''
            INSERT INTO LoyaltyRewards (id, customerId, pointsRedeemed, description, redeemDate)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ''', (reward_id, customer_id, data.get('points'), data.get('description')))

        conn.commit()
        cursor.execute('SELECT loyaltyPoints FROM Customers WHERE id = ?', (customer_id,))
        updated = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'remainingPoints': updated['loyaltyPoints']})

    # ==================== INVOICES ====================
    @app.route('/api/invoices', methods=['GET'])
    def get_invoices():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT i.*, GROUP_CONCAT(
                json_object('id', ii.id, 'productId', ii.productId, 'description', ii.description,
                           'quantity', ii.quantity, 'price', ii.price),
                ','
            ) as itemsJson
            FROM Invoices i
            LEFT JOIN InvoiceItems ii ON i.id = ii.invoiceId
            GROUP BY i.id
            ORDER BY i.createdAt DESC
        ''')
        rows = cursor.fetchall()
        invoices = []
        for row in rows:
            inv = row_to_dict(row)
            if inv['itemsJson']:
                try:
                    items_str = '[' + inv['itemsJson'] + ']'
                    inv['items'] = json.loads(items_str)
                except:
                    inv['items'] = []
            else:
                inv['items'] = []
            del inv['itemsJson']
            invoices.append(inv)
        conn.close()
        return jsonify(invoices)

    @app.route('/api/dashboard/monthly', methods=['GET'])
    def get_monthly_revenue():
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT strftime('%m', invoiceDate) as month, SUM(total) as revenue
                FROM Invoices
                WHERE status = 'Paid' AND strftime('%Y', invoiceDate) = strftime('%Y', 'now')
                GROUP BY month
            """)
            rows = cursor.fetchall()
            monthly_data = {f"{int(row['month']):02d}": row['revenue'] for row in rows}
            
            # Format for Chart.js
            month_map = {'01': 'Jan', '02': 'Feb', '03': 'Mar', '04': 'Apr', '05': 'May', '06': 'Jun', '07': 'Jul', '08': 'Aug', '09': 'Sep', '10': 'Oct', '11': 'Nov', '12': 'Dec'}
            chart_data = {name: monthly_data.get(num, 0) for num, name in month_map.items()}
            
            return jsonify(chart_data)
        except Exception as e:
            print(f"Error in get_monthly_revenue: {e}")
            return jsonify({}), 500
        finally:
            conn.close()

    @app.route('/api/invoices', methods=['POST'])
    def create_invoice():
        data = request.get_json()
        invoice_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()

        # Calculate totals with discount
        subtotal = sum(Decimal(str(item.get('quantity', 0))) * Decimal(str(item.get('price', 0))) for item in data.get('items', []))
        discount_percent = Decimal(str(data.get('discountPercent', 0)))
        discount = Decimal(str(data.get('discount', subtotal * (discount_percent / 100))))
        if discount > subtotal:
            discount = subtotal

        tax_rate = Decimal(str(data.get('taxPercent', data.get('taxRate', 0))))
        taxable_amount = subtotal - discount
        tax_amount = taxable_amount * (tax_rate / 100) if tax_rate else Decimal('0')
        total = taxable_amount + tax_amount

        # Calculate loyalty points (1 point per rupee)
        loyalty_points = int(total)

        cursor.execute('''
            INSERT INTO Invoices 
            (id, invoiceNo, customerId, locationId, invoiceDate, dueDate, status, notes, 
             subtotal, discount, taxRate, taxAmount, total, loyaltyPointsEarned)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (invoice_id, data.get('invoiceNo'), data.get('customerId'), data.get('locationId'),
              data.get('invoiceDate'), data.get('dueDate'), data.get('status', 'Draft'),
              data.get('notes'), round(float(subtotal), 2), round(float(discount), 2),
              round(float(tax_rate), 2), round(float(tax_amount), 2),
              round(float(total), 2), loyalty_points))

        # Insert invoice items
        for item in data.get('items', []):
            cursor.execute('''
                INSERT INTO InvoiceItems (invoiceId, productId, description, quantity, price)
                VALUES (?, ?, ?, ?, ?)
            ''', (invoice_id, item.get('productId'), item.get('description'),
                  item.get('quantity'), item.get('price')))

        # Add loyalty points to customer
        if data.get('customerId') and data.get('customerId') != 'walk-in':
            cursor.execute('''
                UPDATE Customers SET
                loyaltyPoints = loyaltyPoints + ?,
                totalSpent = totalSpent + ?,
                updatedAt = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (loyalty_points, float(total), data.get('customerId')))

        conn.commit()
        cursor.execute('''
            SELECT i.*, GROUP_CONCAT(
                json_object('id', ii.id, 'productId', ii.productId, 'description', ii.description,
                           'quantity', ii.quantity, 'price', ii.price),
                ','
            ) as itemsJson
            FROM Invoices i
            LEFT JOIN InvoiceItems ii ON i.id = ii.invoiceId
            WHERE i.id = ?
            GROUP BY i.id
        ''', (invoice_id,))
        row = cursor.fetchone()
        invoice = row_to_dict(row)
        if invoice['itemsJson']:
            try:
                items_str = '[' + invoice['itemsJson'] + ']'
                invoice['items'] = json.loads(items_str)
            except:
                invoice['items'] = []
        else:
            invoice['items'] = []
        del invoice['itemsJson']
        conn.close()
        return jsonify({'success': True, 'invoice': invoice})

    # ==================== POS SALE ====================
    @app.route('/api/pos/sale', methods=['POST'])
    def complete_pos_sale():
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        
        try:
            # 1. Calculate totals
            subtotal = sum(Decimal(str(item.get('price', 0))) * Decimal(str(item.get('quantity', 0))) for item in data.get('items', []))
            discount_percent = Decimal(str(data.get('discountPercent', 0)))
            discount_amount = subtotal * (discount_percent / 100)
            tax_percent = Decimal(str(data.get('taxPercent', 0)))
            taxable_amount = subtotal - discount_amount
            tax_amount = taxable_amount * (tax_percent / 100) if tax_percent else Decimal('0')
            total = taxable_amount + tax_amount

            # 2. Create Invoice
            invoice_id = str(uuid.uuid4())
            invoice_no = f"INV-{int(time.time())}" # Simple invoice number
            customer_id = data.get('customerId') if data.get('customerId') else None

            cursor.execute('''
                INSERT INTO Invoices (id, invoiceNo, customerId, invoiceDate, status, subtotal, discount, taxRate, taxAmount, total)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?, ?, ?)
            ''', (
                invoice_id, invoice_no, customer_id, 'Paid',
                float(subtotal), float(discount_amount), float(tax_percent), float(tax_amount), float(total)
            ))

            # 3. Create Payment record for POS sale
            payment_id = str(uuid.uuid4())
            payment_method = data.get('paymentMethod', 'Cash')
            cursor.execute('''
                INSERT INTO Payments (id, invoiceId, amount, method, status, notes)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (payment_id, invoice_id, float(total), payment_method, 'Completed', 'POS Sale Payment'))

            # 4. Insert Invoice Items and Update Stock
            for item in data.get('items', []):
                cursor.execute('''
                    INSERT INTO InvoiceItems (invoiceId, productId, description, quantity, price)
                    VALUES (?, ?, ?, ?, ?)
                ''', (invoice_id, item.get('productId'), item.get('description'), item.get('quantity'), item.get('price')))
                
                cursor.execute('UPDATE Products SET stock = stock - ? WHERE id = ?', (item.get('quantity'), item.get('productId')))

            conn.commit()

            # 5. Fetch created invoice to return
            cursor.execute("SELECT * FROM Invoices WHERE id = ?", (invoice_id,))
            invoice_data = row_to_dict(cursor.fetchone())
            invoice_data['items'] = data.get('items', [])
            invoice_data['discountPercent'] = float(discount_percent)
            invoice_data['taxRate'] = float(tax_percent)
            invoice_data['taxAmount'] = float(tax_amount)
            invoice_data['paidAmount'] = float(total)
            invoice_data['balance'] = 0.0

            return jsonify(invoice_data)

        except Exception as e:
            conn.rollback()
            print(f"Error in POS sale: {e}")
            return jsonify({'error': str(e)}), 500
        finally:
            conn.close()

    # ==================== RETURNS & REFUNDS ====================
    @app.route('/api/returns', methods=['GET'])
    def get_returns():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Returns ORDER BY returnDate DESC')
        returns = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(returns)

    @app.route('/api/returns', methods=['POST'])
    def create_return():
        data = request.get_json()
        return_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()

        # Get invoice to calculate refund
        cursor.execute('SELECT total FROM Invoices WHERE id = ?', (data.get('invoiceId'),))
        row = cursor.fetchone()
        refund_amount = row['total'] if row else 0

        cursor.execute('''
            INSERT INTO Returns (id, invoiceId, returnDate, reason, refundAmount, notes)
            VALUES (?, ?, CURRENT_TIMESTAMP, ?, ?, ?)
        ''', (return_id, data.get('invoiceId'), data.get('reason'),
              refund_amount, data.get('notes')))

        conn.commit()
        cursor.execute('SELECT * FROM Returns WHERE id = ?', (return_id,))
        return_record = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'return': return_record})

    @app.route('/api/returns/<return_id>/approve', methods=['PUT'])
    def approve_return(return_id):
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('SELECT invoiceId, refundAmount FROM Returns WHERE id = ?', (return_id,))
        ret = cursor.fetchone()
        if not ret:
            conn.close()
            return jsonify({'error': 'Return not found'}), 404

        # Update return status
        cursor.execute('''
            UPDATE Returns SET status = 'Approved', updatedAt = CURRENT_TIMESTAMP WHERE id = ?
        ''', (return_id,))

        # Update invoice status
        cursor.execute('''
            UPDATE Invoices SET status = 'Returned' WHERE id = ?
        ''', (ret['invoiceId'],))

        # Create refund payment
        payment_id = str(uuid.uuid4())
        cursor.execute('''
            INSERT INTO Payments (id, invoiceId, amount, method, status, notes)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (payment_id, ret['invoiceId'], -ret['refundAmount'], 'Refund', 'Completed',
              'Automatic refund for return'))

        conn.commit()
        cursor.execute('SELECT * FROM Returns WHERE id = ?', (return_id,))
        return_record = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'return': return_record})

    # ==================== PURCHASE ORDERS ====================
    @app.route('/api/purchase-orders', methods=['GET'])
    def get_purchase_orders():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT po.*, s.name as supplierName,
                   GROUP_CONCAT(
                       json_object('id', poi.id, 'productId', poi.productId,
                                  'quantity', poi.quantity, 'price', poi.price,
                                  'receivedQuantity', poi.receivedQuantity),
                       ','
                   ) as itemsJson
            FROM PurchaseOrders po
            LEFT JOIN Suppliers s ON po.supplierId = s.id
            LEFT JOIN POItems poi ON po.id = poi.poId
            GROUP BY po.id
            ORDER BY po.orderDate DESC
        ''')
        rows = cursor.fetchall()
        orders = []
        for row in rows:
            order = row_to_dict(row)
            if order['itemsJson']:
                try:
                    items_str = '[' + order['itemsJson'] + ']'
                    order['items'] = json.loads(items_str)
                except:
                    order['items'] = []
            else:
                order['items'] = []
            del order['itemsJson']
            orders.append(order)
        conn.close()
        return jsonify(orders)

    @app.route('/api/purchase-orders', methods=['POST'])
    def create_purchase_order():
        data = request.get_json()
        po_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()

        # Calculate totals
        subtotal = sum(item.get('quantity', 0) * item.get('price', 0) for item in data.get('items', []))
        total = subtotal

        cursor.execute('''
            INSERT INTO PurchaseOrders 
            (id, poNumber, supplierId, locationId, orderDate, expectedDelivery, status, notes, subtotal, total)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?, ?)
        ''', (po_id, data.get('poNumber'), data.get('supplierId'), data.get('locationId'),
              data.get('expectedDelivery'), data.get('status', 'Draft'), data.get('notes'),
              round(subtotal, 2), round(total, 2)))

        # Add items
        for item in data.get('items', []):
            cursor.execute('''
                INSERT INTO POItems (poId, productId, quantity, price)
                VALUES (?, ?, ?, ?)
            ''', (po_id, item.get('productId'), item.get('quantity'), item.get('price')))

        conn.commit()
        cursor.execute('SELECT * FROM PurchaseOrders WHERE id = ?', (po_id,))
        order = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'purchaseOrder': order})

    # ==================== SUBSCRIPTIONS ====================
    @app.route('/api/subscriptions', methods=['GET'])
    def get_subscriptions():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Subscriptions WHERE status = "Active" ORDER BY name')
        subscriptions = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(subscriptions)

    @app.route('/api/subscriptions', methods=['POST'])
    def create_subscription():
        data = request.get_json()
        sub_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('''
            INSERT INTO Subscriptions 
            (id, customerId, name, description, amount, frequency, startDate, endDate, nextBillingDate)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (sub_id, data.get('customerId'), data.get('name'), data.get('description'),
              data.get('amount'), data.get('frequency'), data.get('startDate'),
              data.get('endDate'), data.get('nextBillingDate')))

        conn.commit()
        cursor.execute('SELECT * FROM Subscriptions WHERE id = ?', (sub_id,))
        subscription = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'subscription': subscription})

    # ==================== VENDOR CATEGORIES ====================
    @app.route('/api/vendor-categories', methods=['GET'])
    def get_vendor_categories():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM VendorCategories ORDER BY name')
        categories = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(categories)

    @app.route('/api/vendor-categories', methods=['POST'])
    def create_vendor_category():
        data = request.get_json()
        name = data.get('name', '').strip()
        if not name:
            return jsonify({'error': 'Name is required'}), 400
            
        category_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute('INSERT INTO VendorCategories (id, name) VALUES (?, ?)', (category_id, name))
            conn.commit()
            cursor.execute('SELECT * FROM VendorCategories WHERE id = ?', (category_id,))
            category = row_to_dict(cursor.fetchone())
            return jsonify({'success': True, 'category': category})
        except sqlite3.IntegrityError:
            return jsonify({'error': 'Category already exists'}), 400
        finally:
            conn.close()

    # ==================== STAFF ====================
    @app.route('/api/staff', methods=['GET'])
    def get_staff():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Staff WHERE isActive = 1 ORDER BY fullName')
        staff = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(staff)

    @app.route('/api/staff', methods=['POST'])
    def create_staff():
        data = request.get_json()
        staff_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute('''
                INSERT INTO Staff (id, fullName, email, phone, address, designation, 
                                 department, salary, joiningDate, locationId, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (staff_id, data.get('fullName'), data.get('email'), data.get('phone'),
                  data.get('address'), data.get('designation'), data.get('department'),
                  data.get('salary', 0), data.get('joiningDate'), data.get('locationId'),
                  data.get('notes')))
            conn.commit()
            cursor.execute('SELECT * FROM Staff WHERE id = ?', (staff_id,))
            member = row_to_dict(cursor.fetchone())
            return jsonify({'success': True, 'staff': member})
        except Exception as e:
            return jsonify({'error': str(e)}), 500
        finally:
            conn.close()

    @app.route('/api/staff/<staff_id>', methods=['PUT'])
    def update_staff(staff_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute('''
                UPDATE Staff SET
                fullName = ?, email = ?, phone = ?, address = ?, designation = ?,
                department = ?, salary = ?, joiningDate = ?, locationId = ?, 
                notes = ?, updatedAt = CURRENT_TIMESTAMP
                WHERE id = ?
            ''', (data.get('fullName'), data.get('email'), data.get('phone'),
                  data.get('address'), data.get('designation'), data.get('department'),
                  data.get('salary', 0), data.get('joiningDate'), data.get('locationId'),
                  data.get('notes'), staff_id))
            conn.commit()
            cursor.execute('SELECT * FROM Staff WHERE id = ?', (staff_id,))
            member = row_to_dict(cursor.fetchone())
            return jsonify({'success': True, 'staff': member})
        except Exception as e:
            return jsonify({'error': str(e)}), 500
        finally:
            conn.close()

    @app.route('/api/staff/<staff_id>', methods=['DELETE'])
    @require_permission('delete_any')
    def delete_staff(staff_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        # Soft delete
        cursor.execute('UPDATE Staff SET isActive = 0, updatedAt = CURRENT_TIMESTAMP WHERE id = ?', (staff_id,))
        conn.commit()
        conn.close()
        return jsonify({'success': True})

    # ==================== ATTENDANCE ====================
    @app.route('/api/attendance', methods=['GET'])
    def get_attendance():
        try:
            date_str = request.args.get('date', datetime.now().strftime('%Y-%m-%d'))
            conn = get_db_connection()
            cursor = conn.cursor()
            
            # Get all active staff
            cursor.execute('SELECT id, fullName FROM Staff WHERE isActive = 1 ORDER BY fullName')
            staff_list = rows_to_list(cursor.fetchall())
            
            # Get attendance for the date
            cursor.execute('''
                SELECT a.*, s.fullName 
                FROM Attendance a
                JOIN Staff s ON a.staffId = s.id
                WHERE a.date = ?
            ''', (date_str,))
            attendance_records = rows_to_list(cursor.fetchall())
            conn.close()
            
            # Merge staff with attendance (if exists)
            attendance_map = {r['staffId']: r for r in attendance_records}
            result = []
            for s in staff_list:
                if s['id'] in attendance_map:
                    result.append(attendance_map[s['id']])
                else:
                    result.append({
                        'staffId': s['id'],
                        'fullName': s['fullName'],
                        'date': date_str,
                        'status': None,
                        'clockIn': '',
                        'clockOut': '',
                        'notes': ''
                    })
                
            return jsonify(result)
        except Exception as e:
            print(f"Error in get_attendance: {e}")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/attendance', methods=['POST'])
    def save_attendance():
        data = request.get_json() # Array of attendance records
        if not isinstance(data, list):
            return jsonify({'error': 'Expected array of records'}), 400
            
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            for record in data:
                staff_id = record.get('staffId')
                date_str = record.get('date')
                status = record.get('status')
                
                if not staff_id or not date_str or not status:
                    continue
                
                # Use INSERT OR REPLACE for UPSERT behavior
                cursor.execute('''
                    INSERT INTO Attendance (id, staffId, date, status, clockIn, clockOut, notes, updatedAt)
                    VALUES (
                        COALESCE((SELECT id FROM Attendance WHERE staffId = ? AND date = ?), ?),
                        ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP
                    )
                    ON CONFLICT(staffId, date) DO UPDATE SET
                        status = excluded.status,
                        clockIn = excluded.clockIn,
                        clockOut = excluded.clockOut,
                        notes = excluded.notes,
                        updatedAt = CURRENT_TIMESTAMP
                ''', (staff_id, date_str, str(uuid.uuid4()), 
                      staff_id, date_str, status, record.get('clockIn', ''), 
                      record.get('clockOut', ''), record.get('notes', '')))
            
            conn.commit()
            return jsonify({'success': True})
        except Exception as e:
            conn.rollback()
            print(f"Error saving attendance: {e}")
            return jsonify({'error': str(e)}), 500
        finally:
            conn.close()

    @app.route('/api/staff/<staff_id>/attendance', methods=['GET'])
    def get_staff_attendance_history(staff_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM Attendance 
            WHERE staffId = ? 
            ORDER BY date DESC 
            LIMIT 30
        ''', (staff_id,))
        history = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(history)

    # ==================== VENDORS ====================
    @app.route('/api/vendors', methods=['GET'])
    def get_vendors():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Vendors ORDER BY name')
        vendors = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(vendors)

    @app.route('/api/vendors', methods=['POST'])
    def create_vendor():
        data = request.get_json()
        vendor_id = str(uuid.uuid4())
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO Vendors (id, name, contactPerson, email, phone, address, category)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (vendor_id, data.get('name'), data.get('contactPerson'),
              data.get('email'), data.get('phone'), data.get('address'),
              data.get('category')))
        conn.commit()
        cursor.execute('SELECT * FROM Vendors WHERE id = ?', (vendor_id,))
        vendor = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'vendor': vendor})

    @app.route('/api/vendors/<vendor_id>', methods=['PUT'])
    def update_vendor(vendor_id):
        data = request.get_json()
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Vendors SET
            name = ?, contactPerson = ?, email = ?, phone = ?,
            address = ?, category = ?, updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('contactPerson'), data.get('email'),
              data.get('phone'), data.get('address'), data.get('category'),
              vendor_id))
        conn.commit()
        cursor.execute('SELECT * FROM Vendors WHERE id = ?', (vendor_id,))
        vendor = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'vendor': vendor})

    @app.route('/api/vendors/<vendor_id>', methods=['DELETE'])
    @require_permission('delete_any')
    def delete_vendor(vendor_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM Vendors WHERE id = ?', (vendor_id,))
        conn.commit()
        conn.close()
        return jsonify({'success': True})

    # ==================== NEW EXPENSES ====================
    @app.route('/api/expenses', methods=['GET'])
    def get_expenses():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT e.*, v.name as vendorName
            FROM Expenses e
            LEFT JOIN Vendors v ON e.vendorId = v.id
            ORDER BY e.expenseDate DESC
        ''')
        expenses = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(expenses)

    @app.route('/api/expenses', methods=['POST'])
    def create_expense():
        data = request.get_json()
        expense_id = str(uuid.uuid4())
        expense_no = f"EXP-{int(time.time())}"
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        try:
            amount = float(data.get('amount', 0))
            total_amount = amount

            cursor.execute('''
                INSERT INTO Expenses 
                (id, expenseNo, category, vendorId, description, amount, totalAmount, 
                 expenseDate, paymentMethod, referenceNo, status, locationId, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (expense_id, expense_no, data.get('category'), data.get('vendorId'),
                  data.get('description'), amount, total_amount,
                  data.get('expenseDate', datetime.now().isoformat()),
                  data.get('paymentMethod', 'Cash'), data.get('referenceNo'),
                  data.get('status', 'Paid'), data.get('locationId'), data.get('notes')))
            
            conn.commit()
            cursor.execute('''
                SELECT e.*, v.name as vendorName
                FROM Expenses e
                LEFT JOIN Vendors v ON e.vendorId = v.id
                WHERE e.id = ?
            ''', (expense_id,))
            expense = row_to_dict(cursor.fetchone())
            return jsonify({'success': True, 'expense': expense})
        except Exception as e:
            conn.rollback()
            print(f"Error creating expense: {e}")
            return jsonify({'error': str(e)}), 500
        finally:
            conn.close()

    @app.route('/api/expenses/<expense_id>', methods=['DELETE'])
    @require_permission('delete_any')
    def delete_expense(expense_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM Expenses WHERE id = ?', (expense_id,))
        conn.commit()
        conn.close()
        return jsonify({'success': True})

    @app.route('/api/reports/expense-summary', methods=['GET'])
    def get_expense_summary():
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Summary by category
        cursor.execute('''
            SELECT category, SUM(totalAmount) as total, COUNT(*) as count
            FROM Expenses
            GROUP BY category
        ''')
        by_category = rows_to_list(cursor.fetchall())
        
        # Summary by payment method
        cursor.execute('''
            SELECT paymentMethod, SUM(totalAmount) as total
            FROM Expenses
            GROUP BY paymentMethod
        ''')
        by_method = rows_to_list(cursor.fetchall())
        
        # Monthly trend (last 6 months)
        cursor.execute('''
            SELECT strftime('%Y-%m', expenseDate) as month, SUM(totalAmount) as total
            FROM Expenses
            WHERE expenseDate > date('now', '-6 months')
            GROUP BY month
            ORDER BY month ASC
        ''')
        trend = rows_to_list(cursor.fetchall())
        
        conn.close()
        return jsonify({
            'byCategory': by_category,
            'byMethod': by_method,
            'trend': trend
        })

    # ==================== REPORTS ====================
    @app.route('/api/reports/advanced-dashboard', methods=['GET'])
    def get_advanced_dashboard():
        conn = get_db_connection()
        cursor = conn.cursor()
        thirty_days_ago = (datetime.now() - timedelta(days=30)).isoformat()

        # Revenue by location
        cursor.execute('''
            SELECT l.name, COALESCE(SUM(i.total), 0) as revenue
            FROM Locations l
            LEFT JOIN Invoices i ON l.id = i.locationId AND i.invoiceDate > ?
            GROUP BY l.id
        ''', (thirty_days_ago,))
        revenue_by_location = {row['name']: float(row['revenue']) for row in cursor.fetchall()}

        # Top customers
        cursor.execute('''
            SELECT name, loyaltyPoints, totalSpent
            FROM Customers
            ORDER BY totalSpent DESC
            LIMIT 10
        ''')
        top_customers = rows_to_list(cursor.fetchall())

        # Loyalty stats
        cursor.execute('''
            SELECT COUNT(*) as totalPoints
            FROM (SELECT loyaltyPoints FROM Customers WHERE loyaltyPoints > 0)
        ''')
        loyalty_stats = row_to_dict(cursor.fetchone())

        # Pending returns
        cursor.execute('SELECT COUNT(*) as count FROM Returns WHERE status = "Pending"')
        pending_returns = cursor.fetchone()['count']

        # Purchase order stats
        cursor.execute('SELECT COUNT(*) as count FROM PurchaseOrders WHERE status = "Pending"')
        pending_pos = cursor.fetchone()['count']

        # Subscription revenue
        cursor.execute('SELECT SUM(amount) as revenue FROM Subscriptions WHERE status = "Active"')
        row = cursor.fetchone()
        subscription_revenue = float(row['revenue'] or 0)

        # Expense summary (new schema)
        cursor.execute('''
            SELECT category, SUM(totalAmount) as total
            FROM Expenses
            WHERE expenseDate > ?
            GROUP BY category
        ''', (thirty_days_ago,))
        expenses_by_category = {row['category']: float(row['total']) for row in cursor.fetchall()}

        conn.close()
        return jsonify({
            'revenueByLocation': revenue_by_location,
            'topCustomers': top_customers,
            'loyaltyStats': loyalty_stats,
            'pendingReturns': pending_returns,
            'pendingPOs': pending_pos,
            'subscriptionRevenue': round(subscription_revenue, 2),
            'expensesByCategory': expenses_by_category,
            'timestamp': datetime.now().isoformat()
        })

    @app.route('/api/dashboard/stats', methods=['GET'])
    def get_dashboard_stats():
        """Get quick dashboard statistics"""
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Total revenue
        cursor.execute('SELECT COALESCE(SUM(total), 0) as revenue FROM Invoices')
        revenue = cursor.fetchone()['revenue']
        
        # Total customers
        cursor.execute('SELECT COUNT(*) as count FROM Customers')
        customers = cursor.fetchone()['count']
        
        # Total products
        cursor.execute('SELECT COUNT(*) as count FROM Products')
        products = cursor.fetchone()['count']
        
        # Pending invoices
        cursor.execute("SELECT COUNT(*) as count FROM Invoices WHERE status='Draft'")
        pending_invoices = cursor.fetchone()['count']
        
        # Loyalty points issued
        cursor.execute('SELECT COALESCE(SUM(loyaltyPoints), 0) as total FROM Customers')
        loyalty_points = cursor.fetchone()['total']
        
        # Active subscriptions
        cursor.execute("SELECT COUNT(*) as count FROM Subscriptions WHERE status='Active'")
        active_subscriptions = cursor.fetchone()['count']
        
        # Pending returns
        cursor.execute("SELECT COUNT(*) as count FROM Returns WHERE status='Pending'")
        pending_returns = cursor.fetchone()['count']
        
        # Pending purchase orders
        cursor.execute("SELECT COUNT(*) as count FROM PurchaseOrders WHERE status IN ('Draft', 'Submitted')")
        pending_pos = cursor.fetchone()['count']
        
        conn.close()
        
        return jsonify({
            'totalRevenue': float(revenue),
            'totalCustomers': customers,
            'totalProducts': products,
            'pendingInvoices': pending_invoices,
            'loyaltyPoints': loyalty_points,
            'activeSubscriptions': active_subscriptions,
            'pendingReturns': pending_returns,
            'pendingPOs': pending_pos,
            'timestamp': datetime.now().isoformat()
        })

    @app.route('/api/reports/dashboard', methods=['GET'])
    def get_dashboard_report():
        """Get dashboard metrics"""
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Total sales today
        today = datetime.now().date().isoformat()
        cursor.execute('''
            SELECT COALESCE(SUM(total), 0) as sales 
            FROM Invoices 
            WHERE DATE(invoiceDate) = ?
        ''', (today,))
        sales_today = float(cursor.fetchone()['sales'] or 0)
        
        # Total invoices today
        cursor.execute('''
            SELECT COUNT(*) as count FROM Invoices 
            WHERE DATE(invoiceDate) = ?
        ''', (today,))
        invoices_today = cursor.fetchone()['count']
        
        # Total customers today (new)
        cursor.execute('''
            SELECT COUNT(*) as count FROM Customers 
            WHERE DATE(createdAt) = ?
        ''', (today,))
        new_customers = cursor.fetchone()['count']
        
        conn.close()
        
        return jsonify({
            'salesToday': sales_today,
            'invoicesToday': invoices_today,
            'newCustomersToday': new_customers,
            'date': today,
            'timestamp': datetime.now().isoformat()
        })

    @app.route('/api/reports/sales', methods=['GET'])
    def get_sales_report():
        """Get sales analytics"""
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Total revenue
        cursor.execute('SELECT COALESCE(SUM(total), 0) as revenue FROM Invoices')
        total_revenue = float(cursor.fetchone()['revenue'] or 0)
        
        # Revenue by status
        cursor.execute('''
            SELECT status, COALESCE(SUM(total), 0) as revenue
            FROM Invoices
            GROUP BY status
        ''')
        revenue_by_status = {row['status']: float(row['revenue']) for row in cursor.fetchall()}
        
        # Revenue by month
        cursor.execute('''
            SELECT strftime('%Y-%m', invoiceDate) as month, COALESCE(SUM(total), 0) as revenue
            FROM Invoices
            GROUP BY strftime('%Y-%m', invoiceDate)
            ORDER BY month DESC
            LIMIT 12
        ''')
        revenue_by_month = {row['month']: float(row['revenue']) for row in cursor.fetchall()}
        
        # Top products
        cursor.execute('''
            SELECT p.name, SUM(ii.quantity) as quantity, SUM(ii.quantity * ii.price) as revenue
            FROM InvoiceItems ii
            JOIN Products p ON ii.productId = p.id
            GROUP BY p.id
            ORDER BY revenue DESC
            LIMIT 10
        ''')
        top_products = rows_to_list(cursor.fetchall())
        
        conn.close()
        
        return jsonify({
            'totalRevenue': total_revenue,
            'revenueByStatus': revenue_by_status,
            'revenueByMonth': revenue_by_month,
            'topProducts': top_products,
            'timestamp': datetime.now().isoformat()
        })

    @app.route('/api/reports/inventory', methods=['GET'])
    def get_inventory_report():
        """Get inventory analytics"""
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Total inventory value
        cursor.execute('SELECT COALESCE(SUM(stock * price), 0) as value FROM Products')
        inventory_value = float(cursor.fetchone()['value'] or 0)
        
        # Total items in stock
        cursor.execute('SELECT COALESCE(SUM(stock), 0) as total FROM Products')
        total_items = cursor.fetchone()['total'] or 0
        
        # Low stock products (below minimum)
        cursor.execute('''
            SELECT id, name, stock, minStock, price, category
            FROM Products
            WHERE stock < minStock
            ORDER BY stock ASC
        ''')
        low_stock = rows_to_list(cursor.fetchall())
        
        # Products by category
        cursor.execute('''
            SELECT category, COUNT(*) as count, COALESCE(SUM(stock), 0) as stock
            FROM Products
            GROUP BY category
            ORDER BY count DESC
        ''')
        by_category = rows_to_list(cursor.fetchall())
        
        # Inventory movements (last 30 days)
        thirty_days_ago = (datetime.now() - timedelta(days=30)).isoformat()
        cursor.execute('''
            SELECT type, COALESCE(SUM(quantity), 0) as quantity
            FROM StockMovements
            WHERE createdAt > ?
            GROUP BY type
        ''', (thirty_days_ago,))
        movements = {row['type']: row['quantity'] for row in cursor.fetchall()}
        
        conn.close()
        
        return jsonify({
            'inventoryValue': inventory_value,
            'totalItems': total_items,
            'lowStockProducts': low_stock,
            'productsByCategory': by_category,
            'recentMovements': movements,
            'timestamp': datetime.now().isoformat()
        })


    @app.route('/api/health', methods=['GET'])
    def health_check():
        return jsonify({'status': 'ok', 'message': 'Prakash Advanced Invoice System'})

    @app.after_request
    def set_security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['X-XSS-Protection'] = '1; mode=block'
        response.headers['Referrer-Policy'] = 'no-referrer-when-downgrade'
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        return response

    @app.errorhandler(404)
    def not_found(error=None):
        return jsonify({'success': False, 'error': 'Resource not found'}), 404

    @app.errorhandler(500)
    def internal_error(error=None):
        return jsonify({'success': False, 'error': 'Internal server error'}), 500

    # ==================== DATABASE RESET ====================
    @app.route('/api/reset-database', methods=['POST'])
    def reset_database():
        """Reset the entire database - Admin only. Requires admin password verification."""
        try:
            data = request.get_json()
            admin_password = data.get('adminPassword', '')
            
            # Get the current user's role from headers
            role = request.headers.get('X-User-Role', '').strip().lower()
            if not role:
                role = request.args.get('role', '').strip().lower()
            
            # Only admin can reset database
            if role != 'admin':
                return jsonify({'success': False, 'error': 'Only administrators can reset the database'}), 403
            
            # Verify admin password
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id FROM Users 
                WHERE roleId IN (SELECT id FROM UserRoles WHERE name = 'admin')
                AND password = ?
                LIMIT 1
            ''', (admin_password,))
            
            admin_user = cursor.fetchone()
            conn.close()
            
            if not admin_user:
                return jsonify({'success': False, 'error': 'Invalid admin password'}), 401
            
            # Password verified - now reset the database
            db_path = get_db_path()
            
            # Delete the database file to reset it completely
            if os.path.exists(db_path):
                os.remove(db_path)
            
            # Reinitialize the database with default data
            init_database()
            
            return jsonify({
                'success': True, 
                'message': 'Database has been reset successfully',
                'defaultUsername': 'admin',
                'defaultPassword': 'admin123'
            })
        except Exception as e:
            print(f"Error resetting database: {e}")
            return jsonify({'success': False, 'error': f'Failed to reset database: {str(e)}'}), 500

    @app.route('/<path:path>')
    def catch_all(path):
        # Serve other static files from project root if they exist
        file_path = os.path.join(BASE_DIR, path)
        if os.path.exists(file_path) and os.path.isfile(file_path):
            return send_file(file_path)

        return jsonify({'error': 'Not found'}), 404

    return app


def run_server():
    """Start unified Flask backend and frontend server."""
    app = create_app()
    app.run(debug=False, host='0.0.0.0', port=ACTUAL_PORT, use_reloader=False)


def main():
    """Main entry point for the application"""
    print("STARTING: Prakash Advanced Invoice System...")
    print("   Installing dependencies if needed...")

    # Find available port
    global ACTUAL_PORT
    ACTUAL_PORT = find_available_port(APP_PORT, 10)
    if not ACTUAL_PORT:
        print(f"ERROR: Cannot find available port starting from {APP_PORT}")
        sys.exit(1)

    # Open browser
    print(f"\nSystem ready! Opening browser...\n")
    time.sleep(1)
    try:
        webbrowser.open(f'http://localhost:{ACTUAL_PORT}')
    except:
        print(f"   Open http://localhost:{ACTUAL_PORT} in your browser")

    print(f"Access the system at: http://localhost:{ACTUAL_PORT}")
    print(f"Database location: {DATABASE_FILE}")
    print("\n✨ ADVANCED FEATURES ENABLED:")
    # ... (the rest of the features)
    print("   ✅ Discounts & Promotional Pricing")
    print("   ✅ Customer Loyalty & Rewards Program")
    print("   ✅ Barcode Scanning")
    print("   ✅ Multi-location/Branch Support")
    print("   ✅ User Roles & Permissions")
    print("   ✅ Recurring/Subscription Billing")
    print("   ✅ Expense & Budget Tracking")
    print("   ✅ Advanced Purchase Orders")
    print("   ✅ Returns & Refunds Management")
    print("   ✅ Advanced Analytics & Reporting")

    print("\nAvailable modules:")
    print("   Dashboard | POS | Products | Inventory | Suppliers")
    print("   Invoices | Payments | Customers | Reports | Settings")
    print("   Locations | Users | Promotions | Loyalty | Subscriptions")
    print("   Expenses | PurchaseOrders | Returns | Analytics")
    print("\nPress Ctrl+C to stop the server")

    # Start server
    run_server()


if __name__ == "__main__":
    main()
