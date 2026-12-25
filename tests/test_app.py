"""Run with: python -m unittest discover tests"""

import hashlib
import http.server
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from app import backup, sales, updater  # noqa: E402
from app.database import get_db_path, init_database  # noqa: E402
from app.main import create_app  # noqa: E402

PASSWORD = 'dukaan-2026'


class AppTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.environ['PBS_DATA_DIR'] = folder.name
        self.addCleanup(os.environ.pop, 'PBS_DATA_DIR')
        self.app = create_app()
        self.api = self.app.test_client()
        self.api.post('/api/login', json={'username': 'admin', 'password': 'admin123'})
        self.api.post('/api/account/password', json={'currentPassword': 'admin123', 'newPassword': PASSWORD})

    def ok(self, method, url, /, **json):
        response = self.api.open(url, method=method, json=json or None)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.json

    def refused(self, status, method, url, /, client=None, **json):
        response = (client or self.api).open(url, method=method, json=json or None)
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        return response.json

    def product(self, name='Rice', stock=10, price=100, **extra):
        return self.ok('POST', '/api/products', name=name, price=price, cost=60, stock=stock, **extra)['product']['id']

    def customer(self):
        return self.ok('POST', '/api/customers', name='Ram')['customer']['id']

    def stock(self, product_id):
        return next(p['stock'] for p in self.ok('GET', '/api/products') if p['id'] == product_id)

    def sell(self, product, quantity=1, url='/api/pos/sale', **extra):
        return self.ok('POST', url, items=[{'productId': product, 'quantity': quantity}], **extra)

    def login_as(self, role):
        role_id = next(r['id'] for r in self.ok('GET', '/api/roles') if r['name'] == role)
        self.ok('POST', '/api/users', username=role, password=PASSWORD, fullName=role, roleId=role_id)
        client = self.app.test_client()
        response = client.post('/api/login', json={'username': role, 'password': PASSWORD})
        self.assertEqual(response.status_code, 200)
        return client


class SecurityTest(AppTest):
    def test_every_api_route_needs_login(self):
        visitor = self.app.test_client()
        public = {'/api/login', '/api/logout', '/api/health'}
        checked = 0
        for rule in self.app.url_map.iter_rules():
            if not rule.rule.startswith('/api/') or rule.rule in public:
                continue
            url = rule.rule
            for argument in rule.arguments:
                url = url.replace(f'<{argument}>', 'x').replace(f'<path:{argument}>', 'x')
            for method in rule.methods - {'HEAD', 'OPTIONS'}:
                with self.subTest(method=method, url=url):
                    self.refused(401, method, url, client=visitor)
                checked += 1
        self.assertGreater(checked, 50)

    def test_project_files_are_not_served(self):
        for path in ('/data/database.db', '/data/secret_key', '/app/main.py', '/static/../app/main.py'):
            self.assertEqual(self.api.get(path).status_code, 404, path)

    def test_role_header_is_ignored(self):
        cashier = self.login_as('cashier')
        response = cashier.get('/api/users?role=admin', headers={'X-User-Role': 'admin'})
        self.assertEqual(response.status_code, 403)

    def test_role_limits(self):
        product = self.product()
        for role, allowed, denied in (
            ('cashier', [('GET', '/api/products')],
             [('DELETE', f'/api/products/{product}'), ('GET', '/api/staff'), ('GET', '/api/expenses'),
              ('POST', '/api/settings'), ('POST', '/api/reset-database')]),
            ('warehouse', [('GET', '/api/products')],
             [('DELETE', f'/api/products/{product}'), ('PUT', f'/api/products/{product}'), ('POST', '/api/pos/sale')]),
            ('accountant', [('GET', '/api/expenses'), ('GET', '/api/staff')],
             [('DELETE', f'/api/products/{product}'), ('POST', '/api/users'), ('POST', '/api/reset-database')]),
            ('manager', [('GET', '/api/users')],
             [('POST', '/api/users'), ('POST', '/api/users/x/change-password'), ('POST', '/api/reset-database')]),
        ):
            client = self.login_as(role)
            for method, url in allowed:
                self.assertEqual(client.open(url, method=method).status_code, 200, (role, url))
            for method, url in denied:
                self.refused(403, method, url, client=client, any=1)

    def test_password_hash_never_leaves_the_server(self):
        for url in ('/api/users', '/api/me'):
            self.assertNotIn('scrypt', self.api.get(url).get_data(as_text=True))

    def test_default_password_must_be_changed(self):
        self.ok('POST', '/api/reset-database', adminPassword=PASSWORD)
        client = self.app.test_client()
        login = client.post('/api/login', json={'username': 'admin', 'password': 'admin123'})
        self.assertTrue(login.json['mustChangePassword'])
        self.refused(403, 'GET', '/api/customers', client=client)
        self.refused(400, 'POST', '/api/account/password', client=client,
                     currentPassword='admin123', newPassword='admin123')

    def test_reset_checks_password_and_clears_data(self):
        self.product()
        self.refused(403, 'POST', '/api/reset-database', adminPassword='wrong')
        self.assertEqual(len(self.ok('GET', '/api/products')), 1)
        self.ok('POST', '/api/reset-database', adminPassword=PASSWORD)
        self.refused(401, 'GET', '/api/products')  # old session is gone

    def test_login_locks_after_wrong_passwords(self):
        visitor = self.app.test_client()
        for _ in range(5):
            self.refused(401, 'POST', '/api/login', client=visitor, username='admin', password='wrong')
        self.refused(429, 'POST', '/api/login', client=visitor, username='admin', password=PASSWORD)

    def test_password_change_and_delete_end_sessions(self):
        cashier = self.login_as('cashier')
        user_id = next(u['id'] for u in self.ok('GET', '/api/users') if u['username'] == 'cashier')
        self.ok('POST', f'/api/users/{user_id}/change-password', newPassword='another-pass')
        self.refused(401, 'GET', '/api/products', client=cashier)
        cashier.post('/api/login', json={'username': 'cashier', 'password': 'another-pass'})
        self.ok('DELETE', f'/api/users/{user_id}')
        self.refused(401, 'GET', '/api/products', client=cashier)

    def test_last_admin_is_protected(self):
        me = self.ok('GET', '/api/me')['user']
        cashier_role = next(r['id'] for r in self.ok('GET', '/api/roles') if r['name'] == 'cashier')
        self.refused(400, 'DELETE', f"/api/users/{me['id']}")
        self.refused(400, 'PUT', f"/api/users/{me['id']}", username='admin', roleId=cashier_role)

    def test_logout(self):
        self.ok('POST', '/api/logout')
        self.refused(401, 'GET', '/api/me')


class BillingTest(AppTest):
    def test_pos_and_invoice_both_reduce_stock(self):
        rice = self.product()
        self.sell(rice, 2)
        self.sell(rice, 3, '/api/invoices', customerId=self.customer())
        self.assertEqual(self.stock(rice), 5)
        self.assertEqual(len(self.ok('GET', '/api/stock-movements')), 2)

    def test_refused_sale_changes_nothing(self):
        rice, dal = self.product(), self.product('Dal', stock=1)
        for items in (
            [{'productId': rice, 'quantity': 11}],
            [{'productId': rice, 'quantity': 6}, {'productId': rice, 'quantity': 6}],
            [{'productId': rice, 'quantity': 1}, {'productId': dal, 'quantity': 2}],
            [{'productId': rice, 'quantity': -1}],
            [{'productId': rice, 'quantity': 'NaN'}],
            [{'productId': 'x', 'quantity': 1}],
            [],
        ):
            self.refused(400, 'POST', '/api/pos/sale', items=items)
        self.refused(409, 'POST', '/api/pos/sale', items=[{'productId': rice, 'quantity': 1, 'price': 1}])
        self.assertEqual((self.stock(rice), self.stock(dal)), (10, 1))
        self.assertEqual(self.ok('GET', '/api/invoices'), [])

    def test_loose_quantity_sells_out_exactly(self):
        sugar = self.product('Sugar', stock=0.3)
        for _ in range(3):
            self.sell(sugar, 0.1)
        self.assertEqual(self.stock(sugar), 0)

    def test_invoice_numbers_use_prefix_and_never_clash(self):
        rice = self.product()
        first = self.sell(rice)['invoiceNo']
        settings = self.ok('GET', '/api/settings')
        self.ok('POST', '/api/settings', **{**settings, 'invoicePrefix': 'PBS'})
        self.assertEqual((first, self.sell(rice)['invoiceNo']), ('INV-00001', 'PBS-00002'))

    def test_parallel_sales_cannot_oversell(self):
        rice = self.product(stock=5)
        sold = []

        def sell():
            try:
                with sales.transaction() as cursor:
                    sales.create_sale(cursor, {'items': [{'productId': rice, 'quantity': 1}]}, pos=True)
                sold.append(1)
            except sales.BusinessError:
                pass

        threads = [threading.Thread(target=sell) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((len(sold), self.stock(rice)), (5, 0))

    def test_totals_and_payments(self):
        rice, ram = self.product(), self.customer()
        invoice = self.sell(rice, 3, '/api/invoices', customerId=ram, discountPercent=10, taxPercent=18,
                            initialPayment=100)['invoice']
        self.assertEqual((invoice['total'], invoice['status']), (318.6, 'Partial'))
        pay = {'invoiceId': invoice['id'], 'method': 'UPI'}
        self.refused(400, 'POST', '/api/payments', **pay, amount=218.61)
        self.refused(400, 'POST', '/api/payments', **pay, amount=-5)
        self.assertEqual(self.ok('POST', '/api/payments', **pay, amount=218.6)['invoiceStatus'], 'Paid')
        self.refused(400, 'POST', '/api/payments', **pay, amount=1)

    def test_only_paid_invoices_are_revenue(self):
        rice = self.product()
        self.sell(rice, 1)
        self.sell(rice, 2, '/api/invoices', customerId=self.customer())
        self.assertEqual(self.ok('GET', '/api/reports/sales')['totalRevenue'], 100)
        self.assertEqual(self.ok('GET', '/api/dashboard/stats')['totalRevenue'], 100)

    def test_loyalty_on_pos_and_return(self):
        rice, ram = self.product(), self.customer()
        invoice = self.sell(rice, 2, customerId=ram)
        self.assertEqual(self.ok('GET', f'/api/loyalty/{ram}')['loyaltyPoints'], 200)

        ret = self.ok('POST', '/api/returns', invoiceId=invoice['id'])['return']
        self.refused(400, 'POST', '/api/returns', invoiceId=invoice['id'])
        self.assertEqual((ret['refundAmount'], self.stock(rice)), (200, 10))
        self.assertEqual(self.ok('GET', f'/api/loyalty/{ram}')['loyaltyPoints'], 0)

    def test_unpaid_return_refunds_nothing(self):
        invoice = self.sell(self.product(), 1, '/api/invoices', customerId=self.customer())['invoice']
        ret = self.ok('POST', '/api/returns', invoiceId=invoice['id'])['return']
        self.assertEqual(ret['refundAmount'], 0)
        self.assertEqual(self.ok('GET', '/api/payments'), [])

    def test_delete_keeps_old_bills(self):
        rice, ram = self.product(sku='R1'), self.customer()
        self.sell(rice, 1, customerId=ram)
        self.ok('DELETE', f'/api/products/{rice}')
        self.ok('DELETE', f'/api/customers/{ram}')
        self.assertEqual((self.ok('GET', '/api/products'), self.ok('GET', '/api/customers')), ([], []))
        invoice = self.ok('GET', '/api/invoices')[0]
        self.assertEqual((invoice['customerName'], invoice['items'][0]['description']), ('Ram', 'Rice'))
        self.product(sku='R1')  # SKU can be used again
        self.refused(404, 'DELETE', f'/api/products/{rice}')

    def test_delete_supplier_and_vendor_in_use(self):
        supplier = self.ok('POST', '/api/suppliers', name='S')['supplier']['id']
        self.ok('DELETE', f'/api/suppliers/{supplier}')
        vendor = self.ok('POST', '/api/vendors', name='V')['vendor']['id']
        self.ok('POST', '/api/expenses', category='Rent', amount=5, vendorId=vendor)
        self.ok('DELETE', f'/api/vendors/{vendor}')
        self.assertEqual(self.ok('GET', '/api/expenses')[0]['vendorName'], 'V')

    def test_edit_and_delete_stock_movement(self):
        rice = self.product()
        url = '/api/stock-movements'
        movement = self.ok('POST', url, productId=rice, type='in', quantity=5)['stockMovement']['id']
        self.ok('PUT', f'{url}/{movement}', productId=rice, type='out', quantity=4)
        self.assertEqual(self.stock(rice), 6)
        self.ok('DELETE', f'{url}/{movement}')
        self.assertEqual(self.stock(rice), 10)
        self.refused(400, 'POST', url, productId=rice, type='out', quantity=11)

        self.sell(rice)
        sale = self.ok('GET', url)[0]['id']
        self.refused(400, 'DELETE', f'{url}/{sale}')

    def test_logo_is_saved_and_checked(self):
        settings = self.ok('GET', '/api/settings')
        logo = 'data:image/png;base64,iVBORw0KGgo='
        self.ok('POST', '/api/settings', **{**settings, 'logo': logo})
        self.assertEqual(self.ok('GET', '/api/settings')['logo'], logo)
        self.refused(400, 'POST', '/api/settings', **{**settings, 'logo': '"><script>'})

    def test_product_edit_keeps_barcode(self):
        rice = self.product(sku='R1', barcode='890123')
        self.ok('PUT', f'/api/products/{rice}', name='Rice', price=110, cost=60, stock=10, sku='R2')
        self.assertEqual(self.ok('GET', '/api/products/barcode/890123')['sku'], 'R2')


class StoreTest(AppTest):
    """Udhaar khata, partial returns and medical store rules."""

    def credit(self, product, quantity, customer, **extra):
        return self.sell(product, quantity, customerId=customer, paymentMethod='Udhaar', **extra)

    def medical(self):
        self.ok('POST', '/api/settings', **{**self.ok('GET', '/api/settings'), 'shopType': 'medical'})

    def test_udhaar_sale_and_payment_oldest_first(self):
        rice, ram = self.product(), self.customer()
        self.refused(400, 'POST', '/api/pos/sale', paymentMethod='Udhaar', items=[{'productId': rice, 'quantity': 1}])
        self.ok('POST', '/api/old-dues', customerId=ram, amount=50, date='2026-01-05')
        first = self.credit(rice, 1, ram, initialPayment=30)
        self.credit(rice, 2, ram)
        self.assertEqual((first['status'], first['dueAmount'], self.stock(rice)), ('Partial', 70, 7))
        self.assertEqual(self.ok('GET', '/api/khata')[0]['due'], 320)
        self.assertEqual(self.ok('GET', '/api/dashboard/stats')['totalRevenue'], 0)

        url = f'/api/khata/{ram}/payments'
        self.refused(400, 'POST', url, amount=320.01)
        self.assertEqual(self.ok('POST', url, amount=130, method='UPI')['due'], 190)
        status = {i['invoiceNo']: i['status'] for i in self.ok('GET', '/api/invoices')}
        self.assertEqual(status, {'UDHAAR-0001': 'Paid', 'INV-00001': 'Paid', 'INV-00002': 'Partial'})
        # Old udhaar is money collected, not a sale
        self.assertEqual(self.ok('GET', '/api/dashboard/stats')['totalRevenue'], 100)

        self.refused(400, 'DELETE', f'/api/customers/{ram}')
        self.ok('POST', url, amount=190)
        khata = self.ok('GET', f'/api/khata/{ram}')
        self.assertEqual((khata['due'], khata['entries'][-1]['balance']), (0, 0))
        self.ok('DELETE', f'/api/customers/{ram}')

    def test_partial_return_of_paid_bill(self):
        rice, ram = self.product(), self.customer()
        bill = self.sell(rice, 3, customerId=ram, discountPercent=10, taxPercent=5)  # 283.50
        item = bill['items'][0]['id']
        give = lambda quantity, **extra: {'invoiceId': bill['id'], 'items': [
            {'invoiceItemId': item, 'quantity': quantity, **extra}]}
        self.refused(400, 'POST', '/api/returns', **give(4))
        self.refused(400, 'POST', '/api/returns', **give(0))
        self.refused(400, 'POST', '/api/returns', invoiceId=bill['id'], items=[])
        one = self.ok('POST', '/api/returns', **give(1))['return']
        self.assertEqual((one['refundAmount'], self.stock(rice)), (94.5, 8))
        self.assertEqual(self.ok('GET', '/api/reports/sales')['totalRevenue'], 189)
        # Damaged goods do not go back to stock
        rest = self.ok('POST', '/api/returns', **give(2, restock=False))['return']
        self.assertEqual((rest['refundAmount'], self.stock(rice)), (189, 8))
        invoice = self.ok('GET', '/api/invoices')[0]
        self.assertEqual((invoice['status'], invoice['dueAmount'], invoice['paidAmount']), ('Returned', 0, 0))
        self.assertEqual(self.ok('GET', f'/api/loyalty/{ram}')['loyaltyPoints'], 0)
        self.refused(400, 'POST', '/api/returns', **give(1))

    def test_return_reduces_udhaar_before_refunding(self):
        rice, ram = self.product(), self.customer()
        bill = self.credit(rice, 3, ram, initialPayment=150)
        item = bill['items'][0]['id']
        ret = lambda: self.ok('POST', '/api/returns', invoiceId=bill['id'],
                              items=[{'invoiceItemId': item, 'quantity': 1}])['return']['refundAmount']
        self.assertEqual(ret(), 0)      # owes 150 -> 50
        self.assertEqual(self.ok('GET', '/api/khata')[0]['due'], 50)
        self.assertEqual(ret(), 50)     # owes 50 -> 0, 50 back
        self.assertEqual(self.ok('GET', '/api/invoices')[0]['status'], 'Paid')
        khata = self.ok('GET', f'/api/khata/{ram}')
        self.assertEqual((khata['due'], khata['entries'][-1]['balance']), (0, 0))

    def test_old_paid_bill_without_payment_entry(self):
        rice, ram = self.product(), self.customer()
        bill = self.sell(rice, 2, customerId=ram)
        with closing(sqlite3.connect(get_db_path())) as db, db:
            db.execute('DELETE FROM Payments')
        khata = self.ok('GET', f'/api/khata/{ram}')
        self.assertEqual((khata['due'], khata['entries'][-1]['balance']), (0, 0))
        ret = self.ok('POST', '/api/returns', invoiceId=bill['id'])['return']
        self.assertEqual(ret['refundAmount'], 200)
        self.assertEqual(self.ok('GET', f'/api/khata/{ram}')['entries'][-1]['balance'], 0)

    def test_old_udhaar_cannot_be_returned(self):
        due = self.ok('POST', '/api/old-dues', customerId=self.customer(), amount=5)['invoiceId']
        self.refused(400, 'POST', '/api/returns', invoiceId=due)

    def batches(self):
        return {b['batchNo']: b['quantity'] for b in self.ok('GET', '/api/batches')}

    def test_first_expiry_is_sold_first_and_expired_never(self):
        med = self.product('Crocin', stock=5, batchNo='B2', expiryDate='2099-12')
        url = '/api/stock-movements'
        self.ok('POST', url, productId=med, type='in', quantity=4, batchNo='B1', expiryDate='2098-02')
        self.ok('POST', url, productId=med, type='in', quantity=3, batchNo='OLD', expiryDate='2020-01')
        self.refused(400, 'POST', url, productId=med, type='in', quantity=1, batchNo='B1', expiryDate='2097-01')
        self.refused(400, 'POST', url, productId=med, type='in', quantity=1, batchNo='X', expiryDate='soon')
        product = self.ok('GET', '/api/products')[0]
        self.assertEqual((product['stock'], product['sellable']), (12, 9))
        self.refused(400, 'POST', '/api/pos/sale', items=[{'productId': med, 'quantity': 10}])

        bill = self.sell(med, 6)
        self.assertEqual([(i['batchNo'], i['quantity'], i['expiryDate']) for i in bill['items']],
                         [('B1', 4, '2098-02-28'), ('B2', 2, '2099-12-31')])
        self.assertEqual(self.batches(), {'OLD': 3, 'B2': 3})
        self.ok('POST', '/api/returns', invoiceId=bill['id'], items=[{'invoiceItemId': bill['items'][0]['id'], 'quantity': 1}])
        self.assertEqual(self.batches(), {'OLD': 3, 'B1': 1, 'B2': 3})

        old = next(b for b in self.ok('GET', '/api/batches') if b['batchNo'] == 'OLD')
        self.refused(400, 'POST', url, productId=med, type='out', quantity=4, batchId=old['id'])
        self.ok('POST', url, productId=med, type='out', quantity=3, batchId=old['id'], reason='Expired')
        self.assertEqual((self.batches(), self.stock(med)), ({'B1': 1, 'B2': 3}, 4))

    def test_movement_edits_keep_batches_right(self):
        med = self.product('Crocin', stock=2)
        url = '/api/stock-movements'
        movement = self.ok('POST', url, productId=med, type='in', quantity=5, batchNo='B1')['stockMovement']['id']
        self.ok('PUT', f'{url}/{movement}', productId=med, type='in', quantity=3)
        self.assertEqual((self.batches(), self.stock(med)), ({'B1': 3}, 5))
        self.ok('DELETE', f'{url}/{movement}')
        self.assertEqual((self.batches(), self.stock(med)), ({}, 2))
        self.ok('POST', url, productId=med, type='in', quantity=5, batchNo='B1')
        self.ok('PUT', f'/api/products/{med}', name='Crocin', price=1, stock=4)  # loose stock goes first
        self.assertEqual((self.batches(), self.stock(med)), ({'B1': 4}, 4))

    def test_prescription_needs_doctor_in_medical_store(self):
        med = self.product('Azithral', prescriptionRequired=True)
        self.sell(med)  # general store: no check
        self.medical()
        items = [{'productId': med, 'quantity': 1}]
        self.refused(400, 'POST', '/api/pos/sale', items=items)
        self.refused(400, 'POST', '/api/pos/sale', items=items, doctorName='Dr. Rao')
        bill = self.sell(med, doctorName='Dr. Rao', patientName='Sita')
        self.assertEqual((bill['doctorName'], bill['patientName']), ('Dr. Rao', 'Sita'))
        self.refused(400, 'POST', '/api/settings', shopType='x')

    def test_cashier_can_take_khata_payment_only(self):
        rice, ram = self.product(), self.customer()
        self.credit(rice, 1, ram)
        cashier = self.login_as('cashier')
        self.assertEqual(cashier.post(f'/api/khata/{ram}/payments', json={'amount': 40}).json['due'], 60)
        self.refused(403, 'POST', '/api/old-dues', client=cashier, customerId=ram, amount=5)
        self.refused(403, 'POST', '/api/returns', client=cashier, invoiceId='x')


class RetailTest(AppTest):
    """Loose sale, offers, MRP, GST, purchases, day close and import."""

    def settings(self, **changes):
        self.ok('POST', '/api/settings', **{**self.ok('GET', '/api/settings'), **changes})

    def gst(self):
        self.settings(gstMode='item', gstNumber='27AABKT1234G1Z0')

    def supplier(self):
        return self.ok('POST', '/api/suppliers', name='Agency', phone='9876543210')['supplier']['id']

    def purchase(self, supplier, *items, billNo='B1', **extra):
        self.ok('POST', '/api/purchases', supplierId=supplier, billNo=billNo, items=list(items), **extra)

    def sale(self, product, quantity, mode, **extra):
        return self.ok('POST', '/api/pos/sale', items=[{'productId': product, 'quantity': quantity, 'mode': mode}], **extra)

    def test_loose_tablets_never_drift(self):
        med = self.product('Dolo', stock=2, price=30, unit='Strip', packSize=15, looseUnit='Tablet',
                           batchNo='B1', expiryDate='2099-01')
        for _ in range(29):
            self.sale(med, 1, 'loose')
        self.assertAlmostEqual(self.stock(med), 1 / 15, places=5)
        self.refused(400, 'POST', '/api/pos/sale', items=[{'productId': med, 'quantity': 2, 'mode': 'loose'}])
        bill = self.sale(med, 1, 'loose')
        self.assertEqual((bill['total'], self.stock(med), self.ok('GET', '/api/batches')), (2, 0, []))
        self.assertEqual(self.ok('GET', '/api/dashboard/stats')['totalRevenue'], 60)

    def test_loose_across_batches_and_return(self):
        med = self.product('Dolo', stock=1, price=30, unit='Strip', packSize=15, batchNo='B1', expiryDate='2098-01')
        self.ok('POST', '/api/stock-movements', productId=med, type='in', quantity=1, batchNo='B2', expiryDate='2099-01')
        bill = self.sale(med, 20, 'loose')
        self.assertEqual([(i['batchNo'], round(i['quantity'] * 15, 2)) for i in bill['items']], [('B1', 15), ('B2', 5)])
        self.assertEqual(bill['total'], 40)
        ret = lambda n: {'invoiceId': bill['id'], 'items': [{'invoiceItemId': bill['items'][1]['id'], 'quantity': n, 'loose': True}]}
        self.refused(400, 'POST', '/api/returns', **ret(6))
        self.assertEqual(self.ok('POST', '/api/returns', **ret(2))['return']['refundAmount'], 4)
        self.assertAlmostEqual(self.stock(med), 12 / 15, places=5)
        self.assertEqual(self.ok('POST', '/api/returns', **ret(3))['return']['refundAmount'], 6)
        self.ok('POST', '/api/returns', invoiceId=bill['id'])
        self.assertEqual((self.stock(med), self.ok('GET', '/api/invoices')[0]['status']), (2, 'Returned'))

    def test_sale_by_amount(self):
        sugar = self.product('Sugar', price=45, unit='Kilogram')
        bill = self.sale(sugar, 20, 'amount')
        self.assertEqual(bill['total'], 20)
        self.assertAlmostEqual(self.stock(sugar), 10 - 20 / 45, places=5)
        self.refused(400, 'POST', '/api/pos/sale', items=[{'productId': self.product(), 'quantity': 20, 'mode': 'amount'}])
        self.refused(400, 'POST', '/api/pos/sale', items=[{'productId': sugar, 'quantity': 2, 'mode': 'loose'}])
        self.assertEqual(self.ok('POST', '/api/returns', invoiceId=bill['id'])['return']['refundAmount'], 20)
        self.assertEqual(self.stock(sugar), 10)

    def test_offer_and_mrp(self):
        soap = self.product('Soap', price=10, mrp=12, offerBuy=2, offerFree=1)
        self.assertEqual([self.sell(soap, n)['total'] for n in (2, 3, 5)], [20, 20, 40])
        self.refused(400, 'POST', '/api/products', name='X', price=13, mrp=12)
        self.refused(400, 'POST', '/api/products', name='X', price=13, offerBuy=2)

    def test_gst_is_inside_the_price(self):
        self.refused(400, 'POST', '/api/settings', gstMode='item', gstNumber='123')
        self.gst()
        soap = self.product('Soap', price=118, gstRate=18, hsn='3401')
        milk = self.product('Milk', price=50, gstRate=0)
        bill = self.ok('POST', '/api/pos/sale', taxPercent=5, discountPercent=10, items=[
            {'productId': soap, 'quantity': 3}, {'productId': milk, 'quantity': 1}])
        self.assertEqual((bill['total'], bill['taxAmount']), (363.6, 48.6))
        self.assertEqual(sum(i['taxable'] + i['gstAmount'] for i in bill['items']), 363.6)
        report = self.ok('GET', '/api/reports/gst')
        self.assertEqual([(x['rate'], x['taxable'], x['cgst'], x['sgst']) for x in report['rates']], [(0, 45, 0, 0), (18, 270, 24.3, 24.3)])
        self.ok('POST', '/api/returns', invoiceId=bill['id'], items=[{'invoiceItemId': bill['items'][0]['id'], 'quantity': 1}])
        report = self.ok('GET', '/api/reports/gst')
        self.assertEqual((report['rates'][1]['taxable'], report['rates'][1]['tax']), (180, 32.4))
        self.assertEqual({b['type'] for b in report['bills']}, {'Bill', 'Return'})
        self.refused(400, 'GET', '/api/reports/gst?month=2026-13')

    def test_purchase_updates_stock_cost_and_dues(self):
        med, agency = self.product('Dolo', stock=0, price=30), self.supplier()
        item = {'productId': med, 'quantity': 10, 'free': 2, 'cost': 20, 'gstRate': 5, 'price': 32, 'mrp': 35,
                'batchNo': 'P1', 'expiryDate': '2099-01'}
        self.purchase(agency, item, discount=20, paid=50, method='Cash')
        product = self.ok('GET', '/api/products')[0]
        self.assertEqual((product['stock'], product['cost'], product['price'], product['mrp']), (12, 15.75, 32, 35))
        self.refused(400, 'POST', '/api/purchases', supplierId=agency, billNo='B1', items=[item])
        self.assertEqual(self.stock(med), 12)
        self.assertEqual(self.ok('GET', '/api/supplier-dues')[0]['due'], 139)
        url = f'/api/supplier-dues/{agency}/payments'
        self.refused(400, 'POST', url, amount=140)
        self.ok('POST', url, amount=39, method='UPI')
        self.ok('POST', f'/api/supplier-dues/{agency}/opening', amount=1000)
        ledger = self.ok('GET', f'/api/supplier-dues/{agency}')
        self.assertEqual((ledger['supplier']['due'], ledger['entries'][-1]['balance']), (1100, 1100))
        self.ok('DELETE', f'/api/suppliers/{agency}')  # hidden, its bills stay
        self.assertEqual(len(self.ok('GET', '/api/purchases')), 1)

        bill = self.ok('GET', '/api/purchases')[0]['id']
        self.sell(med, 1)
        self.refused(400, 'DELETE', f'/api/purchases/{bill}')
        self.ok('POST', '/api/returns', invoiceId=self.ok('GET', '/api/invoices')[0]['id'])
        self.ok('DELETE', f'/api/purchases/{bill}')
        self.assertEqual((self.stock(med), self.ok('GET', '/api/purchases')), (0, []))

    def test_order_list(self):
        med, agency = self.product('Dolo', stock=0, minStock=10), self.supplier()
        self.product('Plenty', stock=50)
        self.purchase(agency, {'productId': med, 'quantity': 4, 'cost': 20})
        row, = self.ok('GET', '/api/order-list')
        self.assertEqual((row['name'], row['stock'], row['suggested'], row['supplierId']), ('Dolo', 4, 16, agency))

    def test_day_close(self):
        rice, ram, agency = self.product(stock=20), self.customer(), self.supplier()
        self.sell(rice, 3)
        self.sell(rice, 1, paymentMethod='UPI')
        self.sell(rice, 2, customerId=ram, paymentMethod='Udhaar', initialPayment=50)
        self.ok('POST', '/api/old-dues', customerId=ram, amount=80, date='2026-01-01')
        self.ok('POST', f'/api/khata/{ram}/payments', amount=80)
        self.ok('POST', '/api/returns', invoiceId=self.ok('GET', '/api/invoices')[3]['id'])  # 300 cash back
        self.purchase(agency, {'productId': rice, 'quantity': 1, 'cost': 60}, paid=60)
        self.ok('POST', '/api/expenses', category='Tea', amount=20, paymentMethod='Cash')
        day = self.ok('GET', '/api/daybook')
        self.assertEqual((day['bills'], day['sales'], day['received'], day['refunds'], day['oldDues'], day['udhaar']),
                         (3, 600, {'Cash': 130, 'UPI': 100}, 300, 80, 150))
        self.assertEqual(day['cashChange'], 50)
        self.refused(400, 'POST', '/api/daybook', openingCash=500)
        self.refused(400, 'POST', '/api/daybook', day='2999-01-01', countedCash=5)
        self.ok('POST', '/api/daybook', openingCash=500, countedCash=540, withdrawn=400)
        row, = self.ok('GET', '/api/daybook/history')
        self.assertEqual((row['expectedCash'], row['countedCash']), (550, 540))

    def test_register_and_refill(self):
        self.settings(shopType='medical')
        med, ram = self.product('Alprax', scheduleH1=True), self.customer()
        self.refused(400, 'POST', '/api/pos/sale', customerId=ram, items=[{'productId': med, 'quantity': 1}])
        rx = {'customerId': ram, 'doctorName': 'Dr. Rao'}
        self.sell(med, 1, refillDays=2, **rx)
        self.refused(400, 'POST', '/api/pos/sale', doctorName='A', patientName='B', refillDays=2, items=[{'productId': med, 'quantity': 1}])
        row, = self.ok('GET', '/api/reports/prescriptions')
        self.assertEqual((row['patient'], row['doctor'], row['h1']), ('Ram', 'Dr. Rao', 1))
        self.assertEqual([r['medicines'] for r in self.ok('GET', '/api/refills')], ['Alprax'])
        self.sell(self.product('Soap'), 1, customerId=ram)
        self.assertEqual(len(self.ok('GET', '/api/refills')), 1)
        self.sell(med, 1, refillDays=30, **rx)
        self.assertEqual(self.ok('GET', '/api/refills'), [])

    def upload(self, name, content, **form):
        return self.api.post('/api/products/import', data={'file': (io.BytesIO(content), name), **form})

    def test_import(self):
        self.product('Rice')
        rows = [['Product Name', 'Rate', 'M.R.P.', 'Qty', 'Expiry', 'Batch No.', 'Barcode', 'Pack Size'],
                ['Dolo', 28, 30, 5, datetime(2099, 3, 1), 'B1', 8901234567890.0, 15],
                ['Zinc', '₹1,000', None, 2, '02/2098', None, None, None],
                ['rice', 5, None, None, None, None, None, None],
                ['Bad', 'abc', None, None, None, None, None, None],
                ['Costly', 50, 40, None, None, None, None, None]]
        book = Workbook()
        for row in rows:
            book.active.append(row)
        buffer = io.BytesIO()
        book.save(buffer)
        preview = self.upload('p.xlsx', buffer.getvalue(), preview='1').json
        self.assertEqual((preview['added'], [p['row'] for p in preview['problems']]), (2, [4, 5, 6]))
        self.assertEqual(len(self.ok('GET', '/api/products')), 1)
        self.assertEqual(self.upload('p.xlsx', buffer.getvalue()).json['added'], 2)
        dolo, _, zinc = self.ok('GET', '/api/products')
        self.assertEqual((dolo['barcode'], dolo['nearestExpiry'], dolo['packSize'], zinc['price']),
                         ('8901234567890', '2099-03-31', 15, 1000))
        self.assertEqual(self.upload('p.csv', 'Name,Price\nचाय,10\n'.encode()).json['added'], 1)
        self.assertIn('ITM0001', [p['sku'] for p in self.ok('GET', '/api/products')])
        for name, content in (('p.xlsx', b'junk'), ('p.csv', b'a,b\n1,2'), ('p.pdf', b'x'), ('p.csv', b'')):
            self.assertEqual(self.upload(name, content).status_code, 400, name)

    def test_roles(self):
        cashier, manager = self.login_as('cashier'), self.login_as('manager')
        for url in ('/api/purchases', '/api/supplier-dues', '/api/daybook', '/api/reports/gst', '/api/order-list'):
            self.refused(403, 'GET', url, client=cashier)
        self.refused(403, 'PUT', '/api/network', client=manager, enabled=True)
        self.assertTrue(self.ok('PUT', '/api/network', enabled=True)['enabled'])


class UpdateTest(AppTest):
    """Finding, downloading and refusing updates, with a local stand-in for GitHub."""

    def setUp(self):
        super().setUp()
        self.files = {}
        files = self.files

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                found = self.path in files
                self.send_response(200 if found else 404)
                self.end_headers()
                self.wfile.write(files.get(self.path, b''))

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = f'http://127.0.0.1:{server.server_port}'
        state = {'release': None, 'nextCheck': 0, 'error': None, 'phase': 'idle', 'percent': 0}
        for name, value in (('API_URL', self.address + '/latest'), ('_state', state)):
            patcher = mock.patch.object(updater, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def release(self, version, content=b'installer', digest=None):
        self.files['/setup'] = content
        self.files['/latest'] = json.dumps({'tag_name': version, 'body': 'New things', 'html_url': 'https://x', 'assets': [{
            'name': 'PrakashSetup.exe', 'browser_download_url': self.address + '/setup',
            'digest': 'sha256:' + (digest or hashlib.sha256(content).hexdigest())}]}).encode()

    def test_check(self):
        self.assertFalse(self.ok('GET', '/api/update')['available'])  # nothing released
        for version, available in (('v99.0.0', True), ('v0.9.9', False), ('nightly', False)):
            self.release(version)
            self.assertEqual(self.ok('POST', '/api/update/check')['available'], available, version)
        with mock.patch.object(updater, 'API_URL', 'http://127.0.0.1:1/'):
            self.assertIn('internet', self.ok('POST', '/api/update/check')['error'])

    def test_only_admin_and_installed_app(self):
        self.release('v99.0.0')
        self.refused(403, 'GET', '/api/update', client=self.login_as('manager'))
        self.refused(400, 'POST', '/api/update/install')

    def install(self):
        with mock.patch.object(updater, 'can_install', return_value=True), \
                mock.patch.object(updater, '_start_installer') as start, \
                mock.patch.object(updater.time, 'sleep'), mock.patch.object(updater.os, '_exit'):
            self.ok('POST', '/api/update/check')
            with mock.patch.object(updater.threading, 'Thread') as thread:
                self.ok('POST', '/api/update/install')
            thread.call_args.kwargs['target'](*thread.call_args.kwargs['args'])
        return start

    def copies(self):
        folder = os.path.dirname(get_db_path())
        return [f for f in os.listdir(folder) if f.startswith('before-update-')]

    def test_install(self):
        self.release('v99.0.0')
        for _ in range(7):
            start = self.install()
            with open(start.call_args.args[0], 'rb') as f:
                self.assertEqual(f.read(), b'installer')
            self.assertEqual(updater._state['phase'], 'installing')
            updater._state['phase'] = 'idle'
        self.assertEqual(len(self.copies()), 5)

    def test_changed_download_is_refused(self):
        self.release('v99.0.0', digest='0' * 64)
        self.install().assert_not_called()
        state = self.ok('GET', '/api/update')
        self.assertEqual((state['phase'], 'changed' in state['error']), ('idle', True))

    def test_bring_old_data(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(backup.BusinessError):
                backup.import_folder(folder)
            os.mkdir(os.path.join(folder, 'data'))
            path = os.path.join(folder, 'data', 'database.db')
            with open(path, 'w') as f:
                f.write('junk' * 500)
            with self.assertRaises(backup.BusinessError):
                backup.import_folder(folder)
            os.remove(path)
            self.product('Old rice')
            backup._snapshot(path)
            with self.assertRaises(backup.BusinessError):  # not over existing products
                backup.import_folder(folder)
            conn = backup.get_db_connection()
            conn.execute('DELETE FROM Products')
            conn.commit()
            conn.close()
            backup.import_folder(folder)
        self.assertEqual([p['name'] for p in self.ok('GET', '/api/products')], ['Old rice'])


class BackupTest(AppTest):
    """Needs a throwaway Postgres: PBS_TEST_POSTGRES=postgresql://user:password@localhost/db"""

    def setUp(self):
        super().setUp()
        self.url = os.environ.get('PBS_TEST_POSTGRES')
        if self.url and self._testMethodName != 'test_admin_only_and_bad_settings':
            with psycopg.connect(self.url) as conn:
                conn.execute('DROP SCHEMA IF EXISTS pbs_backup CASCADE')

    def test_admin_only_and_bad_settings(self):
        manager = self.login_as('manager')
        self.refused(403, 'GET', '/api/backup', client=manager)
        self.refused(403, 'PUT', '/api/backup/connection', client=manager, url='')
        put = lambda status, url: self.refused(status, 'PUT', '/api/backup/connection', url=url)
        put(400, 'mysql://a:b@c/d')
        put(400, 'postgresql://postgres:[YOUR-PASSWORD]@host/postgres')
        put(502, 'postgresql://a:secret-word@127.0.0.1:1/d')
        self.refused(400, 'POST', '/api/backup/copies', x=1)
        self.assertFalse(self.ok('GET', '/api/backup')['configured'])
        self.assertFalse(backup.is_due())

    @unittest.skipUnless(os.environ.get('PBS_TEST_POSTGRES'), 'PBS_TEST_POSTGRES is not set')
    def test_backup_and_restore(self):
        rice = self.product()
        self.sell(rice, 2)
        status = self.ok('PUT', '/api/backup/connection', url=self.url)
        self.assertTrue(status['configured'] and status['lastSuccess'])
        self.assertFalse(backup.is_due())
        self.assertNotIn(psycopg.conninfo.conninfo_to_dict(self.url)['password'], str(self.ok('GET', '/api/backup')))
        copy = self.ok('GET', '/api/backup/copies')[0]
        self.assertEqual((copy['products'], copy['invoices']), (1, 1))

        self.sell(rice, 5)
        url = f"/api/backup/copies/{copy['id']}/restore"
        self.refused(403, 'POST', url, adminPassword='wrong')
        self.assertEqual(self.stock(rice), 3)
        self.ok('POST', url, adminPassword=PASSWORD)
        self.assertEqual((self.stock(rice), len(self.ok('GET', '/api/invoices'))), (8, 1))
        saved = [f for f in os.listdir(os.environ['PBS_DATA_DIR']) if f.startswith('before-restore')]
        with closing(sqlite3.connect(os.path.join(os.environ['PBS_DATA_DIR'], saved[0]))) as db:
            self.assertEqual(db.execute('SELECT stock FROM Products').fetchone()[0], 3)

    @unittest.skipUnless(os.environ.get('PBS_TEST_POSTGRES'), 'PBS_TEST_POSTGRES is not set')
    def test_daily_retention_and_damage(self):
        self.ok('PUT', '/api/backup/connection', url=self.url)
        backup._save(lastSuccess='2026-01-01T10:00:00+00:00')
        self.assertTrue(backup.is_due())
        with psycopg.connect(self.url) as conn:
            conn.execute("""
                INSERT INTO pbs_backup.backups (created_at, products, customers, invoices, size, sha256, data)
                SELECT TIMESTAMPTZ '2025-01-01' + n * INTERVAL '1 day', 0, 0, 0, 1, 'bad', 'x'
                FROM generate_series(0, 89) n
            """)
        self.ok('POST', '/api/backup/copies', x=1)
        copies = self.ok('GET', '/api/backup/copies')
        self.assertEqual(len(copies), 30 + 2)  # end of January and February stay too
        self.refused(400, 'POST', f"/api/backup/copies/{copies[1]['id']}/restore", adminPassword=PASSWORD)
        self.refused(404, 'POST', '/api/backup/copies/999999/restore', adminPassword=PASSWORD)


class MigrationTest(unittest.TestCase):
    def test_old_database_is_upgraded(self):
        with tempfile.TemporaryDirectory() as folder:
            os.environ['PBS_DATA_DIR'] = folder
            self.addCleanup(os.environ.pop, 'PBS_DATA_DIR', None)
            init_database()
            db = sqlite3.connect(get_db_path())
            for table, column in (('Products', 'isActive'), ('Customers', 'isActive'), ('Suppliers', 'isActive'),
                                  ('Vendors', 'isActive'), ('Settings', 'nextInvoiceNumber'),
                                  ('Users', 'mustChangePassword'), ('StockMovements', 'source'),
                                  ('InvoiceItems', 'cost'), ('Invoices', 'stockDeducted'), ('Settings', 'shopType'),
                                  ('Products', 'genericName'), ('InvoiceItems', 'returnedQty'), ('Invoices', 'kind'),
                                  ('InvoiceItems', 'batchId'), ('Invoices', 'returnedAmount'), ('Returns', 'totalAmount'),
                                  ('ReturnItems', 'invoiceItemId'), ('Settings', 'gstMode'), ('Products', 'packSize'),
                                  ('InvoiceItems', 'rx'), ('InvoiceItems', 'packSize'), ('Invoices', 'taxInclusive')):
                db.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
            db.execute('DROP TABLE ProductBatches')
            db.execute("UPDATE Users SET password = 'admin123'")  # very old versions stored plain text
            db.execute("INSERT INTO Products (id, name, price, cost, stock) VALUES ('p', 'Rice', 100, 60, 8)")
            for invoice, note in (('pos', 'POS Sale Payment'), ('normal', 'x')):
                db.execute("INSERT INTO Invoices (id, invoiceNo, total, status) VALUES (?, ?, 100, 'Paid')", (invoice, invoice))
                db.execute("INSERT INTO InvoiceItems (invoiceId, productId, quantity, price) VALUES (?, 'p', 1, 100)", (invoice,))
                db.execute("INSERT INTO Payments (id, invoiceId, amount, notes) VALUES (?, ?, 100, ?)", (invoice, invoice, note))
                db.execute("INSERT INTO Returns (id, invoiceId) VALUES (?, ?)", (invoice, invoice))  # left pending
            db.commit()
            db.close()

            client = create_app().test_client()
            login = client.post('/api/login', json={'username': 'admin', 'password': 'admin123'}).json
            self.assertTrue(login['mustChangePassword'])
            client.post('/api/account/password', json={'currentPassword': 'admin123', 'newPassword': PASSWORD})
            self.assertEqual(client.get('/api/invoices').json[0]['items'][0]['cost'], 60)

            # Only the POS bill took stock out, so only its return puts stock back
            for invoice in ('pos', 'normal'):
                self.assertEqual(client.put(f'/api/returns/{invoice}/approve').status_code, 200)
                self.assertEqual(client.put(f'/api/returns/{invoice}/approve').status_code, 400)
            self.assertEqual(client.get('/api/products').json[0]['stock'], 9)


if __name__ == '__main__':
    unittest.main()
