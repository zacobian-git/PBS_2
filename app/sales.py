"""
Billing and stock rules.

Each function takes a cursor from transaction(), so an invoice, its payment and
its stock change are saved together or not at all.
"""

import calendar
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

try:
    from .database import get_db_connection
    from .errors import BusinessError
except ImportError:
    from database import get_db_connection
    from errors import BusinessError

CENT = Decimal('0.01')
MAX_NUMBER = Decimal('1000000000')
MEASURED_UNITS = ('Kilogram', 'Liter')
CREDIT = 'Udhaar'  # POS payment method for a sale on credit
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


def share(total, weights):
    """Split an amount by weight into parts that add up to it exactly."""
    parts, done, given = [], Decimal(0), Decimal(0)
    whole = sum(weights)
    for weight in weights:
        done += weight
        part = money(total * done / whole) - given if whole else Decimal('0.00')
        parts.append(part)
        given += part
    return parts


# ==================== STOCK ====================

# Stock is counted in whole packs. A tablet from a strip of 15 is 1/15 of a strip, which
# has no exact decimal, so stock is always moved back to the nearest whole tablet.
FINE = Decimal('0.000001')
TOLERANCE = Decimal('0.0001')


def _tidy(quantity, pack_size):
    if pack_size and pack_size > 1:
        quantity = (quantity * pack_size).quantize(Decimal('0.001')) / pack_size
    return quantity.quantize(FINE)

def parse_expiry(value):
    """'2027-03' means the end of March 2027, as printed on medicine strips."""
    if not value:
        return None
    try:
        if len(value) == 7:
            year, month = int(value[:4]), int(value[5:])
            return date(year, month, calendar.monthrange(year, month)[1]).isoformat()
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError, IndexError):
        raise BusinessError('Expiry must be a month like 2027-03')


def add_to_batch(cursor, product_id, batch_no, expiry, quantity):
    """Add a quantity to a batch, creating it if needed. Returns the batch id."""
    batch_no = (batch_no or '').strip()
    expiry = parse_expiry(expiry)
    if not batch_no and not expiry:
        return None
    same_number = cursor.execute('SELECT * FROM ProductBatches WHERE productId = ? AND batchNo = ?',
                                 (product_id, batch_no)).fetchall()
    batch = next((b for b in same_number if b['expiryDate'] == expiry), None)
    if batch:
        _add_batch_quantity(cursor, batch['id'], quantity)
        return batch['id']
    if batch_no and any(b['quantity'] > 0 for b in same_number):
        raise BusinessError(f'Batch {batch_no} is already in stock with another expiry date')
    batch_id = str(uuid.uuid4())
    cursor.execute('INSERT INTO ProductBatches (id, productId, batchNo, expiryDate, quantity) VALUES (?, ?, ?, ?, ?)',
                   (batch_id, product_id, batch_no, expiry, float(quantity)))
    return batch_id


def _add_batch_quantity(cursor, batch_id, delta):
    row = cursor.execute('''
        SELECT b.quantity, p.packSize FROM ProductBatches b JOIN Products p ON b.productId = p.id WHERE b.id = ?
    ''', (batch_id,)).fetchone()
    quantity = _tidy(Decimal(str(row['quantity'])) + delta, row['packSize'])
    cursor.execute('UPDATE ProductBatches SET quantity = ? WHERE id = ?', (float(quantity), batch_id))


def _get_product(cursor, product_id):
    product = cursor.execute('SELECT * FROM Products WHERE id = ?', (product_id,)).fetchone()
    if not product:
        raise BusinessError('Product not found', 404)
    return product


def _set_stock(cursor, product, delta):
    stock = Decimal(str(product['stock'] or 0)) + delta
    cursor.execute('UPDATE Products SET stock = ?, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                   (float(_tidy(stock, product['packSize'])), product['id']))


def put_stock(cursor, product_id, quantity, batch_id=None):
    _set_stock(cursor, _get_product(cursor, product_id), quantity)
    if batch_id:
        _add_batch_quantity(cursor, batch_id, quantity)


def take_stock(cursor, product_id, quantity, for_sale=False, batch_id=None):
    """
    Take stock out and return [(batch or None, quantity), ...] showing where it came from.

    A sale uses the batch that expires first and never an expired one. Other
    movements use stock without a batch first, unless a batch is named.
    """
    product = _get_product(cursor, product_id)
    stock = Decimal(str(product['stock'] or 0))
    batches = [dict(b) for b in cursor.execute('''
        SELECT * FROM ProductBatches WHERE productId = ? AND quantity > 0
        ORDER BY expiryDate IS NULL, expiryDate, createdAt
    ''', (product_id,)).fetchall()]
    for batch in batches:
        batch['quantity'] = Decimal(str(batch['quantity']))
    loose = max(stock - sum(b['quantity'] for b in batches), Decimal(0))

    expired = Decimal(0)
    if batch_id:
        batches = [b for b in batches if b['id'] == batch_id]
        sources = [(b, b['quantity']) for b in batches]
        available = min(stock, sum(b['quantity'] for b in batches))
    elif for_sale:
        today = date.today().isoformat()
        good = [b for b in batches if not b['expiryDate'] or b['expiryDate'] >= today]
        expired = sum(b['quantity'] for b in batches) - sum(b['quantity'] for b in good)
        sources = [(b, b['quantity']) for b in good] + [(None, loose)]
        available = stock - expired
    else:
        sources = [(None, loose)] + [(b, b['quantity']) for b in batches]
        available = stock

    if quantity > available + TOLERANCE:
        note = f' ({expired.normalize():f} expired)' if expired else ''
        raise BusinessError(f"Not enough stock for {product['name']}: "
                            f"{round(max(available, Decimal(0)), 3).normalize():f} available{note}")

    taken, left = [], quantity
    for batch, amount in sources:
        amount = min(amount, left)
        if amount > TOLERANCE:
            taken.append((batch, amount))
            left -= amount
            if batch:
                _add_batch_quantity(cursor, batch['id'], -amount)
    _set_stock(cursor, product, -quantity)
    return taken


def set_stock_total(cursor, product_id, new_total):
    """Used by the product form, where the total is typed in."""
    difference = new_total - Decimal(str(_get_product(cursor, product_id)['stock'] or 0))
    if difference > 0:
        put_stock(cursor, product_id, difference)
    elif difference < 0:
        take_stock(cursor, product_id, -difference)


def log_movement(cursor, product_id, kind, quantity, reason, reference=None, source='manual',
                 batch_id=None):
    movement_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO StockMovements (id, productId, type, quantity, reason, reference, source, batchId)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (movement_id, product_id, kind, float(quantity), reason, reference, source, batch_id))
    return movement_id


def movement_delta(kind, quantity):
    if kind not in ('in', 'out'):
        raise BusinessError('Stock movement type must be "in" or "out"')
    return quantity if kind == 'in' else -quantity


def add_movement(cursor, data):
    quantity = quantity_of(data.get('quantity'))
    kind, product_id = data.get('type', 'in'), data.get('productId')
    movement_delta(kind, quantity)  # checks the type
    reason, reference = data.get('reason'), data.get('reference')
    if kind == 'in':
        put_stock(cursor, product_id, quantity)
        batch_id = add_to_batch(cursor, product_id, data.get('batchNo'), data.get('expiryDate'), quantity)
        return log_movement(cursor, product_id, 'in', quantity, reason, reference, batch_id=batch_id)
    movement_id = None
    for batch, amount in take_stock(cursor, product_id, quantity, batch_id=data.get('batchId')):
        movement_id = log_movement(cursor, product_id, 'out', amount, reason, reference,
                                   batch_id=batch and batch['id'])
    return movement_id


def _apply_delta(cursor, product_id, delta, batch_id=None):
    if delta > 0:
        put_stock(cursor, product_id, delta, batch_id)
    elif delta < 0:
        take_stock(cursor, product_id, -delta, batch_id=batch_id)


def _editable_movement(cursor, movement_id):
    row = cursor.execute('SELECT * FROM StockMovements WHERE id = ?', (movement_id,)).fetchone()
    if not row:
        raise BusinessError('Stock movement not found', 404)
    if row['source'] != 'manual':
        raise BusinessError('This movement belongs to a bill and cannot be changed here')
    return row


def edit_movement(cursor, movement_id, data):
    old = _editable_movement(cursor, movement_id)
    quantity = quantity_of(data.get('quantity'))
    kind, product_id = data.get('type'), data.get('productId')

    undo = -movement_delta(old['type'], Decimal(str(old['quantity'])))
    apply = movement_delta(kind, quantity)
    if product_id == old['productId']:
        batch_id = old['batchId']
        _apply_delta(cursor, product_id, undo + apply, batch_id)
    else:
        batch_id = None  # the batch belongs to the old product
        _apply_delta(cursor, old['productId'], undo, old['batchId'])
        _apply_delta(cursor, product_id, apply)
    cursor.execute('''
        UPDATE StockMovements SET productId = ?, type = ?, quantity = ?, reason = ?, batchId = ? WHERE id = ?
    ''', (product_id, kind, float(quantity), data.get('reason'), batch_id, movement_id))


def delete_movement(cursor, movement_id):
    old = _editable_movement(cursor, movement_id)
    _apply_delta(cursor, old['productId'], -movement_delta(old['type'], Decimal(str(old['quantity']))),
                 old['batchId'])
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


def _quantity_and_price(product, item):
    """
    How much was sold, in whole packs, and the price of one pack.

    mode 'loose': quantity counts single tablets or pieces of a pack.
    mode 'amount': quantity is money, for example 20 rupees of sugar.
    """
    price, mode = Decimal(str(product['price'])), item.get('mode') or 'pack'
    result = {'price': price, 'looseUnit': None, 'offer': None}
    if mode == 'loose':
        if (product['packSize'] or 1) <= 1:
            raise BusinessError(f"{product['name']} is not sold loose")
        pieces = quantity_of(item.get('quantity'))
        return {**result, 'quantity': (pieces / product['packSize']).quantize(FINE),
                'looseUnit': product['looseUnit'] or 'Piece'}
    if mode == 'amount':
        if product['unit'] not in MEASURED_UNITS or price <= 0:
            raise BusinessError(f"{product['name']} cannot be sold by amount")
        quantity = (money(positive(item.get('quantity'), 'Amount')) / price).quantize(FINE)
        if quantity < Decimal('0.001'):
            raise BusinessError('Amount is too small')
        return {**result, 'quantity': quantity}
    if mode != 'pack':
        raise BusinessError('Unknown quantity type')

    quantity = quantity_of(item.get('quantity'))
    buy, free = product['offerBuy'] or 0, product['offerFree'] or 0
    if buy and free and quantity == int(quantity):
        free_items = int(quantity) // (buy + free) * free
        if free_items:
            result['price'] = (price * (quantity - free_items) / quantity).quantize(FINE)
            result['offer'] = f'{buy} + {free} free'
    return {**result, 'quantity': quantity}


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
            'cost': product['cost'] or 0,
            'packSize': product['packSize'] or 1,
            'listPrice': Decimal(str(product['price'])),
            'mrp': product['mrp'] or 0,
            'hsn': product['hsn'],
            'gstRate': Decimal(str(product['gstRate'] or 0)),
            'rx': 2 if product['scheduleH1'] else 1 if product['prescriptionRequired'] else 0,
            'medicine': bool(product['genericName'] or product['scheduleH1'] or product['prescriptionRequired']),
            **_quantity_and_price(product, item),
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
    settings = cursor.execute('SELECT * FROM Settings WHERE id = 1').fetchone()
    gst_mode = settings['gstMode'] == 'item'  # prices already include each item's GST
    tax_rate = Decimal(0)
    if not gst_mode:
        tax_rate = number(data.get('taxPercent', data.get('taxRate')) or 0, 'Tax %', maximum=Decimal(100))
    tax = money((subtotal - discount) * tax_rate / 100)
    total = subtotal - discount + tax

    on_credit = pos and data.get('paymentMethod') == CREDIT
    if pos and not on_credit:
        paid = total
    else:
        paid = money(number(data.get('initialPayment') or 0, 'Payment'))
    if paid > total:
        raise BusinessError(f'Payment is more than the invoice total ({total})')

    customer_id = data.get('customerId') or None
    if customer_id and not cursor.execute('SELECT 1 FROM Customers WHERE id = ? AND isActive = 1',
                                          (customer_id,)).fetchone():
        raise BusinessError('Customer not found')
    if on_credit and not customer_id:
        raise BusinessError('Select a customer to sell on udhaar')

    refill_date = None
    if data.get('refillDays'):
        if not customer_id:
            raise BusinessError('Select a customer to set a refill reminder')
        refill_date = (date.today() + timedelta(days=int(number(data['refillDays'], 'Refill days', 1, 365)))).isoformat()

    doctor = (data.get('doctorName') or '').strip() or None
    patient = (data.get('patientName') or '').strip() or None
    if settings['shopType'] == 'medical' and any(line['rx'] for line in lines):
        if not doctor or not (patient or customer_id):
            raise BusinessError('Prescription medicine: enter the doctor and patient name')

    if paid >= total:
        status = 'Paid'
    elif paid > 0:
        status = 'Partial'
    else:
        status = data.get('status') if data.get('status') in UNPAID_STATUSES else 'Pending' if pos else 'Draft'

    points = int(total) if customer_id and settings['enableLoyalty'] else 0  # 1 point per rupee

    invoice_id = str(uuid.uuid4())
    invoice_no = next_invoice_no(cursor)
    cursor.execute('''
        INSERT INTO Invoices
        (id, invoiceNo, customerId, locationId, invoiceDate, dueDate, status, notes,
         subtotal, discount, taxRate, taxAmount, total, loyaltyPointsEarned, doctorName, patientName,
         taxInclusive, refillDate, stockDeducted)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    ''', (invoice_id, invoice_no, customer_id, data.get('locationId'),
          data.get('invoiceDate') or datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
          data.get('dueDate'), status, data.get('notes'),
          float(subtotal), float(discount), float(tax_rate), float(tax), float(total), points, doctor, patient,
          int(gst_mode), refill_date))

    # One row per batch, so the bill shows each batch and a return goes back to it
    rows = [(line, batch or {'id': None, 'batchNo': None, 'expiryDate': None}, quantity) for line in lines
            for batch, quantity in take_stock(cursor, line['productId'], line['quantity'], for_sale=True)]
    amounts = share(total, [line['price'] * quantity for line, _, quantity in rows]) if gst_mode else [None] * len(rows)
    for (line, batch, quantity), amount in zip(rows, amounts):
        gst = money(amount * line['gstRate'] / (100 + line['gstRate'])) if gst_mode else Decimal(0)
        tax += gst
        cursor.execute('''
            INSERT INTO InvoiceItems (invoiceId, productId, description, quantity, price, cost,
                                      batchId, batchNo, expiryDate, packSize, looseUnit, listPrice, offer, mrp,
                                      hsn, gstRate, taxable, gstAmount, rx)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (invoice_id, line['productId'], line['description'], float(quantity), float(line['price']),
              line['cost'], batch['id'], batch['batchNo'], batch['expiryDate'], line['packSize'], line['looseUnit'],
              float(line['listPrice']), line['offer'], line['mrp'], line['hsn'],
              float(line['gstRate']) if gst_mode else 0, float(amount - gst) if gst_mode else None,
              float(gst) if gst_mode else None, line['rx']))
        log_movement(cursor, line['productId'], 'out', quantity, 'Sale', invoice_no, 'sale', batch['id'])
    if gst_mode:
        cursor.execute('UPDATE Invoices SET taxAmount = ? WHERE id = ?', (float(tax), invoice_id))
    # Buying a medicine again settles its earlier reminder. Soap on the same bill does not.
    medicines = [line['productId'] for line in lines if line['medicine']]
    if customer_id and medicines:
        cursor.execute(f'''
            UPDATE Invoices SET refillDone = 1 WHERE customerId = ? AND id != ? AND refillDate IS NOT NULL
            AND id IN (SELECT invoiceId FROM InvoiceItems WHERE productId IN ({', '.join('?' * len(medicines))}))
        ''', (customer_id, invoice_id, *medicines))

    if paid > 0:
        _insert_payment(cursor, invoice_id, paid, 'Cash' if on_credit else data.get('paymentMethod') or 'Cash',
                        notes='POS Sale Payment' if pos and not on_credit else 'Initial payment at invoice creation')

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


def amount_due(cursor, invoice):
    if invoice['status'] in ('Paid', 'Returned'):
        return Decimal('0.00')
    return money(invoice['total']) - money(invoice['returnedAmount'] or 0) - amount_paid(cursor, invoice['id'])


def record_payment(cursor, data):
    """Record a payment against an invoice. Returns (payment id, new invoice status)."""
    invoice = _get_invoice(cursor, data.get('invoiceId'))
    if invoice['status'] in ('Paid', 'Returned'):
        raise BusinessError(f"This invoice is already {invoice['status'].lower()}")

    amount = money(positive(data.get('amount'), 'Amount'))
    balance = amount_due(cursor, invoice)
    if amount <= 0 or amount > balance:
        raise BusinessError(f'Amount must be between 0.01 and the balance due ({balance})')

    payment_id = _insert_payment(cursor, invoice['id'], amount, data.get('method') or 'Cash',
                                 data.get('reference'), data.get('notes'))
    status = 'Paid' if amount == balance else 'Partial'
    cursor.execute('UPDATE Invoices SET status = ?, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                   (status, invoice['id']))
    return payment_id, status


# ==================== UDHAAR KHATA ====================

def open_invoices(cursor, customer_id):
    """The customer's invoices with something left to pay, oldest first."""
    rows = cursor.execute('''
        SELECT * FROM Invoices WHERE customerId = ? AND status NOT IN ('Paid', 'Returned')
        ORDER BY DATE(invoiceDate), createdAt, rowid
    ''', (customer_id,)).fetchall()
    return [(row, due) for row in rows if (due := amount_due(cursor, row)) > 0]


def receive_khata_payment(cursor, customer_id, data):
    """Use one payment to settle the customer's invoices, oldest first. Returns what is still due."""
    invoices = open_invoices(cursor, customer_id)
    total_due = sum((due for _, due in invoices), Decimal(0))
    amount = money(positive(data.get('amount'), 'Amount'))
    if amount <= 0 or amount > total_due:
        raise BusinessError(f'Amount must be between 0.01 and the total udhaar ({total_due})')
    left = amount
    for invoice, due in invoices:
        if left <= 0:
            break
        part = min(due, left)
        record_payment(cursor, {'invoiceId': invoice['id'], 'amount': part, 'method': data.get('method'),
                                'reference': data.get('reference'), 'notes': data.get('notes') or 'Udhaar payment'})
        left -= part
    return total_due - amount


def add_old_due(cursor, data):
    """Udhaar from before this app. Kept as an invoice without items, and not counted as a sale."""
    amount = money(positive(data.get('amount'), 'Amount'))
    if amount <= 0:
        raise BusinessError('Amount must be more than 0')
    customer_id = data.get('customerId')
    if not cursor.execute('SELECT 1 FROM Customers WHERE id = ? AND isActive = 1', (customer_id,)).fetchone():
        raise BusinessError('Select a customer')
    try:
        day = date.fromisoformat(data.get('date') or date.today().isoformat()).isoformat()
    except (TypeError, ValueError):
        raise BusinessError('Enter a valid date')
    n = cursor.execute("SELECT COUNT(*) FROM Invoices WHERE kind = 'opening'").fetchone()[0] + 1
    invoice_id = str(uuid.uuid4())
    cursor.execute('''
        INSERT INTO Invoices (id, invoiceNo, customerId, invoiceDate, status, notes, subtotal, total, kind)
        VALUES (?, ?, ?, ?, 'Pending', ?, ?, ?, 'opening')
    ''', (invoice_id, f'UDHAAR-{n:04d}', customer_id, day, data.get('notes') or 'Old udhaar',
          float(amount), float(amount)))
    return invoice_id


def khata_summary(cursor):
    """Customers who owe money, largest amount first."""
    totals = {}
    for row in cursor.execute('''
        SELECT i.customerId, i.invoiceDate, c.name, c.phone,
               i.total - COALESCE(i.returnedAmount, 0)
               - COALESCE((SELECT SUM(amount) FROM Payments WHERE invoiceId = i.id), 0) as due
        FROM Invoices i JOIN Customers c ON i.customerId = c.id
        WHERE i.status NOT IN ('Paid', 'Returned')
        ORDER BY DATE(i.invoiceDate)
    ''').fetchall():
        due = money(row['due'])
        if due <= 0:
            continue
        entry = totals.setdefault(row['customerId'], {
            'customerId': row['customerId'], 'name': row['name'], 'phone': row['phone'],
            'since': row['invoiceDate'], 'bills': 0, 'due': Decimal(0),
        })
        entry['bills'] += 1
        entry['due'] += due
    return [{**entry, 'due': float(entry['due'])}
            for entry in sorted(totals.values(), key=lambda e: -e['due'])]


def khata_ledger(cursor, customer_id):
    """Every bill, payment and return of one customer, with the balance after each."""
    customer = cursor.execute('SELECT id, name, phone FROM Customers WHERE id = ?', (customer_id,)).fetchone()
    if not customer:
        raise BusinessError('Customer not found', 404)
    entries = []
    for row in cursor.execute('''
        SELECT 1 as step, createdAt, invoiceDate as date, invoiceNo, total as amount, kind as detail
        FROM Invoices WHERE customerId = :id
        UNION ALL
        SELECT 2, r.createdAt, r.returnDate, i.invoiceNo, -r.totalAmount, 'return'
        FROM Returns r JOIN Invoices i ON r.invoiceId = i.id
        WHERE i.customerId = :id AND r.status = 'Approved'
        UNION ALL
        SELECT 3, p.createdAt, p.createdAt, i.invoiceNo, -p.amount, p.method
        FROM Payments p JOIN Invoices i ON p.invoiceId = i.id WHERE i.customerId = :id
        ORDER BY createdAt, step
    ''', {'id': customer_id}).fetchall():
        kind = {1: 'opening' if row['detail'] == 'opening' else 'bill', 2: 'return',
                3: 'payment' if row['amount'] <= 0 else 'refund'}[row['step']]
        entries.append({'date': row['date'], 'type': kind, 'invoiceNo': row['invoiceNo'],
                        'method': row['detail'] if row['step'] == 3 else None, 'amount': row['amount']})

    # Older versions did not record every payment and refund. Add what is missing, so
    # that the balance ends at what the customer really owes.
    for invoice in cursor.execute('SELECT * FROM Invoices WHERE customerId = ?', (customer_id,)).fetchall():
        own = [e for e in entries if e['invoiceNo'] == invoice['invoiceNo']]
        missing = amount_due(cursor, invoice) - sum(money(e['amount']) for e in own)
        if missing:
            entries.insert(entries.index(own[-1]) + 1, {
                **own[-1], 'type': 'payment' if missing < 0 else 'refund', 'method': 'Not recorded',
                'amount': float(missing)})

    balance = Decimal(0)
    for entry in entries:
        balance += money(entry['amount'])
        entry['balance'] = float(balance)
    due = sum((due for _, due in open_invoices(cursor, customer_id)), Decimal(0))
    return {'customer': dict(customer), 'due': float(due), 'entries': entries}


# ==================== RETURNS ====================

def create_return(cursor, data, return_id=None):
    """
    Take back some or all items of an invoice. Returns the return id.

    The value of the items first reduces what the customer still owes. Only
    money already paid beyond that is refunded.
    """
    invoice = _get_invoice(cursor, data.get('invoiceId'))
    if invoice['kind'] == 'opening':
        raise BusinessError('Old udhaar has no items to return')
    rows = {row['id']: row for row in cursor.execute(
        'SELECT * FROM InvoiceItems WHERE invoiceId = ? ORDER BY id', (invoice['id'],)).fetchall()}
    left_of = {key: Decimal(str(row['quantity'])) - Decimal(str(row['returnedQty'] or 0)) for key, row in rows.items()}

    requested = data.get('items')
    if requested is None:  # everything that is left
        requested = [{'invoiceItemId': key, 'quantity': left} for key, left in left_of.items() if left > 0]
    if not requested:
        raise BusinessError('Nothing left to return on this invoice' if data.get('items') is None
                            else 'Select at least one item to return')

    returning = {}
    for item in requested:
        key = item.get('invoiceItemId')
        if key not in rows or key in returning:
            raise BusinessError('Item is not on this invoice')
        quantity = positive(item.get('quantity'), 'Quantity')
        if item.get('loose'):  # counted in single tablets
            quantity /= rows[key]['packSize'] or 1
        quantity = quantity.quantize(FINE)
        if abs(quantity - left_of[key]) < Decimal('0.001'):
            quantity = left_of[key]  # everything, without a rounding remainder
        if quantity > left_of[key]:
            raise BusinessError(f"Only {round(left_of[key], 3).normalize():f} of {rows[key]['description']} can be returned")
        returning[key] = (quantity, bool(item.get('restock', True)))

    # Items are worth their price with the bill's discount and tax applied
    total, before = money(invoice['total']), money(invoice['returnedAmount'] or 0)
    remaining = total - before
    everything = all(left_of[key] == returning.get(key, (Decimal(0),))[0] for key in rows)
    if everything:
        value = remaining
    else:
        goods = sum(Decimal(str(rows[key]['price'])) * quantity for key, (quantity, _) in returning.items())
        subtotal = Decimal(str(invoice['subtotal'] or 0))
        value = min(money(goods * total / subtotal) if subtotal else Decimal(0), remaining)

    # Some older paid invoices have no payment entry
    paid = remaining if invoice['status'] == 'Paid' else amount_paid(cursor, invoice['id'])
    refund = max(paid - (remaining - value), Decimal(0))
    due = remaining - value - (paid - refund)

    return_id = return_id or str(uuid.uuid4())
    refund_method = (data.get('refundMethod') or 'Cash') if refund else None
    cursor.execute('''
        INSERT INTO Returns (id, invoiceId, returnDate, reason, status, refundAmount, totalAmount, refundMethod, notes)
        VALUES (?, ?, CURRENT_TIMESTAMP, ?, 'Approved', ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET status = 'Approved', refundAmount = excluded.refundAmount,
            totalAmount = excluded.totalAmount, refundMethod = excluded.refundMethod, updatedAt = CURRENT_TIMESTAMP
    ''', (return_id, invoice['id'], data.get('reason'), float(refund), float(value), refund_method, data.get('notes')))

    for key, (quantity, restock) in returning.items():
        row = rows[key]
        # Old invoices never took stock out, so there is nothing to put back
        restock = restock and bool(invoice['stockDeducted'])
        cursor.execute('''
            INSERT INTO ReturnItems (id, returnId, productId, quantity, invoiceItemId, restocked)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (str(uuid.uuid4()), return_id, row['productId'], float(quantity), key, int(restock)))
        cursor.execute('''
            UPDATE InvoiceItems SET returnedQty = ROUND(COALESCE(returnedQty, 0) + ?, 6),
            restockedQty = ROUND(COALESCE(restockedQty, 0) + ?, 6) WHERE id = ?
        ''', (float(quantity), float(quantity if restock else 0), key))
        if restock:
            put_stock(cursor, row['productId'], quantity, row['batchId'])
            log_movement(cursor, row['productId'], 'in', quantity, 'Return', invoice['invoiceNo'], 'return',
                         row['batchId'])

    if refund > 0:
        _insert_payment(cursor, invoice['id'], -refund, f'Refund ({refund_method})', notes='Refund for return')

    points = invoice['loyaltyPointsEarned'] or 0
    points_back = points if everything or not total else int(points * value / total)
    if invoice['customerId']:
        cursor.execute('''
            UPDATE Customers SET loyaltyPoints = MAX(loyaltyPoints - ?, 0),
            totalSpent = MAX(totalSpent - ?, 0), updatedAt = CURRENT_TIMESTAMP WHERE id = ?
        ''', (points_back, float(value), invoice['customerId']))

    if everything:
        status = 'Returned'
    elif invoice['status'] == 'Paid' or due <= 0:
        status = 'Paid'
    else:
        status = invoice['status']
    cursor.execute('''
        UPDATE Invoices SET status = ?, returnedAmount = ?, loyaltyPointsEarned = ?,
        updatedAt = CURRENT_TIMESTAMP WHERE id = ?
    ''', (status, float(before + value), points - points_back, invoice['id']))
    return return_id


def approve_return(cursor, return_id):
    """Finish a whole-invoice return that an older version left as Pending."""
    ret = cursor.execute('SELECT * FROM Returns WHERE id = ?', (return_id,)).fetchone()
    if not ret:
        raise BusinessError('Return not found', 404)
    if ret['status'] != 'Pending':
        raise BusinessError('This return is already processed')
    create_return(cursor, {'invoiceId': ret['invoiceId']}, return_id)


# ==================== DELETING ====================

# Table -> places that refer to it. Records in use are hidden, so old bills stay intact.
REFERENCES = {
    'Products': [('InvoiceItems', 'productId'), ('POItems', 'productId'),
                 ('ReturnItems', 'productId'), ('StockMovements', 'productId'), ('PurchaseItems', 'productId')],
    'Customers': [('Invoices', 'customerId'), ('Subscriptions', 'customerId'),
                  ('LoyaltyRewards', 'customerId')],
    'Suppliers': [('PurchaseOrders', 'supplierId'), ('Purchases', 'supplierId')],
    'Vendors': [('Expenses', 'vendorId')],
}


def delete_record(cursor, table, record_id):
    if not cursor.execute(f'SELECT 1 FROM {table} WHERE id = ? AND isActive = 1', (record_id,)).fetchone():
        raise BusinessError('Record not found', 404)
    if table == 'Customers' and open_invoices(cursor, record_id):
        raise BusinessError('This customer still has udhaar. Settle it before deleting.')
    in_use = any(cursor.execute(f'SELECT 1 FROM {other} WHERE {column} = ? LIMIT 1', (record_id,)).fetchone()
                 for other, column in REFERENCES[table])
    if not in_use:
        cursor.execute(f'DELETE FROM {table} WHERE id = ?', (record_id,))
        return
    # Free the SKU and barcode so they can be used for a new product
    extra = ', sku = NULL, barcode = NULL' if table == 'Products' else ''
    cursor.execute(f'UPDATE {table} SET isActive = 0{extra}, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                   (record_id,))
