"""
Billing and stock rules.

Each function takes a cursor from transaction(), so an invoice, its payment and
its stock change are saved together or not at all.
"""

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

try:
    from .database import get_db_connection
    from .errors import BusinessError
except ImportError:
    from database import get_db_connection
    from errors import BusinessError

CENT = Decimal('0.01')
MAX_NUMBER = Decimal('1000000000')
UNPAID_STATUSES = ('Draft', 'Sent', 'Pending')


@contextmanager
def transaction():
    """One write transaction. Takes the write lock first, so stock checks can't race."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('BEGIN IMMEDIATE')
        yield cursor
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def number(value, label, minimum=0, maximum=MAX_NUMBER):
    """Parse user input as a Decimal within limits."""
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise BusinessError(f'{label} must be a number')
    if not result.is_finite():
        raise BusinessError(f'{label} must be a number')
    if result < minimum or result > maximum:
        raise BusinessError(f'{label} must be between {minimum} and {maximum}')
    return result


def positive(value, label):
    result = number(value, label)
    if result <= 0:
        raise BusinessError(f'{label} must be more than 0')
    return result


def money(value):
    return Decimal(str(value)).quantize(CENT, ROUND_HALF_UP)


def quantity_of(value):
    result = positive(value, 'Quantity')
    if result != result.quantize(Decimal('0.001')):
        raise BusinessError('Quantity can have at most 3 decimal places')
    return result


# ==================== STOCK ====================

def change_stock(cursor, product_id, delta):
    """Add to (or subtract from) stock. Refuses to take out more than there is."""
    row = cursor.execute('SELECT name, stock FROM Products WHERE id = ?', (product_id,)).fetchone()
    if not row:
        raise BusinessError('Product not found', 404)
    current = Decimal(str(row['stock'] or 0))
    if delta < 0 and current + delta < 0:
        raise BusinessError(f"Not enough stock for {row['name']}: {current.normalize():f} available")
    cursor.execute('UPDATE Products SET stock = ?, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                   (float(round(current + delta, 3)), product_id))


def log_movement(cursor, product_id, kind, quantity, reason, reference=None, source='manual'):
    movement_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO StockMovements (id, productId, type, quantity, reason, reference, source)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    ''', (movement_id, product_id, kind, float(quantity), reason, reference, source))
    return movement_id


def movement_delta(kind, quantity):
    if kind not in ('in', 'out'):
        raise BusinessError('Stock movement type must be "in" or "out"')
    return quantity if kind == 'in' else -quantity


def add_movement(cursor, data):
    quantity = quantity_of(data.get('quantity'))
    kind = data.get('type', 'in')
    change_stock(cursor, data.get('productId'), movement_delta(kind, quantity))
    return log_movement(cursor, data.get('productId'), kind, quantity,
                        data.get('reason'), data.get('reference'))


def _editable_movement(cursor, movement_id):
    row = cursor.execute('SELECT * FROM StockMovements WHERE id = ?', (movement_id,)).fetchone()
    if not row:
        raise BusinessError('Stock movement not found', 404)
    if row['source'] != 'manual':
        raise BusinessError('This movement belongs to an invoice and cannot be changed here')
    return row


def edit_movement(cursor, movement_id, data):
    old = _editable_movement(cursor, movement_id)
    quantity = quantity_of(data.get('quantity'))
    kind, product_id = data.get('type'), data.get('productId')

    undo = -movement_delta(old['type'], Decimal(str(old['quantity'])))
    apply = movement_delta(kind, quantity)
    if product_id == old['productId']:
        change_stock(cursor, product_id, undo + apply)
    else:
        change_stock(cursor, old['productId'], undo)
        change_stock(cursor, product_id, apply)
    cursor.execute('UPDATE StockMovements SET productId = ?, type = ?, quantity = ?, reason = ? WHERE id = ?',
                   (product_id, kind, float(quantity), data.get('reason'), movement_id))


def delete_movement(cursor, movement_id):
    old = _editable_movement(cursor, movement_id)
    change_stock(cursor, old['productId'], -movement_delta(old['type'], Decimal(str(old['quantity']))))
    cursor.execute('DELETE FROM StockMovements WHERE id = ?', (movement_id,))


# ==================== INVOICES ====================

def next_invoice_no(cursor):
    row = cursor.execute('SELECT invoicePrefix, nextInvoiceNumber FROM Settings WHERE id = 1').fetchone()
    prefix = (row['invoicePrefix'] or '').strip() or 'INV'
    n = row['nextInvoiceNumber'] or 1
    while cursor.execute('SELECT 1 FROM Invoices WHERE invoiceNo = ?', (f'{prefix}-{n:05d}',)).fetchone():
        n += 1
    cursor.execute('UPDATE Settings SET nextInvoiceNumber = ? WHERE id = 1', (n + 1,))
    return f'{prefix}-{n:05d}'


def _read_items(cursor, items):
    """Check the requested items against the product list. Prices come from the database."""
    if not isinstance(items, list) or not items:
        raise BusinessError('Add at least one item')
    lines = []
    for item in items:
        product = cursor.execute('SELECT * FROM Products WHERE id = ? AND isActive = 1',
                                 (item.get('productId'),)).fetchone()
        if not product:
            raise BusinessError('A product on this bill no longer exists. Refresh and try again.')
        # The customer was shown the client's price: stop instead of charging a different one
        if item.get('price') is not None and money(number(item['price'], 'Price')) != money(product['price']):
            raise BusinessError(f"The price of {product['name']} has changed. Check the bill and try again.", 409)
        lines.append({
            'productId': product['id'],
            'description': product['name'],
            'quantity': quantity_of(item.get('quantity')),
            'price': Decimal(str(product['price'])),
            'cost': product['cost'] or 0,
        })
    return lines


def create_sale(cursor, data, pos=False):
    """Create an invoice, take its items out of stock and record what was paid. Returns its id."""
    lines = _read_items(cursor, data.get('items'))

    subtotal = money(sum(line['price'] * line['quantity'] for line in lines))
    if data.get('discount') is not None:
        discount = money(number(data['discount'], 'Discount', maximum=subtotal))
    else:
        percent = number(data.get('discountPercent') or 0, 'Discount %', maximum=Decimal(100))
        discount = money(subtotal * percent / 100)
    tax_rate = number(data.get('taxPercent', data.get('taxRate')) or 0, 'Tax %', maximum=Decimal(100))
    tax = money((subtotal - discount) * tax_rate / 100)
    total = subtotal - discount + tax

    paid = total if pos else money(number(data.get('initialPayment') or 0, 'Payment'))
    if paid > total:
        raise BusinessError(f'Payment is more than the invoice total ({total})')

    customer_id = data.get('customerId') or None
    if customer_id and not cursor.execute('SELECT 1 FROM Customers WHERE id = ? AND isActive = 1',
                                          (customer_id,)).fetchone():
        raise BusinessError('Customer not found')

    if paid >= total:
        status = 'Paid'
    elif paid > 0:
        status = 'Partial'
    else:
        status = data.get('status') if data.get('status') in UNPAID_STATUSES else 'Draft'

    loyalty_on = cursor.execute('SELECT enableLoyalty FROM Settings WHERE id = 1').fetchone()[0]
    points = int(total) if customer_id and loyalty_on else 0  # 1 point per rupee

    invoice_id = str(uuid.uuid4())
    invoice_no = next_invoice_no(cursor)
    cursor.execute('''
        INSERT INTO Invoices
        (id, invoiceNo, customerId, locationId, invoiceDate, dueDate, status, notes,
         subtotal, discount, taxRate, taxAmount, total, loyaltyPointsEarned, stockDeducted)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    ''', (invoice_id, invoice_no, customer_id, data.get('locationId'),
          data.get('invoiceDate') or datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
          data.get('dueDate'), status, data.get('notes'),
          float(subtotal), float(discount), float(tax_rate), float(tax), float(total), points))

    for line in lines:
        cursor.execute('''
            INSERT INTO InvoiceItems (invoiceId, productId, description, quantity, price, cost)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (invoice_id, line['productId'], line['description'],
              float(line['quantity']), float(line['price']), line['cost']))
        change_stock(cursor, line['productId'], -line['quantity'])
        log_movement(cursor, line['productId'], 'out', line['quantity'], 'Sale', invoice_no, 'sale')

    if paid > 0:
        _insert_payment(cursor, invoice_id, paid, data.get('paymentMethod') or 'Cash',
                        notes='POS Sale Payment' if pos else 'Initial payment at invoice creation')

    if customer_id:
        cursor.execute('''
            UPDATE Customers SET loyaltyPoints = loyaltyPoints + ?, totalSpent = totalSpent + ?,
            updatedAt = CURRENT_TIMESTAMP WHERE id = ?
        ''', (points, float(total), customer_id))
    return invoice_id


# ==================== PAYMENTS ====================

def _insert_payment(cursor, invoice_id, amount, method, reference=None, notes=None):
    payment_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO Payments (id, invoiceId, amount, method, status, reference, notes)
        VALUES (?, ?, ?, ?, 'Completed', ?, ?)
    ''', (payment_id, invoice_id, float(amount), method, reference, notes))
    return payment_id


def amount_paid(cursor, invoice_id):
    return money(cursor.execute('SELECT COALESCE(SUM(amount), 0) FROM Payments WHERE invoiceId = ?',
                                (invoice_id,)).fetchone()[0])


def _get_invoice(cursor, invoice_id):
    invoice = cursor.execute('SELECT * FROM Invoices WHERE id = ?', (invoice_id,)).fetchone()
    if not invoice:
        raise BusinessError('Invoice not found', 404)
    return invoice


def record_payment(cursor, data):
    """Record a payment against an invoice. Returns (payment id, new invoice status)."""
    invoice = _get_invoice(cursor, data.get('invoiceId'))
    if invoice['status'] in ('Paid', 'Returned'):
        raise BusinessError(f"This invoice is already {invoice['status'].lower()}")

    amount = money(positive(data.get('amount'), 'Amount'))
    balance = money(invoice['total']) - amount_paid(cursor, invoice['id'])
    if amount <= 0 or amount > balance:
        raise BusinessError(f'Amount must be between 0.01 and the balance due ({balance})')

    payment_id = _insert_payment(cursor, invoice['id'], amount, data.get('method') or 'Cash',
                                 data.get('reference'), data.get('notes'))
    status = 'Paid' if amount == balance else 'Partial'
    cursor.execute('UPDATE Invoices SET status = ?, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                   (status, invoice['id']))
    return payment_id, status


# ==================== RETURNS (whole invoice) ====================

def create_return(cursor, data):
    invoice = _get_invoice(cursor, data.get('invoiceId'))
    if cursor.execute('SELECT 1 FROM Returns WHERE invoiceId = ?', (invoice['id'],)).fetchone():
        raise BusinessError('A return already exists for this invoice')
    return_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO Returns (id, invoiceId, returnDate, reason, refundAmount, notes)
        VALUES (?, ?, CURRENT_TIMESTAMP, ?, ?, ?)
    ''', (return_id, invoice['id'], data.get('reason'),
          float(amount_paid(cursor, invoice['id'])), data.get('notes')))
    return return_id


def approve_return(cursor, return_id):
    """Refund what was actually paid, put the items back in stock and take back loyalty points."""
    ret = cursor.execute('SELECT * FROM Returns WHERE id = ?', (return_id,)).fetchone()
    if not ret:
        raise BusinessError('Return not found', 404)
    if ret['status'] != 'Pending':
        raise BusinessError('This return is already processed')
    invoice = _get_invoice(cursor, ret['invoiceId'])

    # Payments may have come in since the return was requested
    refund = amount_paid(cursor, invoice['id'])
    if refund > 0:
        _insert_payment(cursor, invoice['id'], -refund, 'Refund', notes='Automatic refund for return')

    # Old invoices never took stock out, so there is nothing to put back
    if invoice['stockDeducted']:
        for item in cursor.execute('SELECT productId, quantity FROM InvoiceItems WHERE invoiceId = ?',
                                   (invoice['id'],)).fetchall():
            quantity = Decimal(str(item['quantity']))
            change_stock(cursor, item['productId'], quantity)
            log_movement(cursor, item['productId'], 'in', quantity, 'Return', invoice['invoiceNo'], 'return')

    if invoice['customerId']:
        cursor.execute('''
            UPDATE Customers SET loyaltyPoints = MAX(loyaltyPoints - ?, 0),
            totalSpent = MAX(totalSpent - ?, 0), updatedAt = CURRENT_TIMESTAMP WHERE id = ?
        ''', (invoice['loyaltyPointsEarned'] or 0, invoice['total'], invoice['customerId']))

    cursor.execute("UPDATE Returns SET status = 'Approved', refundAmount = ?, updatedAt = CURRENT_TIMESTAMP WHERE id = ?",
                   (float(refund), return_id))
    cursor.execute("UPDATE Invoices SET status = 'Returned', updatedAt = CURRENT_TIMESTAMP WHERE id = ?",
                   (invoice['id'],))


# ==================== DELETING ====================

# Table -> places that refer to it. Records in use are hidden, so old bills stay intact.
REFERENCES = {
    'Products': [('InvoiceItems', 'productId'), ('POItems', 'productId'),
                 ('ReturnItems', 'productId'), ('StockMovements', 'productId')],
    'Customers': [('Invoices', 'customerId'), ('Subscriptions', 'customerId'),
                  ('LoyaltyRewards', 'customerId')],
    'Suppliers': [('PurchaseOrders', 'supplierId')],
    'Vendors': [('Expenses', 'vendorId')],
}


def delete_record(cursor, table, record_id):
    if not cursor.execute(f'SELECT 1 FROM {table} WHERE id = ? AND isActive = 1', (record_id,)).fetchone():
        raise BusinessError('Record not found', 404)
    in_use = any(cursor.execute(f'SELECT 1 FROM {other} WHERE {column} = ? LIMIT 1', (record_id,)).fetchone()
                 for other, column in REFERENCES[table])
    if not in_use:
        cursor.execute(f'DELETE FROM {table} WHERE id = ?', (record_id,))
        return
    # Free the SKU and barcode so they can be used for a new product
    extra = ', sku = NULL, barcode = NULL' if table == 'Products' else ''
    cursor.execute(f'UPDATE {table} SET isActive = 0{extra}, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                   (record_id,))
