"""
Database Initialization Module
Initializes unified database.db with all required tables for Prakash POS System
"""

import sqlite3
import os
import sys
import uuid
from datetime import datetime

def get_project_root():
    """Get the project root directory."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_templates_dir():
    """Get the templates directory path."""
    return os.path.join(get_project_root(), "templates")


def get_static_dir():
    """Get the static directory path."""
    return os.path.join(get_project_root(), "static")


def get_data_dir():
    """Directory for the database and session key (override with PBS_DATA_DIR)."""
    if os.environ.get("PBS_DATA_DIR"):
        path = os.environ["PBS_DATA_DIR"]
    elif getattr(sys, "frozen", False):  # installed app: apart from the program, so updates never touch it
        path = os.path.join(os.environ["LOCALAPPDATA"], "PrakashBusinessSystem")
    else:
        path = os.path.join(get_project_root(), "data")
    os.makedirs(path, exist_ok=True)
    return path


def get_db_path():
    """Get the database file path"""
    return os.path.join(get_data_dir(), "database.db")

def get_db_connection():
    """Get a database connection with row factory"""
    db_path = get_db_path()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # Enable foreign keys
    conn.execute('PRAGMA foreign_keys = ON')
    # Enable WAL mode for better concurrency
    conn.execute('PRAGMA journal_mode = WAL')
    # Set busy timeout to 30 seconds
    conn.execute('PRAGMA busy_timeout = 30000')
    return conn

def migrate_database(conn):
    """Run database migrations to add missing columns or update table structures"""
    cursor = conn.cursor()

    def add_column_if_missing(table, column, definition):
        """Add a column to a table if it doesn't already exist."""
        cursor.execute(f'PRAGMA table_info({table})')
        columns = [row[1] for row in cursor.fetchall()]
        if column not in columns:
            print(f"Migrating: Adding '{column}' column to {table} table...")
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            conn.commit()
            return True
        return False
    
    # Products: ensure unit column exists
    add_column_if_missing('Products', 'unit', "TEXT DEFAULT 'Pieces'")

    # Settings: ensure tax columns exist
    added_tax_rate = add_column_if_missing('Settings', 'taxRate', "REAL DEFAULT 0")
    added_tax_name = add_column_if_missing('Settings', 'taxName', "TEXT DEFAULT 'Tax'")
    added_gst_number = add_column_if_missing('Settings', 'gstNumber', "TEXT DEFAULT ''")

    # If the columns were just added, ensure row id=1 has defaults set
    if added_tax_rate or added_tax_name or added_gst_number:
        cursor.execute("UPDATE Settings SET taxRate = COALESCE(taxRate, 0), taxName = COALESCE(taxName, 'Tax'), gstNumber = COALESCE(gstNumber, '') WHERE id = 1")
        conn.commit()

    # Invoices: ensure tax columns exist
    add_column_if_missing('Invoices', 'taxRate', "REAL DEFAULT 0")
    add_column_if_missing('Invoices', 'taxAmount', "REAL DEFAULT 0")

    # Deleting something that old bills refer to only hides it
    for table in ('Products', 'Customers', 'Suppliers', 'Vendors'):
        add_column_if_missing(table, 'isActive', "INTEGER DEFAULT 1")

    add_column_if_missing('Settings', 'nextInvoiceNumber', "INTEGER DEFAULT 1")
    add_column_if_missing('Users', 'mustChangePassword', "INTEGER DEFAULT 0")
    add_column_if_missing('StockMovements', 'source', "TEXT DEFAULT 'manual'")

    # Cost at the time of sale. For old bills the best available value is today's cost.
    if add_column_if_missing('InvoiceItems', 'cost', "REAL"):
        cursor.execute('UPDATE InvoiceItems SET cost = (SELECT cost FROM Products WHERE id = productId)')
        conn.commit()

    # Before this column existed only POS sales reduced stock
    if add_column_if_missing('Invoices', 'stockDeducted', "INTEGER DEFAULT 0"):
        cursor.execute("""
            UPDATE Invoices SET stockDeducted = 1
            WHERE id IN (SELECT invoiceId FROM Payments WHERE notes = 'POS Sale Payment')
        """)
        conn.commit()

    # Shop type (general or medical) and the details a medical store needs
    add_column_if_missing('Settings', 'shopType', "TEXT DEFAULT 'general'")
    add_column_if_missing('Settings', 'drugLicenseNo', "TEXT DEFAULT ''")
    for column in ('genericName', 'manufacturer', 'rack'):
        add_column_if_missing('Products', column, "TEXT")
    add_column_if_missing('Products', 'prescriptionRequired', "INTEGER DEFAULT 0")
    for column in ('doctorName', 'patientName'):
        add_column_if_missing('Invoices', column, "TEXT")
    add_column_if_missing('StockMovements', 'batchId', "TEXT")
    for column in ('batchId', 'batchNo', 'expiryDate'):
        add_column_if_missing('InvoiceItems', column, "TEXT")

    # 'sale', or 'opening' for udhaar carried over from before this app
    add_column_if_missing('Invoices', 'kind', "TEXT DEFAULT 'sale'")

    # Returns of single items. Earlier returns always covered the whole invoice.
    add_column_if_missing('ReturnItems', 'invoiceItemId', "INTEGER")
    add_column_if_missing('ReturnItems', 'restocked', "INTEGER DEFAULT 1")
    add_column_if_missing('Returns', 'refundMethod', "TEXT")
    add_column_if_missing('InvoiceItems', 'restockedQty', "REAL DEFAULT 0")
    if add_column_if_missing('InvoiceItems', 'returnedQty', "REAL DEFAULT 0"):
        cursor.execute("""
            UPDATE InvoiceItems SET returnedQty = quantity, restockedQty = quantity
            WHERE invoiceId IN (SELECT id FROM Invoices WHERE status = 'Returned')
        """)
    if add_column_if_missing('Invoices', 'returnedAmount', "REAL DEFAULT 0"):
        cursor.execute("UPDATE Invoices SET returnedAmount = total WHERE status = 'Returned'")
    if add_column_if_missing('Returns', 'totalAmount', "REAL DEFAULT 0"):
        cursor.execute("""
            UPDATE Returns SET totalAmount = (SELECT total FROM Invoices WHERE id = invoiceId)
            WHERE status = 'Approved'
        """)
    # Retail features: GST per item, MRP, offers, and packs sold loose (tablets of a strip)
    for table, column, definition in (
        ('Settings', 'gstMode', "TEXT DEFAULT 'off'"),  # 'item' = price includes the item's own GST
        ('Settings', 'printSize', "TEXT DEFAULT 'A4'"),
        ('Settings', 'lanAccess', "INTEGER DEFAULT 0"),
        ('Products', 'mrp', "REAL DEFAULT 0"),
        ('Products', 'hsn', "TEXT"),
        ('Products', 'gstRate', "REAL DEFAULT 0"),
        ('Products', 'packSize', "INTEGER DEFAULT 1"),
        ('Products', 'looseUnit', "TEXT"),
        ('Products', 'offerBuy', "INTEGER DEFAULT 0"),
        ('Products', 'offerFree', "INTEGER DEFAULT 0"),
        ('Products', 'scheduleH1', "INTEGER DEFAULT 0"),
        ('Customers', 'gstin', "TEXT"),
        ('Suppliers', 'gstin', "TEXT"),
        ('Invoices', 'taxInclusive', "INTEGER DEFAULT 0"),
        ('Invoices', 'refillDate', "TEXT"),
        ('Invoices', 'refillDone', "INTEGER DEFAULT 0"),
        ('InvoiceItems', 'packSize', "INTEGER DEFAULT 1"),
        ('InvoiceItems', 'looseUnit', "TEXT"),  # set when the item was sold loose
        ('InvoiceItems', 'listPrice', "REAL"),  # price before an offer
        ('InvoiceItems', 'offer', "TEXT"),
        ('InvoiceItems', 'mrp', "REAL DEFAULT 0"),
        ('InvoiceItems', 'hsn', "TEXT"),
        ('InvoiceItems', 'gstRate', "REAL DEFAULT 0"),
        ('InvoiceItems', 'taxable', "REAL"),
        ('InvoiceItems', 'gstAmount', "REAL"),
    ):
        add_column_if_missing(table, column, definition)
    if add_column_if_missing('InvoiceItems', 'rx', "INTEGER DEFAULT 0"):  # 1 = prescription, 2 = Schedule H1
        cursor.execute("""
            UPDATE InvoiceItems SET rx = 1
            WHERE productId IN (SELECT id FROM Products WHERE prescriptionRequired = 1)
        """)
    conn.commit()

def reset_database():
    """Delete all data and create the default records again."""
    conn = get_db_connection()
    try:
        conn.execute('PRAGMA foreign_keys = OFF')
        conn.execute('BEGIN IMMEDIATE')
        tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
        for (name,) in tables.fetchall():
            conn.execute(f'DROP TABLE "{name}"')
        conn.commit()
    finally:
        conn.close()
    init_database()

def init_database():
    """Initialize database with all required tables including advanced features"""
    db_path = get_db_path()
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    
    conn = get_db_connection()
    cursor = conn.cursor()

    # Settings table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            businessName TEXT DEFAULT 'Prakash Business',
            businessEmail TEXT DEFAULT 'info@prakashbusiness.com',
            businessPhone TEXT DEFAULT '+91 98765 43210',
            businessAddress TEXT DEFAULT 'Your Business Address',
            invoicePrefix TEXT DEFAULT 'INV',
            currency TEXT DEFAULT '₹',
            logo TEXT DEFAULT '',
            taxRate REAL DEFAULT 0,
            taxName TEXT DEFAULT 'Tax',
            gstNumber TEXT DEFAULT '',
            enableLoyalty INTEGER DEFAULT 1,
            enableSubscriptions INTEGER DEFAULT 1,
            enableExpenses INTEGER DEFAULT 1,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Locations/Branches table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Locations (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            address TEXT,
            city TEXT,
            phone TEXT,
            email TEXT,
            isActive INTEGER DEFAULT 1,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # User Roles & Users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS UserRoles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            permissions TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            fullName TEXT,
            email TEXT,
            roleId TEXT,
            locationId TEXT,
            isActive INTEGER DEFAULT 1,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (roleId) REFERENCES UserRoles(id),
            FOREIGN KEY (locationId) REFERENCES Locations(id)
        )
    ''')

    # Customers table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Customers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT,
            phone TEXT,
            city TEXT,
            address TEXT,
            loyaltyPoints INTEGER DEFAULT 0,
            loyaltyTier TEXT DEFAULT 'Bronze',
            totalSpent REAL DEFAULT 0,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Products table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Products (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT,
            unit TEXT DEFAULT 'Pieces',
            price REAL NOT NULL,
            cost REAL DEFAULT 0,
            stock REAL DEFAULT 0,
            minStock REAL DEFAULT 10,
            sku TEXT UNIQUE,
            barcode TEXT UNIQUE,
            saleCount INTEGER DEFAULT 0,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Categories table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Categories (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            description TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Suppliers table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Suppliers (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            contactPerson TEXT,
            email TEXT,
            phone TEXT,
            city TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Discounts & Promotions table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Promotions (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            type TEXT CHECK(type IN ('percentage', 'fixed')),
            value REAL NOT NULL,
            applicableProducts TEXT,
            applicableCustomers TEXT,
            minAmount REAL DEFAULT 0,
            startDate TIMESTAMP,
            endDate TIMESTAMP,
            isActive INTEGER DEFAULT 1,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Discounts Applied table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS AppliedDiscounts (
            id TEXT PRIMARY KEY,
            invoiceId TEXT,
            discountType TEXT,
            discountValue REAL,
            discountAmount REAL,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (invoiceId) REFERENCES Invoices(id) ON DELETE CASCADE
        )
    ''')

    # Loyalty Rewards table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS LoyaltyRewards (
            id TEXT PRIMARY KEY,
            customerId TEXT NOT NULL,
            pointsEarned INTEGER,
            pointsRedeemed INTEGER DEFAULT 0,
            transactionId TEXT,
            redeemDate TIMESTAMP,
            description TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customerId) REFERENCES Customers(id) ON DELETE CASCADE
        )
    ''')

    # Invoices table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Invoices (
            id TEXT PRIMARY KEY,
            invoiceNo TEXT UNIQUE NOT NULL,
            customerId TEXT,
            locationId TEXT,
            invoiceDate TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            dueDate TIMESTAMP,
            status TEXT DEFAULT 'Draft',
            notes TEXT,
            subtotal REAL DEFAULT 0,
            discount REAL DEFAULT 0,
            total REAL DEFAULT 0,
            loyaltyPointsEarned INTEGER DEFAULT 0,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customerId) REFERENCES Customers(id),
            FOREIGN KEY (locationId) REFERENCES Locations(id)
        )
    ''')

    # Invoice Items table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS InvoiceItems (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoiceId TEXT NOT NULL,
            productId TEXT NOT NULL,
            description TEXT,
            quantity REAL NOT NULL,
            price REAL NOT NULL,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (invoiceId) REFERENCES Invoices(id) ON DELETE CASCADE,
            FOREIGN KEY (productId) REFERENCES Products(id)
        )
    ''')

    # Returns & Refunds table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Returns (
            id TEXT PRIMARY KEY,
            invoiceId TEXT NOT NULL,
            returnDate TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            reason TEXT,
            status TEXT DEFAULT 'Pending',
            refundAmount REAL,
            notes TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (invoiceId) REFERENCES Invoices(id)
        )
    ''')

    # Return Items table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ReturnItems (
            id TEXT PRIMARY KEY,
            returnId TEXT NOT NULL,
            productId TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            reason TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (returnId) REFERENCES Returns(id) ON DELETE CASCADE,
            FOREIGN KEY (productId) REFERENCES Products(id)
        )
    ''')

    # Payments table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Payments (
            id TEXT PRIMARY KEY,
            invoiceId TEXT,
            amount REAL NOT NULL,
            method TEXT,
            status TEXT DEFAULT 'Completed',
            reference TEXT,
            notes TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (invoiceId) REFERENCES Invoices(id)
        )
    ''')

    # Stock Movements table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS StockMovements (
            id TEXT PRIMARY KEY,
            productId TEXT NOT NULL,
            type TEXT CHECK(type IN ('in', 'out')) NOT NULL,
            quantity REAL NOT NULL,
            reason TEXT,
            reference TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (productId) REFERENCES Products(id) ON DELETE CASCADE
        )
    ''')

    # Purchase Orders table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS PurchaseOrders (
            id TEXT PRIMARY KEY,
            poNumber TEXT UNIQUE NOT NULL,
            supplierId TEXT NOT NULL,
            locationId TEXT,
            orderDate TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expectedDelivery TIMESTAMP,
            status TEXT DEFAULT 'Draft',
            notes TEXT,
            subtotal REAL DEFAULT 0,
            total REAL DEFAULT 0,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (supplierId) REFERENCES Suppliers(id),
            FOREIGN KEY (locationId) REFERENCES Locations(id)
        )
    ''')

    # PO Items table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS POItems (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            poId TEXT NOT NULL,
            productId TEXT NOT NULL,
            quantity REAL NOT NULL,
            price REAL NOT NULL,
            receivedQuantity REAL DEFAULT 0,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (poId) REFERENCES PurchaseOrders(id) ON DELETE CASCADE,
            FOREIGN KEY (productId) REFERENCES Products(id)
        )
    ''')

    # Subscriptions/Recurring Billing table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Subscriptions (
            id TEXT PRIMARY KEY,
            customerId TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT,
            amount REAL NOT NULL,
            frequency TEXT CHECK(frequency IN ('weekly', 'biweekly', 'monthly', 'quarterly', 'yearly')),
            startDate TIMESTAMP NOT NULL,
            endDate TIMESTAMP,
            status TEXT DEFAULT 'Active',
            nextBillingDate TIMESTAMP,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (customerId) REFERENCES Customers(id) ON DELETE CASCADE
        )
    ''')

    # Subscription Invoices table (auto-generated)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS SubscriptionInvoices (
            id TEXT PRIMARY KEY,
            subscriptionId TEXT NOT NULL,
            invoiceId TEXT,
            dueDate TIMESTAMP,
            status TEXT DEFAULT 'Pending',
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (subscriptionId) REFERENCES Subscriptions(id),
            FOREIGN KEY (invoiceId) REFERENCES Invoices(id)
        )
    ''')

    # Vendors table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Vendors (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            contactPerson TEXT,
            email TEXT,
            phone TEXT,
            address TEXT,
            category TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # New Expenses table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Expenses (
            id TEXT PRIMARY KEY,
            expenseNo TEXT UNIQUE NOT NULL,
            category TEXT NOT NULL,
            vendorId TEXT,
            description TEXT,
            amount REAL NOT NULL,
            totalAmount REAL NOT NULL,
            expenseDate TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            paymentMethod TEXT,
            referenceNo TEXT,
            status TEXT DEFAULT 'Paid',
            locationId TEXT,
            notes TEXT,
            attachedFile TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (vendorId) REFERENCES Vendors(id),
            FOREIGN KEY (locationId) REFERENCES Locations(id)
        )
    ''')

    # Vendor Categories table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS VendorCategories (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Staff/Employees table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Staff (
            id TEXT PRIMARY KEY,
            fullName TEXT NOT NULL,
            email TEXT,
            phone TEXT,
            address TEXT,
            designation TEXT,
            department TEXT,
            salary REAL DEFAULT 0,
            joiningDate DATE,
            isActive INTEGER DEFAULT 1,
            locationId TEXT,
            notes TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (locationId) REFERENCES Locations(id)
        )
    ''')

    # Attendance table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Attendance (
            id TEXT PRIMARY KEY,
            staffId TEXT NOT NULL,
            date DATE NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('Present', 'Absent', 'Late', 'Half Day', 'Leave')),
            clockIn TEXT,
            clockOut TEXT,
            notes TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (staffId) REFERENCES Staff(id),
            UNIQUE(staffId, date)
        )
    ''')

    # Stock of a product that has a batch number or expiry date. Products.stock is the
    # total, and includes stock that is not in any batch.
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ProductBatches (
            id TEXT PRIMARY KEY,
            productId TEXT NOT NULL,
            batchNo TEXT NOT NULL DEFAULT '',
            expiryDate TEXT,
            quantity REAL NOT NULL DEFAULT 0,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (productId) REFERENCES Products(id) ON DELETE CASCADE
        )
    ''')

    # Supplier bills. kind 'opening' is what was owed before this app.
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Purchases (
            id TEXT PRIMARY KEY,
            supplierId TEXT NOT NULL,
            billNo TEXT NOT NULL,
            billDate TEXT NOT NULL,
            subtotal REAL DEFAULT 0,
            discount REAL DEFAULT 0,
            gstAmount REAL DEFAULT 0,
            total REAL NOT NULL,
            kind TEXT DEFAULT 'purchase',
            notes TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (supplierId, billNo),
            FOREIGN KEY (supplierId) REFERENCES Suppliers(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS PurchaseItems (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            purchaseId TEXT NOT NULL,
            productId TEXT NOT NULL,
            quantity REAL NOT NULL,
            free REAL DEFAULT 0,
            rate REAL NOT NULL,
            gstRate REAL DEFAULT 0,
            taxable REAL DEFAULT 0,
            gstAmount REAL DEFAULT 0,
            batchId TEXT,
            FOREIGN KEY (purchaseId) REFERENCES Purchases(id),
            FOREIGN KEY (productId) REFERENCES Products(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS SupplierPayments (
            id TEXT PRIMARY KEY,
            supplierId TEXT NOT NULL,
            purchaseId TEXT,
            amount REAL NOT NULL,
            method TEXT,
            reference TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (supplierId) REFERENCES Suppliers(id)
        )
    ''')
    # Cash counted at the end of a day
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS DayCloses (
            day TEXT PRIMARY KEY,
            openingCash REAL NOT NULL,
            expectedCash REAL NOT NULL,
            countedCash REAL NOT NULL,
            withdrawn REAL DEFAULT 0,
            notes TEXT,
            closedBy TEXT,
            createdAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updatedAt TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Create indices for better query performance
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_purchase_items_product ON PurchaseItems(productId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_batches_product ON ProductBatches(productId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_attendance_date ON Attendance(date)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_attendance_staff ON Attendance(staffId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_staff_location ON Staff(locationId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_staff_active ON Staff(isActive)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_expenses_category ON Expenses(category)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_expenses_date ON Expenses(expenseDate)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_expenses_vendor ON Expenses(vendorId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_invoices_status ON Invoices(status)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_invoices_customer ON Invoices(customerId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_invoices_date ON Invoices(invoiceDate)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_invoices_location ON Invoices(locationId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_payments_invoice ON Payments(invoiceId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_stock_product ON StockMovements(productId)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_products_category ON Products(category)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_products_barcode ON Products(barcode)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_customers_loyalty ON Customers(loyaltyPoints)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_po_status ON PurchaseOrders(status)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_subscriptions_status ON Subscriptions(status)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_returns_status ON Returns(status)')

    # Existing databases may lack columns that the inserts below use
    migrate_database(conn)

    # Insert default settings if not exists
    cursor.execute('SELECT COUNT(*) FROM Settings')
    if cursor.fetchone()[0] == 0:
        cursor.execute('''
            INSERT INTO Settings (businessName, businessEmail, businessPhone, businessAddress, taxRate, taxName)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', ('Prakash Business', 'info@prakashbusiness.com', '+91 98765 43210', 'Your Business Address', 0, 'Tax'))

    # Insert default location
    cursor.execute('SELECT COUNT(*) FROM Locations')
    if cursor.fetchone()[0] == 0:
        location_id = str(uuid.uuid4())
        cursor.execute('''
            INSERT INTO Locations (id, name, address, city, phone, email)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (location_id, 'Main Store', 'Head Office Address', 'City', '+91 98765 43210', 'info@prakashbusiness.com'))

    # Insert default user roles
    cursor.execute('SELECT COUNT(*) FROM UserRoles')
    if cursor.fetchone()[0] == 0:
        roles = [
            ('admin', 'Full access to all features'),
            ('manager', 'Full access except adding new users'),
            ('cashier', 'Can process sales and payments only'),
            ('accountant', 'Full access except adding new users and no delete rights'),
            ('warehouse', 'Add product only, no delete rights')
        ]
        for role_name, perms in roles:
            role_id = str(uuid.uuid4())
            cursor.execute('''
                INSERT INTO UserRoles (id, name, permissions)
                VALUES (?, ?, ?)
            ''', (role_id, role_name, perms))

    # Insert default admin user if no users exist
    cursor.execute('SELECT COUNT(*) FROM Users')
    if cursor.fetchone()[0] == 0:
        # Get admin role ID, create it if it doesn't exist for some reason
        cursor.execute('SELECT id FROM UserRoles WHERE name = ?', ('admin',))
        role_row = cursor.fetchone()
        if role_row:
            role_id = role_row[0]
        else:
            role_id = str(uuid.uuid4())
            cursor.execute('INSERT INTO UserRoles (id, name, permissions) VALUES (?, ?, ?)', (role_id, 'admin', 'Full access'))
            
        # Get a location ID
        cursor.execute('SELECT id FROM Locations LIMIT 1')
        location_row = cursor.fetchone()
        if location_row:
            location_id = location_row[0]
        else:
            location_id = str(uuid.uuid4())
            cursor.execute('INSERT INTO Locations (id, name) VALUES (?, ?)', (location_id, 'Main Store'))
        
        from werkzeug.security import generate_password_hash

        user_id = str(uuid.uuid4())
        cursor.execute('''
            INSERT INTO Users (id, username, password, fullName, email, roleId, locationId, mustChangePassword)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        ''', (user_id, 'admin', generate_password_hash('admin123'), 'System Administrator', 'admin@example.com', role_id, location_id))

    conn.commit()
    
    conn.close()
    
    print(f"✅ Database initialized successfully at: {db_path}")
    return db_path

if __name__ == '__main__':
    init_database()
