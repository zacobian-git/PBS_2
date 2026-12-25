"""Creating and changing products, and importing them from Excel or CSV."""

import csv
import io
import sqlite3
import uuid
import zipfile
from datetime import date, datetime

try:
    from . import sales
    from .errors import BusinessError
except ImportError:
    import sales
    from errors import BusinessError

MAX_IMPORT_ROWS = 5000
TEXT_FIELDS = ('category', 'unit', 'genericName', 'manufacturer', 'rack', 'hsn', 'looseUnit')
FLAG_FIELDS = ('prescriptionRequired', 'scheduleH1')


def _whole(value, label, minimum, maximum):
    result = sales.number(value or minimum, label, minimum, maximum)
    if result != int(result):
        raise BusinessError(f'{label} must be a whole number')
    return int(result)


def _values(data, old=None):
    """Checked column values of a product form. Fields the form does not send keep their old value."""
    old = dict(old) if old else {}

    def field(key, default=None):
        return data[key] if key in data else old.get(key, default)

    if not (data.get('name') or '').strip():
        raise BusinessError('Product name required')
    values = {
        'name': data['name'].strip(),
        'price': float(sales.number(data.get('price'), 'Price')),
        'cost': float(sales.number(data.get('cost') or 0, 'Cost')),
        'minStock': float(sales.number(data.get('minStock', 10), 'Minimum stock')),
        'mrp': float(sales.number(field('mrp') or 0, 'MRP')),
        'gstRate': float(sales.number(field('gstRate') or 0, 'GST %', maximum=100)),
        'packSize': _whole(field('packSize'), 'Pack size', 1, 500),
        'offerBuy': _whole(field('offerBuy'), 'Offer', 0, 100),
        'offerFree': _whole(field('offerFree'), 'Offer', 0, 100),
        **{key: field(key) for key in TEXT_FIELDS},
        **{key: int(bool(field(key))) for key in FLAG_FIELDS},
    }
    values['unit'] = values['unit'] or 'Pieces'
    if values['mrp'] and values['price'] > values['mrp']:
        raise BusinessError('Selling price cannot be more than the MRP')
    if bool(values['offerBuy']) != bool(values['offerFree']):
        raise BusinessError('Fill both numbers of the offer, for example 2 + 1 free')
    if values['packSize'] > 1:
        values['looseUnit'] = values['looseUnit'] or 'Piece'
    if values['scheduleH1']:
        values['prescriptionRequired'] = 1
    return values


def _next_sku(cursor, name, category):
    def code(text, length):  # a barcode can hold only English letters and numbers
        return ''.join(c for c in text.upper() if c.isascii() and c.isalnum())[:length]

    prefix = (code(name, 3) or 'ITM') + code(category or '', 2)
    used = {row[0] for row in cursor.execute('SELECT sku FROM Products WHERE substr(sku, 1, ?) = ?',
                                             (len(prefix), prefix)).fetchall()}
    n = 1
    while f'{prefix}{n:04d}' in used:
        n += 1
    return f'{prefix}{n:04d}'


def create_product(cursor, data):
    values = _values(data)
    stock = float(sales.number(data.get('stock') or 0, 'Stock'))
    product_id = str(uuid.uuid4())
    sku = data.get('sku') or _next_sku(cursor, values['name'], values['category'])
    values.update(id=product_id, stock=stock, sku=sku, barcode=data.get('barcode') or sku)
    try:
        cursor.execute(f"INSERT INTO Products ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                       tuple(values.values()))
    except sqlite3.IntegrityError:
        raise BusinessError('SKU or barcode already exists')
    if stock > 0:
        sales.add_to_batch(cursor, product_id, data.get('batchNo'), data.get('expiryDate'), stock)
    return product_id


def update_product(cursor, product_id, data):
    old = cursor.execute('SELECT * FROM Products WHERE id = ? AND isActive = 1', (product_id,)).fetchone()
    if not old:
        raise BusinessError('Product not found', 404)
    values = _values(data, old)
    values['sku'] = data.get('sku') or None
    # The form has no barcode field: keep the barcode, unless it was just the SKU
    values['barcode'] = data.get('barcode') or (values['sku'] if old['barcode'] == old['sku'] else old['barcode'])
    try:
        cursor.execute(f"UPDATE Products SET {', '.join(f'{key} = ?' for key in values)}, "
                       'updatedAt = CURRENT_TIMESTAMP WHERE id = ?', (*values.values(), product_id))
    except sqlite3.IntegrityError:
        raise BusinessError('SKU or barcode already exists')
    sales.set_stock_total(cursor, product_id, sales.number(data.get('stock') or 0, 'Stock'))


# ==================== IMPORT ====================

# Column headings accepted in the file, without spaces, dots and capitals
HEADINGS = {
    'name': ('name', 'productname', 'product', 'item', 'itemname', 'medicine', 'medicinename'),
    'category': ('category', 'group'),
    'unit': ('unit', 'uom'),
    'price': ('price', 'sellingprice', 'saleprice', 'rate', 'salerate'),
    'mrp': ('mrp',),
    'cost': ('cost', 'costprice', 'purchaseprice', 'purchaserate'),
    'stock': ('stock', 'qty', 'quantity', 'openingstock'),
    'minStock': ('minstock', 'minimumstock', 'reorderlevel'),
    'barcode': ('barcode', 'ean', 'sku', 'code'),
    'hsn': ('hsn', 'hsncode'),
    'gstRate': ('gst', 'gst%', 'gstrate', 'tax', 'tax%'),
    'genericName': ('salt', 'saltname', 'genericname', 'generic', 'composition'),
    'manufacturer': ('company', 'manufacturer', 'mfg', 'brand'),
    'rack': ('rack', 'shelf', 'location'),
    'batchNo': ('batch', 'batchno', 'batchnumber'),
    'expiryDate': ('expiry', 'exp', 'expirydate', 'expdate'),
    'packSize': ('packsize', 'pack', 'tabletsperstrip'),
}
LOOKUP = {heading: field for field, headings in HEADINGS.items() for heading in headings}
NUMBERS = {'price', 'mrp', 'cost', 'stock', 'minStock', 'gstRate', 'packSize'}


def _read_table(filename, content):
    if filename.lower().endswith('.xlsx'):
        from openpyxl import load_workbook
        try:
            sheet = load_workbook(io.BytesIO(content), read_only=True, data_only=True).worksheets[0]
            return list(sheet.iter_rows(values_only=True, max_row=MAX_IMPORT_ROWS + 2, max_col=50))
        except (zipfile.BadZipFile, KeyError, ValueError, IndexError):
            raise BusinessError('This Excel file could not be read. Save it again as .xlsx or .csv.')
    if filename.lower().endswith('.csv'):
        for encoding in ('utf-8-sig', 'cp1252'):
            try:
                return list(csv.reader(io.StringIO(content.decode(encoding), newline='')))
            except UnicodeDecodeError:
                continue
            except csv.Error:
                break
        raise BusinessError('This CSV file could not be read')
    raise BusinessError('Choose an .xlsx or .csv file')


def _import_expiry(value):
    """Accepts Excel dates, 2027-03, 03/2027, 03-27 and full dates."""
    if isinstance(value, (datetime, date)):
        return value.strftime('%Y-%m')
    text = str(value).strip()
    for pattern in ('%Y-%m', '%m/%Y', '%m-%Y', '%m/%y', '%m-%y', '%b-%y', '%b %Y', '%b-%Y',
                    '%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
        try:
            return datetime.strptime(text, pattern).strftime('%Y-%m')
        except ValueError:
            continue
    raise BusinessError(f'Expiry "{text[:20]}" is not clear. Write it like 03/2027')


def _import_text(value):
    if isinstance(value, float) and value == int(value):
        value = int(value)  # Excel gives a barcode as 8901234567890.0
    return str(value).strip()


def import_products(cursor, filename, content, preview):
    """Add the products of a file. Rows with a problem are skipped and reported."""
    rows = [row for row in _read_table(filename, content) if any(cell not in (None, '') for cell in row)]
    if not rows:
        raise BusinessError('The file is empty')
    if len(rows) > MAX_IMPORT_ROWS + 1:
        raise BusinessError(f'A file can have at most {MAX_IMPORT_ROWS} products')
    fields = [LOOKUP.get(''.join(str(cell or '').lower().replace('.', '').replace('_', '').split())) for cell in rows[0]]
    if 'name' not in fields or not ({'price', 'mrp'} & set(fields)):
        raise BusinessError('The first row must have the headings Name and Price')

    existing = {row[0].strip().lower() for row in cursor.execute('SELECT name FROM Products WHERE isActive = 1')}
    added, problems = 0, []
    for line, row in enumerate(rows[1:], start=2):
        data = {}
        for field, cell in zip(fields, row):
            if field and cell not in (None, '') and field not in data:
                data[field] = cell
        name = _import_text(data.get('name', ''))
        cursor.execute('SAVEPOINT import_row')
        try:
            if name.lower() in existing:
                raise BusinessError('Already in the product list')
            for field, value in data.items():
                if field in NUMBERS:
                    data[field] = str(value).replace(',', '').replace('₹', '').replace('%', '').strip()
                elif field == 'expiryDate':
                    data[field] = _import_expiry(value)
                else:
                    data[field] = _import_text(value)
            data.setdefault('price', data.get('mrp'))
            create_product(cursor, data)
            existing.add(name.lower())
            added += 1
        except BusinessError as error:
            cursor.execute('ROLLBACK TO import_row')
            problems.append({'row': line, 'name': name[:60], 'problem': str(error)})
        cursor.execute('RELEASE import_row')
    if preview:
        cursor.connection.rollback()
    return {'added': added, 'problems': problems[:100], 'problemCount': len(problems)}
