"""GST report, prescription register, day close and refill reminders."""

import re
from datetime import date
from decimal import Decimal

try:
    from . import sales
    from .errors import BusinessError
except ImportError:
    import sales
    from errors import BusinessError


def local_day(column):
    """SQL for the shop's own calendar day. Times are stored in UTC, plain dates are already local."""
    return f"CASE WHEN LENGTH({column}) = 10 THEN {column} ELSE DATE({column}, 'localtime') END"


def _month(value):
    value = value or date.today().strftime('%Y-%m')
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', value):
        raise BusinessError('Choose a month')
    return value


def _day(value):
    try:
        return date.fromisoformat(value or date.today().isoformat()).isoformat()
    except (TypeError, ValueError):
        raise BusinessError('Enter a valid date')


# ==================== GST ====================

def _split(tax):
    """Half CGST and half SGST. An odd paisa goes to SGST."""
    tax = sales.money(tax)
    cgst = sales.money(abs(tax) / 2 - Decimal('0.0001'))
    cgst = cgst if tax >= 0 else -cgst
    return {'cgst': float(cgst), 'sgst': float(tax - cgst), 'tax': float(tax)}


def gst_report(cursor, month):
    """Sales and returns of a month by bill, by rate and by HSN code, and the GST paid on purchases."""
    month = _month(month)
    day, return_day = local_day('i.invoiceDate'), local_day('r.returnDate')
    rows = [dict(row) for row in cursor.execute(f'''
        SELECT 'Bill' as type, {day} as date, i.invoiceNo, c.name as customer, c.gstin,
               ii.hsn, ii.gstRate as rate, ii.quantity, ii.taxable, ii.gstAmount as tax
        FROM InvoiceItems ii JOIN Invoices i ON ii.invoiceId = i.id LEFT JOIN Customers c ON i.customerId = c.id
        WHERE i.taxInclusive = 1 AND strftime('%Y-%m', {day}) = :month
        UNION ALL
        SELECT 'Return', {return_day}, i.invoiceNo, c.name, c.gstin, ii.hsn, ii.gstRate, -ri.quantity,
               -ii.taxable * ri.quantity / ii.quantity, -ii.gstAmount * ri.quantity / ii.quantity
        FROM ReturnItems ri JOIN Returns r ON ri.returnId = r.id JOIN InvoiceItems ii ON ri.invoiceItemId = ii.id
        JOIN Invoices i ON ii.invoiceId = i.id LEFT JOIN Customers c ON i.customerId = c.id
        WHERE i.taxInclusive = 1 AND r.status = 'Approved' AND strftime('%Y-%m', {return_day}) = :month
        ORDER BY 2, 3
    ''', {'month': month}).fetchall()]

    def group(source, *keys):
        groups = {}
        for row in source:
            key = tuple(row[k] for k in keys)
            entry = groups.setdefault(key, {**dict(zip(keys, key)), 'quantity': Decimal(0),
                                            'taxable': Decimal(0), 'tax': Decimal(0)})
            for column in ('quantity', 'taxable', 'tax'):
                entry[column] += Decimal(str(row[column] or 0))
        return [{**e, 'quantity': float(round(e['quantity'], 3)), 'taxable': float(sales.money(e['taxable'])),
                 **_split(e['tax'])} for e in groups.values()]

    bought = [dict(row) for row in cursor.execute('''
        SELECT p.billDate as date, p.billNo, s.name as supplier, s.gstin, pi.gstRate as rate,
               pi.quantity, pi.taxable, pi.gstAmount as tax
        FROM PurchaseItems pi JOIN Purchases p ON pi.purchaseId = p.id JOIN Suppliers s ON p.supplierId = s.id
        WHERE strftime('%Y-%m', p.billDate) = ? ORDER BY p.billDate, p.billNo
    ''', (month,)).fetchall()]
    without = cursor.execute(f'''
        SELECT COUNT(*) FROM Invoices i WHERE taxInclusive = 0 AND kind = 'sale' AND strftime('%Y-%m', {day}) = ?
    ''', (month,)).fetchone()[0]
    return {
        'month': month,
        'bills': group(rows, 'type', 'date', 'invoiceNo', 'customer', 'gstin', 'rate'),
        'rates': sorted(group(rows, 'rate'), key=lambda e: e['rate']),
        'hsn': sorted(group(rows, 'hsn', 'rate'), key=lambda e: (e['hsn'] or '', e['rate'])),
        'purchases': group(bought, 'date', 'billNo', 'supplier', 'gstin', 'rate'),
        'billsWithoutGst': without,
    }


# ==================== PRESCRIPTION REGISTER ====================

def prescription_register(cursor, month):
    day = local_day('i.invoiceDate')
    return [dict(row) for row in cursor.execute(f'''
        SELECT {day} as date, i.invoiceNo, COALESCE(i.patientName, c.name) as patient, i.doctorName as doctor,
               ii.description as medicine, ii.batchNo, ii.expiryDate, ii.quantity, ii.returnedQty, ii.packSize,
               ii.looseUnit, p.unit, p.manufacturer, ii.rx = 2 as h1
        FROM InvoiceItems ii JOIN Invoices i ON ii.invoiceId = i.id JOIN Products p ON ii.productId = p.id
        LEFT JOIN Customers c ON i.customerId = c.id
        WHERE ii.rx > 0 AND strftime('%Y-%m', {day}) = ? ORDER BY 1, i.createdAt, ii.id
    ''', (_month(month),)).fetchall()]


# ==================== REFILL REMINDERS ====================

def refills(cursor):
    """Customers whose medicine runs out within 3 days, or already has."""
    return [dict(row) for row in cursor.execute('''
        SELECT i.id, i.invoiceNo, i.refillDate, c.name, c.phone,
               (SELECT GROUP_CONCAT(name, ', ') FROM (
                    SELECT DISTINCT p.name FROM InvoiceItems ii JOIN Products p ON ii.productId = p.id
                    WHERE ii.invoiceId = i.id AND (ii.rx > 0 OR COALESCE(p.genericName, '') != ''))) as medicines
        FROM Invoices i JOIN Customers c ON i.customerId = c.id
        WHERE i.refillDone = 0 AND i.refillDate <= DATE('now', 'localtime', '+3 days') AND i.status != 'Returned'
        ORDER BY i.refillDate
    ''').fetchall()]


def finish_refill(cursor, invoice_id):
    cursor.execute('UPDATE Invoices SET refillDone = 1 WHERE id = ?', (invoice_id,))


# ==================== DAY CLOSE ====================

def day_summary(cursor, day):
    day = _day(day)
    sale = cursor.execute(f'''
        SELECT COUNT(*) as bills, COALESCE(SUM(total), 0) as total FROM Invoices
        WHERE kind = 'sale' AND {local_day('invoiceDate')} = ?
    ''', (day,)).fetchone()

    received, refunds, old_dues = {}, Decimal(0), Decimal(0)
    paid_today = Decimal(0)
    for row in cursor.execute(f'''
        SELECT p.amount, p.method, i.kind, {local_day('i.invoiceDate')} as billDay
        FROM Payments p LEFT JOIN Invoices i ON p.invoiceId = i.id WHERE {local_day('p.createdAt')} = ?
    ''', (day,)).fetchall():
        amount = sales.money(row['amount'])
        refund = re.fullmatch(r'Refund \((.*)\)', row['method'] or '')
        method = refund.group(1) if refund else row['method'] or 'Cash'
        received[method] = received.get(method, Decimal(0)) + amount
        if amount < 0:
            refunds -= amount
        elif row['kind'] == 'sale' and row['billDay'] == day:
            paid_today += amount
        else:
            old_dues += amount

    def paid_out(table, column, amount, where=''):
        return sales.money(cursor.execute(f'''
            SELECT COALESCE(SUM({amount}), 0) FROM {table} WHERE {local_day(column)} = ? {where}
        ''', (day,)).fetchone()[0])
    expenses = paid_out('Expenses', 'expenseDate', 'totalAmount', "AND paymentMethod = 'Cash' AND status = 'Paid'")
    suppliers = paid_out('SupplierPayments', 'createdAt', 'amount', "AND method = 'Cash'")

    close = cursor.execute('SELECT * FROM DayCloses WHERE day = ?', (day,)).fetchone()
    previous = cursor.execute('SELECT countedCash - withdrawn FROM DayCloses WHERE day < ? ORDER BY day DESC LIMIT 1',
                              (day,)).fetchone()
    return {
        'day': day, 'bills': sale['bills'], 'sales': float(sales.money(sale['total'])),
        'received': {method: float(amount) for method, amount in sorted(received.items())},
        'refunds': float(refunds), 'oldDues': float(old_dues),
        'udhaar': float(max(sales.money(sale['total']) - paid_today, Decimal(0))),
        'cashExpenses': float(expenses), 'cashToSuppliers': float(suppliers),
        # Cash that should have been added to the drawer today
        'cashChange': float(received.get('Cash', Decimal(0)) - expenses - suppliers),
        'openingCash': close['openingCash'] if close else round(previous[0], 2) if previous else 0,
        'close': dict(close) if close else None,
    }


def close_day(cursor, data, user_name):
    summary = day_summary(cursor, data.get('day'))
    if summary['day'] > date.today().isoformat():
        raise BusinessError('This day is still to come')
    opening = sales.money(sales.number(data.get('openingCash') or 0, 'Opening cash'))
    if data.get('countedCash') in (None, ''):
        raise BusinessError('Count the cash and enter it')
    counted = sales.money(sales.number(data['countedCash'], 'Counted cash'))
    withdrawn = sales.money(sales.number(data.get('withdrawn') or 0, 'Cash taken out', maximum=counted))
    expected = opening + sales.money(summary['cashChange'])
    cursor.execute('''
        INSERT INTO DayCloses (day, openingCash, expectedCash, countedCash, withdrawn, notes, closedBy)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(day) DO UPDATE SET openingCash = excluded.openingCash, expectedCash = excluded.expectedCash,
            countedCash = excluded.countedCash, withdrawn = excluded.withdrawn, notes = excluded.notes,
            closedBy = excluded.closedBy, updatedAt = CURRENT_TIMESTAMP
    ''', (summary['day'], float(opening), float(expected), float(counted), float(withdrawn),
          data.get('notes'), user_name))


def day_history(cursor):
    return [dict(row) for row in cursor.execute('SELECT * FROM DayCloses ORDER BY day DESC LIMIT 31').fetchall()]
