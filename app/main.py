"""
Prakash Invoice System - Advanced POS & Billing System
Complete business management suite with 10 advanced features
Includes: Discounts, Loyalty, Barcode, Multi-location, User Roles, Subscriptions, 
Expenses, Purchase Orders, Returns, Advanced Analytics
Requires: Python 3.x, Flask, SQLite3
Install: pip install -r requirements.txt
"""

import os
import re
import sys
import io
import webbrowser
import http.server
import threading
import socketserver
import time
import sqlite3
import json
from datetime import date, datetime, timedelta
import uuid

from flask import current_app, g, render_template
from werkzeug.security import generate_password_hash

try:
    from .database import (
        get_db_connection as get_db_from_module,
        get_db_path,
        get_project_root,
        get_static_dir,
        get_templates_dir,
        init_database,
        reset_database as reset_all_data,
    )
    from . import accounts, backup, catalog, purchases, sales, updater
    from .errors import BusinessError
    from .security import check_new_password, init_security, password_matches, public_user, set_password
    from .version import VERSION
except ImportError:
    from database import (
        get_db_connection as get_db_from_module,
        get_db_path,
        get_project_root,
        get_static_dir,
        get_templates_dir,
        init_database,
        reset_database as reset_all_data,
    )
    import accounts
    import backup
    import catalog
    import purchases
    import sales
    import updater
    from errors import BusinessError
    from security import check_new_password, init_security, password_matches, public_user, set_password
    from version import VERSION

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
# Only this computer by default. Set PBS_HOST=0.0.0.0 to allow other devices on the network.
APP_HOST = os.environ.get('PBS_HOST', '127.0.0.1')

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
    'khata': '/khata',
    'returns': '/returns',
    'purchases': '/purchases',
    'daybook': '/daybook',
}

GSTIN_PATTERN = re.compile(r'\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]')
LOGO_PATTERN = re.compile(r'data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+=*')
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_LOGO_LENGTH = 2_800_000  # a 2 MB image in base64


def find_available_port(start_port=5000, max_attempts=10):
    """Find an available port starting from start_port"""
    import socket
    for port in range(start_port, start_port + max_attempts):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if os.name != 'nt':  # on Windows this would accept a port another program is using
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((APP_HOST, port))
            sock.close()
            return port
        except OSError:
            continue
    return None


def local_address():
    """This computer's address on the local network."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(('10.255.255.255', 1))  # picks the network card, sends nothing
            return sock.getsockname()[0]
        except OSError:
            return '127.0.0.1'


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
    from flask import Flask, request, jsonify, send_file

    # Initialize database
    init_database()

    app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR, static_url_path="/static")
    init_security(app)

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

    @app.route("/khata")
    def khata_page():
        return render_frontend('khata')

    @app.route("/returns")
    def returns_page():
        return render_frontend('returns')

    @app.route("/purchases")
    def purchases_page():
        return render_frontend('purchases')

    @app.route("/daybook")
    def daybook_page():
        return render_frontend('daybook')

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
        logo = data.get('logo') or ''
        if logo and (not LOGO_PATTERN.fullmatch(logo) or len(logo) > MAX_LOGO_LENGTH):
            raise BusinessError('Logo must be a PNG, JPG, GIF or WebP image under 2 MB')
        if data.get('shopType', 'general') not in ('general', 'medical'):
            raise BusinessError('Unknown shop type')
        if data.get('printSize', 'A4') not in ('A4', '80', '58'):
            raise BusinessError('Unknown print size')
        gst_number = (data.get('gstNumber') or '').strip().upper()
        if data.get('gstMode', 'off') not in ('off', 'item'):
            raise BusinessError('Unknown GST setting')
        if data.get('gstMode') == 'item' and not GSTIN_PATTERN.fullmatch(gst_number):
            raise BusinessError('Enter your 15-character GST number to make GST bills')
        tax_rate = float(sales.number(data.get('taxRate') or 0, 'Tax rate', maximum=100))
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE Settings SET
            businessName = ?, businessEmail = ?, businessPhone = ?,
            businessAddress = ?, invoicePrefix = ?, currency = ?, logo = ?,
            taxRate = ?, taxName = ?, gstNumber = ?,
            gstMode = COALESCE(?, gstMode), printSize = COALESCE(?, printSize),
            shopType = COALESCE(?, shopType), drugLicenseNo = COALESCE(?, drugLicenseNo),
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
            logo,
            tax_rate,
            data.get('taxName', 'Tax'),
            gst_number,
            data.get('gstMode'),
            data.get('printSize'),
            data.get('shopType'),
            data.get('drugLicenseNo'),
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
        users = [public_user(row) for row in cursor.fetchall()]
        conn.close()
        return jsonify(users)

    def require_other_admin(cursor, user_id):
        """Refuse a change that would leave the system without an admin."""
        cursor.execute('''
            SELECT u.id FROM Users u JOIN UserRoles r ON u.roleId = r.id
            WHERE r.name = 'admin' AND u.isActive = 1
        ''')
        if [row['id'] for row in cursor.fetchall()] == [user_id]:
            raise BusinessError('This is the only admin. Make another user admin first.')

    @app.route('/api/users', methods=['POST'])
    def create_user():
        data = request.get_json()
        username = (data.get('username') or '').strip()
        password = data.get('password')

        if not username:
            raise BusinessError('Username is required')
        check_new_password(password)

        conn = get_db_connection()
        cursor = conn.cursor()

        if not cursor.execute('SELECT 1 FROM UserRoles WHERE id = ?', (data.get('roleId'),)).fetchone():
            conn.close()
            raise BusinessError('Select a role')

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
        user = public_user(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'user': user})

    @app.route('/api/users/<user_id>', methods=['PUT'])
    def update_user(user_id):
        data = request.get_json()
        username = (data.get('username') or '').strip()
        if not username:
            raise BusinessError('Username is required')
        with sales.transaction() as cursor:
            role = cursor.execute('SELECT name FROM UserRoles WHERE id = ?', (data.get('roleId'),)).fetchone()
            if not role:
                raise BusinessError('Select a role')
            if role['name'] != 'admin':
                require_other_admin(cursor, user_id)
            if cursor.execute('SELECT 1 FROM Users WHERE username = ? AND id != ?', (username, user_id)).fetchone():
                raise BusinessError('Username already exists', 409)
            cursor.execute('''
                UPDATE Users SET
                username = ?, fullName = ?, email = ?, roleId = ?,
                locationId = COALESCE(?, locationId), updatedAt = CURRENT_TIMESTAMP
                WHERE id = ? AND isActive = 1
            ''', (username, data.get('fullName'), data.get('email'),
                  data.get('roleId'), data.get('locationId'), user_id))
            if not cursor.rowcount:
                raise BusinessError('User not found', 404)
            cursor.execute('''
                SELECT u.*, ur.name as roleName
                FROM Users u
                LEFT JOIN UserRoles ur ON u.roleId = ur.id
                WHERE u.id = ?
            ''', (user_id,))
            user = public_user(cursor.fetchone())
        return jsonify({'success': True, 'user': user})

    @app.route('/api/users/<user_id>', methods=['DELETE'])
    def delete_user(user_id):
        if user_id == g.user['id']:
            raise BusinessError('You cannot delete your own account')
        with sales.transaction() as cursor:
            require_other_admin(cursor, user_id)
            # Soft delete by setting isActive to 0
            cursor.execute('UPDATE Users SET isActive = 0, updatedAt = CURRENT_TIMESTAMP WHERE id = ?', (user_id,))
        return jsonify({'success': True})

    @app.route('/api/users/<user_id>/change-password', methods=['POST'])
    def change_user_password(user_id):
        new_password = request.get_json().get('newPassword')
        check_new_password(new_password)
        hashed = set_password(user_id, new_password)
        if user_id == g.user['id']:
            # Changing the password ends old sessions; keep this one logged in
            current_app.extensions['pbs_start_session'](user_id, hashed)
        return jsonify({'success': True})

    # ==================== CUSTOMERS ====================
    @app.route('/api/customers', methods=['GET'])
    def get_customers():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM Customers WHERE isActive = 1 ORDER BY name')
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
            INSERT INTO Customers (id, name, email, phone, city, address, loyaltyTier, gstin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (customer_id, data.get('name'), data.get('email'), data.get('phone'),
              data.get('city'), data.get('address'), 'Bronze', data.get('gstin')))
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
            loyaltyTier = COALESCE(?, loyaltyTier), gstin = COALESCE(?, gstin), updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('email'), data.get('phone'),
              data.get('city'), data.get('address'), data.get('loyaltyTier'), data.get('gstin'), customer_id))
        conn.commit()
        cursor.execute('SELECT * FROM Customers WHERE id = ?', (customer_id,))
        customer = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'customer': customer})

    @app.route('/api/customers/<customer_id>', methods=['DELETE'])
    def delete_customer(customer_id):
        with sales.transaction() as cursor:
            sales.delete_record(cursor, 'Customers', customer_id)
        return jsonify({'success': True})

    # ==================== PRODUCTS ====================
    @app.route('/api/products', methods=['GET'])
    def get_products():
        conn = get_db_connection()
        cursor = conn.cursor()
        # sellable leaves out expired batches
        cursor.execute('''
            SELECT p.*, ROUND(p.stock - COALESCE(b.expired, 0), 3) as sellable, b.nearestExpiry
            FROM Products p LEFT JOIN (
                SELECT productId, MIN(expiryDate) as nearestExpiry,
                       SUM(CASE WHEN expiryDate < ? THEN quantity ELSE 0 END) as expired
                FROM ProductBatches WHERE quantity > 0 GROUP BY productId
            ) b ON b.productId = p.id
            WHERE p.isActive = 1 ORDER BY p.name
        ''', (date.today().isoformat(),))
        products = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(products)

    def product_response(cursor, product_id):
        product = row_to_dict(cursor.execute('SELECT * FROM Products WHERE id = ?', (product_id,)).fetchone())
        return {'success': True, 'product': product}

    @app.route('/api/products', methods=['POST'])
    def create_product():
        with sales.transaction() as cursor:
            result = product_response(cursor, catalog.create_product(cursor, request.get_json()))
        return jsonify(result)

    @app.route('/api/products/import', methods=['POST'])
    def import_products():
        """Excel or CSV file. With preview=1 nothing is saved."""
        file = request.files.get('file')
        if not file:
            raise BusinessError('Choose a file')
        content = file.read(MAX_IMPORT_BYTES + 1)
        if len(content) > MAX_IMPORT_BYTES:
            raise BusinessError('The file can be at most 5 MB')
        with sales.transaction() as cursor:
            result = catalog.import_products(cursor, file.filename or '', content, request.form.get('preview') == '1')
        return jsonify({'success': True, **result})

    @app.route('/api/products/<product_id>', methods=['PUT'])
    def update_product(product_id):
        with sales.transaction() as cursor:
            catalog.update_product(cursor, product_id, request.get_json())
            result = product_response(cursor, product_id)
        return jsonify(result)

    @app.route('/api/products/<product_id>', methods=['DELETE'])
    def delete_product(product_id):
        with sales.transaction() as cursor:
            sales.delete_record(cursor, 'Products', product_id)
        return jsonify({'success': True})

    @app.route('/api/batches', methods=['GET'])
    def get_batches():
        """Batches in stock, the one that expires first on top."""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT b.*, p.name as productName, p.unit, p.rack
            FROM ProductBatches b JOIN Products p ON b.productId = p.id
            WHERE b.quantity > 0 AND p.isActive = 1
            ORDER BY b.expiryDate IS NULL, b.expiryDate, p.name
        ''')
        batches = rows_to_list(cursor.fetchall())
        conn.close()
        return jsonify(batches)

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
            # On a label the picture is stretched, so it has no text in it
            options = {'write_text': False, 'module_width': 0.35} if request.args.get('plain') else None
            barcode_instance.write(buffer, options)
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
        cursor.execute('SELECT * FROM Products WHERE barcode = ? AND isActive = 1', (barcode,))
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
        cursor.execute('SELECT * FROM Suppliers WHERE isActive = 1 ORDER BY name')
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
            INSERT INTO Suppliers (id, name, contactPerson, email, phone, city, gstin)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (supplier_id, data.get('name'), data.get('contactPerson'), 
              data.get('email'), data.get('phone'), data.get('city'), data.get('gstin')))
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
            gstin = COALESCE(?, gstin), updatedAt = CURRENT_TIMESTAMP
            WHERE id = ?
        ''', (data.get('name'), data.get('contactPerson'), data.get('email'),
              data.get('phone'), data.get('city'), data.get('gstin'), supplier_id))
        conn.commit()
        cursor.execute('SELECT * FROM Suppliers WHERE id = ?', (supplier_id,))
        supplier = row_to_dict(cursor.fetchone())
        conn.close()
        return jsonify({'success': True, 'supplier': supplier})

    @app.route('/api/suppliers/<supplier_id>', methods=['DELETE'])
    def delete_supplier(supplier_id):
        with sales.transaction() as cursor:
            sales.delete_record(cursor, 'Suppliers', supplier_id)
        return jsonify({'success': True})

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
        with sales.transaction() as cursor:
            payment_id, status = sales.record_payment(cursor, request.get_json())
            payment = row_to_dict(cursor.execute('SELECT * FROM Payments WHERE id = ?', (payment_id,)).fetchone())
        return jsonify({'success': True, 'payment': payment, 'invoiceStatus': status})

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
        with sales.transaction() as cursor:
            movement_id = sales.add_movement(cursor, request.get_json())
            movement = row_to_dict(cursor.execute('SELECT * FROM StockMovements WHERE id = ?', (movement_id,)).fetchone())
        return jsonify({'success': True, 'stockMovement': movement})

    @app.route('/api/stock-movements/<movement_id>', methods=['PUT'])
    def update_stock_movement(movement_id):
        with sales.transaction() as cursor:
            sales.edit_movement(cursor, movement_id, request.get_json())
            movement = row_to_dict(cursor.execute('SELECT * FROM StockMovements WHERE id = ?', (movement_id,)).fetchone())
        return jsonify({'success': True, 'stockMovement': movement})

    @app.route('/api/stock-movements/<movement_id>', methods=['DELETE'])
    def delete_stock_movement(movement_id):
        with sales.transaction() as cursor:
            sales.delete_movement(cursor, movement_id)
        return jsonify({'success': True})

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
        if not isinstance(data.get('points'), int) or data['points'] <= 0:
            raise BusinessError('Points must be a whole number above 0')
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
    def fetch_invoices(cursor, invoice_id=None):
        """Invoices with their items and customer name, newest first."""
        where, params = ('WHERE i.id = ?', (invoice_id,)) if invoice_id else ('', ())
        cursor.execute(f'''
            SELECT i.*, c.name as customerName,
                   COALESCE((SELECT SUM(amount) FROM Payments WHERE invoiceId = i.id), 0) as paidAmount
            FROM Invoices i
            LEFT JOIN Customers c ON i.customerId = c.id
            {where}
            ORDER BY i.createdAt DESC, i.rowid DESC
        ''', params)
        invoices = rows_to_list(cursor.fetchall())
        by_id = {invoice['id']: invoice for invoice in invoices}
        for invoice in invoices:
            invoice['items'] = []
            net = invoice['total'] - (invoice['returnedAmount'] or 0)
            settled = invoice['status'] in ('Paid', 'Returned')
            invoice['paidAmount'] = round(net if settled else invoice['paidAmount'], 2)
            invoice['dueAmount'] = round(net - invoice['paidAmount'], 2)
        cursor.execute(f'''
            SELECT ii.id, ii.invoiceId, ii.productId, ii.description, ii.quantity, ii.price, ii.cost,
                   ii.batchNo, ii.expiryDate, ii.returnedQty, ii.restockedQty, ii.packSize, ii.looseUnit,
                   ii.listPrice, ii.offer, ii.mrp, ii.hsn, ii.gstRate, ii.taxable, ii.gstAmount
            FROM InvoiceItems ii {where.replace('i.id', 'ii.invoiceId')}
            ORDER BY ii.id
        ''', params)
        for item in rows_to_list(cursor.fetchall()):
            by_id[item.pop('invoiceId')]['items'].append(item)
        return invoices

    @app.route('/api/invoices', methods=['GET'])
    def get_invoices():
        conn = get_db_connection()
        try:
            return jsonify(fetch_invoices(conn.cursor()))
        finally:
            conn.close()

    @app.route('/api/dashboard/monthly', methods=['GET'])
    def get_monthly_revenue():
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                SELECT strftime('%m', invoiceDate) as month, SUM(total - COALESCE(returnedAmount, 0)) as revenue
                FROM Invoices
                WHERE status = 'Paid' AND kind = 'sale' AND strftime('%Y', invoiceDate) = strftime('%Y', 'now')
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
        with sales.transaction() as cursor:
            invoice_id = sales.create_sale(cursor, request.get_json())
            invoice = fetch_invoices(cursor, invoice_id)[0]
        return jsonify({'success': True, 'invoice': invoice})

    # ==================== POS SALE ====================
    @app.route('/api/pos/sale', methods=['POST'])
    def complete_pos_sale():
        with sales.transaction() as cursor:
            invoice_id = sales.create_sale(cursor, request.get_json(), pos=True)
            invoice = fetch_invoices(cursor, invoice_id)[0]
        return jsonify(invoice)

    # ==================== PURCHASES AND SUPPLIER DUES ====================
    def read(function, *args):
        """Answer with the result of a read-only function."""
        conn = get_db_connection()
        try:
            return jsonify(function(conn.cursor(), *args))
        finally:
            conn.close()

    @app.route('/api/purchases', methods=['GET'])
    def get_purchases():
        return read(purchases.list_purchases)

    @app.route('/api/purchases', methods=['POST'])
    def create_purchase():
        with sales.transaction() as cursor:
            purchases.create_purchase(cursor, request.get_json())
        return jsonify({'success': True})

    @app.route('/api/purchases/<purchase_id>', methods=['DELETE'])
    def delete_purchase(purchase_id):
        with sales.transaction() as cursor:
            purchases.delete_purchase(cursor, purchase_id)
        return jsonify({'success': True})

    @app.route('/api/supplier-dues', methods=['GET'])
    def get_supplier_dues():
        return read(purchases.supplier_dues)

    @app.route('/api/supplier-dues/<supplier_id>', methods=['GET'])
    def get_supplier_ledger(supplier_id):
        return read(purchases.supplier_ledger, supplier_id)

    @app.route('/api/supplier-dues/<supplier_id>/payments', methods=['POST'])
    def pay_supplier(supplier_id):
        with sales.transaction() as cursor:
            purchases.pay_supplier(cursor, supplier_id, request.get_json())
        return jsonify({'success': True})

    @app.route('/api/supplier-dues/<supplier_id>/opening', methods=['POST'])
    def add_supplier_opening(supplier_id):
        with sales.transaction() as cursor:
            purchases.add_opening_due(cursor, supplier_id, request.get_json())
        return jsonify({'success': True})

    @app.route('/api/order-list', methods=['GET'])
    def get_order_list():
        return read(purchases.order_list)

    # ==================== GST, REGISTER, REFILLS AND DAY CLOSE ====================
    @app.route('/api/reports/gst', methods=['GET'])
    def get_gst_report():
        return read(accounts.gst_report, request.args.get('month'))

    @app.route('/api/reports/prescriptions', methods=['GET'])
    def get_prescription_register():
        return read(accounts.prescription_register, request.args.get('month'))

    @app.route('/api/refills', methods=['GET'])
    def get_refills():
        return read(accounts.refills)

    @app.route('/api/refills/<invoice_id>/done', methods=['POST'])
    def finish_refill(invoice_id):
        with sales.transaction() as cursor:
            accounts.finish_refill(cursor, invoice_id)
        return jsonify({'success': True})

    @app.route('/api/daybook', methods=['GET'])
    def get_daybook():
        return read(accounts.day_summary, request.args.get('day'))

    @app.route('/api/daybook', methods=['POST'])
    def close_day():
        with sales.transaction() as cursor:
            accounts.close_day(cursor, request.get_json(), g.user['fullName'] or g.user['username'])
        return jsonify({'success': True})

    @app.route('/api/daybook/history', methods=['GET'])
    def get_day_history():
        return read(accounts.day_history)

    # ==================== PHONES ON THE SHOP'S WI-FI ====================
    def network_status(cursor):
        wanted = bool(cursor.execute('SELECT lanAccess FROM Settings WHERE id = 1').fetchone()[0])
        active = APP_HOST not in ('127.0.0.1', 'localhost')
        return {'enabled': wanted, 'active': active, 'fixed': 'PBS_HOST' in os.environ,
                'address': f'http://{local_address()}:{ACTUAL_PORT}'}

    @app.route('/api/network', methods=['GET'])
    def get_network():
        return read(network_status)

    @app.route('/api/network', methods=['PUT'])
    def update_network():
        """Takes effect when the app is started again."""
        with sales.transaction() as cursor:
            cursor.execute('UPDATE Settings SET lanAccess = ? WHERE id = 1',
                           (int(bool(request.get_json().get('enabled'))),))
        return read(network_status)

    # ==================== UDHAAR KHATA ====================
    @app.route('/api/khata', methods=['GET'])
    def get_khata():
        conn = get_db_connection()
        try:
            return jsonify(sales.khata_summary(conn.cursor()))
        finally:
            conn.close()

    @app.route('/api/khata/<customer_id>', methods=['GET'])
    def get_khata_ledger(customer_id):
        conn = get_db_connection()
        try:
            return jsonify(sales.khata_ledger(conn.cursor(), customer_id))
        finally:
            conn.close()

    @app.route('/api/khata/<customer_id>/payments', methods=['POST'])
    def receive_khata_payment(customer_id):
        with sales.transaction() as cursor:
            due = sales.receive_khata_payment(cursor, customer_id, request.get_json())
        return jsonify({'success': True, 'due': float(due)})

    @app.route('/api/old-dues', methods=['POST'])
    def add_old_due():
        with sales.transaction() as cursor:
            invoice_id = sales.add_old_due(cursor, request.get_json())
        return jsonify({'success': True, 'invoiceId': invoice_id})

    # ==================== RETURNS & REFUNDS ====================
    @app.route('/api/returns', methods=['GET'])
    def get_returns():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT r.*, i.invoiceNo, c.name as customerName
            FROM Returns r JOIN Invoices i ON r.invoiceId = i.id
            LEFT JOIN Customers c ON i.customerId = c.id
            ORDER BY r.returnDate DESC, r.rowid DESC
        ''')
        returns = rows_to_list(cursor.fetchall())
        by_id = {ret['id']: ret for ret in returns}
        for ret in returns:
            ret['items'] = []
        cursor.execute('''
            SELECT ri.returnId, ri.quantity, ri.restocked, p.name, p.unit, ii.packSize, ii.looseUnit
            FROM ReturnItems ri JOIN Products p ON ri.productId = p.id
            LEFT JOIN InvoiceItems ii ON ri.invoiceItemId = ii.id
        ''')
        for item in rows_to_list(cursor.fetchall()):
            by_id[item.pop('returnId')]['items'].append(item)
        conn.close()
        return jsonify(returns)

    @app.route('/api/returns', methods=['POST'])
    def create_return():
        with sales.transaction() as cursor:
            return_id = sales.create_return(cursor, request.get_json())
            record = row_to_dict(cursor.execute('SELECT * FROM Returns WHERE id = ?', (return_id,)).fetchone())
        return jsonify({'success': True, 'return': record})

    @app.route('/api/returns/<return_id>/approve', methods=['PUT'])
    def approve_return(return_id):
        with sales.transaction() as cursor:
            sales.approve_return(cursor, return_id)
            record = row_to_dict(cursor.execute('SELECT * FROM Returns WHERE id = ?', (return_id,)).fetchone())
        return jsonify({'success': True, 'return': record})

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
        cursor.execute('SELECT * FROM Vendors WHERE isActive = 1 ORDER BY name')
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
    def delete_vendor(vendor_id):
        with sales.transaction() as cursor:
            sales.delete_record(cursor, 'Vendors', vendor_id)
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
        expense_no = f"EXP-{int(time.time())}-{expense_id[:4]}"
        amount = float(sales.positive(data.get('amount'), 'Amount'))
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        try:
            total_amount = amount

            cursor.execute('''
                INSERT INTO Expenses 
                (id, expenseNo, category, vendorId, description, amount, totalAmount, 
                 expenseDate, paymentMethod, referenceNo, status, locationId, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (expense_id, expense_no, data.get('category'), data.get('vendorId'),
                  data.get('description'), amount, total_amount,
                  data.get('expenseDate') or date.today().isoformat(),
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
            SELECT l.name, COALESCE(SUM(i.total - COALESCE(i.returnedAmount, 0)), 0) as revenue
            FROM Locations l
            LEFT JOIN Invoices i ON l.id = i.locationId AND i.invoiceDate > ? AND i.status = 'Paid' AND i.kind = 'sale'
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
        cursor.execute("SELECT COALESCE(SUM(total - COALESCE(returnedAmount, 0)), 0) as revenue FROM Invoices WHERE status = 'Paid' AND kind = 'sale'")
        revenue = cursor.fetchone()['revenue']
        
        # Total customers
        cursor.execute('SELECT COUNT(*) as count FROM Customers WHERE isActive = 1')
        customers = cursor.fetchone()['count']
        
        # Total products
        cursor.execute('SELECT COUNT(*) as count FROM Products WHERE isActive = 1')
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
            SELECT COALESCE(SUM(total - COALESCE(returnedAmount, 0)), 0) as sales 
            FROM Invoices 
            WHERE DATE(invoiceDate) = ? AND kind = 'sale'
        ''', (today,))
        sales_today = float(cursor.fetchone()['sales'] or 0)
        
        # Total invoices today
        cursor.execute('''
            SELECT COUNT(*) as count FROM Invoices 
            WHERE DATE(invoiceDate) = ? AND kind = 'sale'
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
        cursor.execute("SELECT COALESCE(SUM(total - COALESCE(returnedAmount, 0)), 0) as revenue FROM Invoices WHERE status = 'Paid' AND kind = 'sale'")
        total_revenue = float(cursor.fetchone()['revenue'] or 0)
        
        # Revenue by status
        cursor.execute('''
            SELECT status, COALESCE(SUM(total - COALESCE(returnedAmount, 0)), 0) as revenue
            FROM Invoices
            WHERE kind = 'sale'
            GROUP BY status
        ''')
        revenue_by_status = {row['status']: float(row['revenue']) for row in cursor.fetchall()}
        
        # Revenue by month
        cursor.execute('''
            SELECT strftime('%Y-%m', invoiceDate) as month, COALESCE(SUM(total - COALESCE(returnedAmount, 0)), 0) as revenue
            FROM Invoices
            WHERE status = 'Paid' AND kind = 'sale'
            GROUP BY strftime('%Y-%m', invoiceDate)
            ORDER BY month DESC
            LIMIT 12
        ''')
        revenue_by_month = {row['month']: float(row['revenue']) for row in cursor.fetchall()}
        
        # Top products
        cursor.execute('''
            SELECT p.name, SUM(ii.quantity - COALESCE(ii.returnedQty, 0)) as quantity,
                   SUM((ii.quantity - COALESCE(ii.returnedQty, 0)) * ii.price) as revenue
            FROM InvoiceItems ii
            JOIN Products p ON ii.productId = p.id
            JOIN Invoices i ON ii.invoiceId = i.id
            WHERE i.status != 'Returned'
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
        cursor.execute('SELECT COALESCE(SUM(stock * price), 0) as value FROM Products WHERE isActive = 1')
        inventory_value = float(cursor.fetchone()['value'] or 0)
        
        # Total items in stock
        cursor.execute('SELECT COALESCE(SUM(stock), 0) as total FROM Products WHERE isActive = 1')
        total_items = cursor.fetchone()['total'] or 0
        
        # Low stock products (below minimum)
        cursor.execute('''
            SELECT id, name, stock, minStock, price, category
            FROM Products
            WHERE stock < minStock AND isActive = 1
            ORDER BY stock ASC
        ''')
        low_stock = rows_to_list(cursor.fetchall())
        
        # Products by category
        cursor.execute('''
            SELECT category, COUNT(*) as count, COALESCE(SUM(stock), 0) as stock
            FROM Products
            WHERE isActive = 1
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
        return jsonify({'status': 'ok', 'message': 'Prakash Advanced Invoice System', 'version': VERSION})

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
        """Delete all data. Admin only, and the admin must type their password again."""
        if not password_matches(g.user['password'], request.get_json().get('adminPassword')):
            raise BusinessError('Invalid admin password', 403)
        reset_all_data()
        return jsonify({
            'success': True,
            'message': 'Database has been reset successfully',
            'defaultUsername': 'admin',
            'defaultPassword': 'admin123'
        })

    # ==================== ONLINE BACKUP ====================
    @app.route('/api/backup', methods=['GET'])
    def backup_status():
        return jsonify(backup.status())

    @app.route('/api/backup/connection', methods=['PUT'])
    def backup_connection():
        backup.connect(request.get_json().get('url'))
        return jsonify({'success': True, **backup.status()})

    @app.route('/api/backup/copies', methods=['GET'])
    def list_backups():
        return jsonify(backup.list_backups())

    @app.route('/api/backup/copies', methods=['POST'])
    def run_backup():
        backup.run()
        return jsonify({'success': True, **backup.status()})

    @app.route('/api/backup/copies/<int:backup_id>/restore', methods=['POST'])
    def restore_backup(backup_id):
        """Replaces all data, so the admin must type their password again."""
        if not password_matches(g.user['password'], request.get_json().get('adminPassword')):
            raise BusinessError('Invalid admin password', 403)
        backup.restore(backup_id)
        return jsonify({'success': True})

    # ==================== APP UPDATES ====================
    @app.route('/api/update', methods=['GET'])
    def update_status():
        updater.check()
        return jsonify(updater.status())

    @app.route('/api/update/check', methods=['POST'])
    def check_update():
        updater.check(force=True)
        return jsonify(updater.status())

    @app.route('/api/update/install', methods=['POST'])
    def install_update():
        updater.install()
        return jsonify({'success': True})

    return app


def run_server():
    """Start unified Flask backend and frontend server."""
    app = create_app()
    backup.start_daily()
    app.run(debug=False, host=APP_HOST, port=ACTUAL_PORT, use_reloader=False)


def prepare():
    """Set up the database and choose the address. Returns the port."""
    global ACTUAL_PORT, APP_HOST
    init_database()
    if 'PBS_HOST' not in os.environ:
        conn = get_db_connection()
        if conn.execute('SELECT lanAccess FROM Settings WHERE id = 1').fetchone()[0]:
            APP_HOST = '0.0.0.0'
        conn.close()

    # Find available port
    ACTUAL_PORT = find_available_port(APP_PORT, 10)
    if not ACTUAL_PORT:
        raise RuntimeError(f"No free port between {APP_PORT} and {APP_PORT + 9}")
    return ACTUAL_PORT


def main():
    """Main entry point for the application"""
    print("STARTING: Prakash Advanced Invoice System...")
    prepare()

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
