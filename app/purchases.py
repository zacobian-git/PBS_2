"""Goods bought from suppliers, what is owed to them, and what to order next."""

import math
import sqlite3
import uuid
from datetime import date
from decimal import Decimal

try:
    from . import sales
    from .errors import BusinessError
except ImportError:
    import sales
    from errors import BusinessError


def _get_supplier(cursor, supplier_id):
    supplier = cursor.execute('SELECT * FROM Suppliers WHERE id = ? AND isActive = 1', (supplier_id,)).fetchone()
    if not supplier:
        raise BusinessError('Select a supplier')
    return supplier


def _bill_date(value):
    try:
        return date.fromisoformat(value or date.today().isoformat()).isoformat()
    except (TypeError, ValueError):
        raise BusinessError('Enter a valid date')


def _insert(cursor, purchase):
    try:
        cursor.execute(f"INSERT INTO Purchases ({', '.join(purchase)}) VALUES ({', '.join('?' * len(purchase))})",
                       tuple(purchase.values()))
    except sqlite3.IntegrityError:
        raise BusinessError(f"Bill {purchase['billNo']} of this supplier is already entered")


def create_purchase(cursor, data):
    """Enter a supplier's bill: adds the stock, updates cost and prices, and records the payment."""
    supplier = _get_supplier(cursor, data.get('supplierId'))
    bill_no = (data.get('billNo') or '').strip()
    if not bill_no:
        raise BusinessError('Enter the bill number')
    if not isinstance(data.get('items'), list) or not data['items']:
        raise BusinessError('Add at least one item')

    lines = []
    for item in data['items']:
        product = cursor.execute('SELECT * FROM Products WHERE id = ? AND isActive = 1',
                                 (item.get('productId'),)).fetchone()
        if not product:
            raise BusinessError('A product on this bill no longer exists. Refresh and try again.')
        free = sales.number(item.get('free') or 0, 'Free quantity')
        quantity = sales.quantity_of(item.get('quantity'))
        rate = sales.number(item.get('cost') or 0, f"Rate of {product['name']}")
        lines.append({
            'product': product, 'item': item, 'quantity': quantity,
            'free': sales.quantity_of(free) if free else free,
            'rate': rate, 'amount': sales.money(quantity * rate),
            'gstRate': sales.number(item.get('gstRate') or 0, 'GST %', maximum=100),
        })

    subtotal = sum(line['amount'] for line in lines)
    discount = sales.money(sales.number(data.get('discount') or 0, 'Discount', maximum=subtotal))
    for line, taxable in zip(lines, sales.share(subtotal - discount, [line['amount'] for line in lines])):
        line['taxable'] = taxable
        line['gst'] = sales.money(taxable * line['gstRate'] / 100)
    gst = sum(line['gst'] for line in lines)
    total = subtotal - discount + gst
    paid = sales.money(sales.number(data.get('paid') or 0, 'Payment'))
    if paid > total:
        raise BusinessError(f'Payment is more than the bill total ({total})')

    purchase_id = str(uuid.uuid4())
    _insert(cursor, {
        'id': purchase_id, 'supplierId': supplier['id'], 'billNo': bill_no, 'billDate': _bill_date(data.get('billDate')),
        'subtotal': float(subtotal), 'discount': float(discount), 'gstAmount': float(gst), 'total': float(total),
        'notes': data.get('notes'),
    })

    # A GST shop gets the tax back as input credit, so it is not part of the cost
    gst_shop = cursor.execute('SELECT gstMode FROM Settings WHERE id = 1').fetchone()[0] == 'item'
    for line in lines:
        product, item, received = line['product'], line['item'], line['quantity'] + line['free']
        sales.put_stock(cursor, product['id'], received)
        batch_id = sales.add_to_batch(cursor, product['id'], item.get('batchNo'), item.get('expiryDate'), received)
        sales.log_movement(cursor, product['id'], 'in', received, 'Purchase', bill_no, 'purchase', batch_id)
        cursor.execute('''
            INSERT INTO PurchaseItems (purchaseId, productId, quantity, free, rate, gstRate, taxable, gstAmount, batchId)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (purchase_id, product['id'], float(line['quantity']), float(line['free']), float(line['rate']),
              float(line['gstRate']), float(line['taxable']), float(line['gst']), batch_id))

        cost = (line['taxable'] + (0 if gst_shop else line['gst'])) / received
        price = sales.number(item.get('price') or product['price'], 'Selling price')
        mrp = sales.number(item.get('mrp') or product['mrp'] or 0, 'MRP')
        if mrp and price > mrp:
            raise BusinessError(f"{product['name']}: selling price cannot be more than the MRP")
        cursor.execute('UPDATE Products SET cost = ?, price = ?, mrp = ?, updatedAt = CURRENT_TIMESTAMP WHERE id = ?',
                       (float(round(cost, 4)), float(price), float(mrp), product['id']))

    if paid > 0:
        _insert_payment(cursor, supplier['id'], paid, data.get('method'), purchase_id)
    return purchase_id


def add_opening_due(cursor, supplier_id, data):
    """What was owed to a supplier before this app."""
    _get_supplier(cursor, supplier_id)
    amount = sales.money(sales.positive(data.get('amount'), 'Amount'))
    n = cursor.execute("SELECT COUNT(*) FROM Purchases WHERE kind = 'opening'").fetchone()[0] + 1
    _insert(cursor, {'id': str(uuid.uuid4()), 'supplierId': supplier_id, 'billNo': f'OLD-{n:04d}',
                     'billDate': _bill_date(data.get('date')), 'subtotal': float(amount), 'total': float(amount),
                     'kind': 'opening', 'notes': data.get('notes')})


def delete_purchase(cursor, purchase_id):
    """Undo a wrongly entered bill. Not possible once its goods are sold."""
    purchase = cursor.execute('SELECT * FROM Purchases WHERE id = ?', (purchase_id,)).fetchone()
    if not purchase:
        raise BusinessError('Purchase not found', 404)
    for item in cursor.execute('SELECT * FROM PurchaseItems WHERE purchaseId = ?', (purchase_id,)).fetchall():
        received = Decimal(str(item['quantity'])) + Decimal(str(item['free']))
        for batch, quantity in sales.take_stock(cursor, item['productId'], received, batch_id=item['batchId']):
            sales.log_movement(cursor, item['productId'], 'out', quantity, 'Purchase deleted', purchase['billNo'],
                               'purchase', batch and batch['id'])
    cursor.execute('DELETE FROM SupplierPayments WHERE purchaseId = ?', (purchase_id,))
    cursor.execute('DELETE FROM PurchaseItems WHERE purchaseId = ?', (purchase_id,))
    cursor.execute('DELETE FROM Purchases WHERE id = ?', (purchase_id,))


def list_purchases(cursor):
    purchases = [dict(row, items=[]) for row in cursor.execute('''
        SELECT p.*, s.name as supplierName FROM Purchases p JOIN Suppliers s ON p.supplierId = s.id
        WHERE p.kind = 'purchase' ORDER BY p.billDate DESC, p.createdAt DESC, p.rowid DESC
    ''').fetchall()]
    by_id = {purchase['id']: purchase for purchase in purchases}
    for row in cursor.execute('''
        SELECT pi.*, p.name, p.unit, b.batchNo, b.expiryDate FROM PurchaseItems pi
        JOIN Products p ON pi.productId = p.id LEFT JOIN ProductBatches b ON pi.batchId = b.id ORDER BY pi.id
    ''').fetchall():
        by_id[row['purchaseId']]['items'].append(dict(row))
    return purchases


# ==================== SUPPLIER DUES ====================

def _insert_payment(cursor, supplier_id, amount, method, purchase_id=None, reference=None):
    cursor.execute('''
        INSERT INTO SupplierPayments (id, supplierId, purchaseId, amount, method, reference) VALUES (?, ?, ?, ?, ?, ?)
    ''', (str(uuid.uuid4()), supplier_id, purchase_id, float(amount), method or 'Cash', reference))


def supplier_dues(cursor):
    rows = cursor.execute('''
        SELECT s.id, s.name, s.phone,
               COALESCE((SELECT SUM(total) FROM Purchases WHERE supplierId = s.id), 0) as bought,
               COALESCE((SELECT SUM(amount) FROM SupplierPayments WHERE supplierId = s.id), 0) as paid
        FROM Suppliers s WHERE s.isActive = 1 ORDER BY s.name
    ''').fetchall()
    return [{**dict(row), 'due': float(sales.money(row['bought']) - sales.money(row['paid']))} for row in rows]


def supplier_ledger(cursor, supplier_id):
    supplier = next((s for s in supplier_dues(cursor) if s['id'] == supplier_id), None)
    if not supplier:
        raise BusinessError('Supplier not found', 404)
    balance, entries = Decimal(0), []
    for row in cursor.execute('''
        SELECT 1 as step, createdAt, billDate as date, billNo as detail, total as amount, kind
        FROM Purchases WHERE supplierId = :id
        UNION ALL
        SELECT 2, createdAt, createdAt, method, -amount, 'payment' FROM SupplierPayments WHERE supplierId = :id
        ORDER BY createdAt, step
    ''', {'id': supplier_id}).fetchall():
        balance += sales.money(row['amount'])
        entries.append({'date': row['date'], 'type': row['kind'], 'detail': row['detail'],
                        'amount': row['amount'], 'balance': float(balance)})
    return {'supplier': supplier, 'entries': entries}


def pay_supplier(cursor, supplier_id, data):
    supplier = next((s for s in supplier_dues(cursor) if s['id'] == supplier_id), None)
    if not supplier:
        raise BusinessError('Supplier not found', 404)
    amount = sales.money(sales.positive(data.get('amount'), 'Amount'))
    due = sales.money(supplier['due'])
    if amount <= 0 or amount > due:
        raise BusinessError(f'Amount must be between 0.01 and what is due ({due})')
    _insert_payment(cursor, supplier_id, amount, data.get('method'), reference=data.get('reference'))


# ==================== ORDER LIST ====================

def order_list(cursor):
    """Products at or below their minimum stock, with the supplier they last came from."""
    result = []
    for row in cursor.execute('''
        SELECT p.id, p.name, p.unit, p.minStock, p.packSize, p.looseUnit,
               ROUND(p.stock - COALESCE((SELECT SUM(quantity) FROM ProductBatches
                                         WHERE productId = p.id AND expiryDate < ?), 0), 3) as stock,
               (SELECT pu.supplierId FROM PurchaseItems pi JOIN Purchases pu ON pi.purchaseId = pu.id
                WHERE pi.productId = p.id ORDER BY pi.id DESC LIMIT 1) as supplierId
        FROM Products p WHERE p.isActive = 1 ORDER BY p.name
    ''', (date.today().isoformat(),)).fetchall():
        if row['stock'] <= (row['minStock'] or 0):
            result.append({**dict(row), 'suggested': max(math.ceil(2 * (row['minStock'] or 0) - row['stock']), 1)})
    return result
