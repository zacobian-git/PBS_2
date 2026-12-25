// Purchases, supplier dues, order list, day close, GST report, prescription register, refills.

function getJson(path) {
  return apiFetch(`${API_URL}${path}`).then(r => r.json());
}

function downloadCsv(name, rows) {
  const cell = value => {
    let text = String(value ?? '');
    if (typeof value !== 'number' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`; // not a formula in Excel
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff' + rows.map(r => r.map(cell).join(',')).join('\r\n')], { type: 'text/csv' }));
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

// ============ PURCHASES ============
let purchases = [];

function showPurchaseTab(tab) {
  document.querySelectorAll('.purchase-tab').forEach(t => { t.style.display = 'none'; });
  document.getElementById(`${tab}PurchaseTab`).style.display = '';
  document.querySelectorAll('#purchases .tab-btn').forEach(b => b.classList.toggle('active', b.getAttribute('onclick').includes(`'${tab}'`)));
  const load = { bills: loadPurchases, dues: loadSupplierDues, order: loadOrderList }[tab];
  return load().catch(error => showError(error.message));
}

async function loadPurchases() {
  purchases = await getJson('/purchases');
  const canDelete = ['admin', 'manager'].includes(currentUser.roleName);
  document.getElementById('purchasesTable').innerHTML = purchases.map(p => `
    <tr>
      <td>${shortDate(p.billDate)}</td>
      <td>${esc(p.billNo)}</td>
      <td>${esc(p.supplierName)}</td>
      <td>${p.items.map(i => `${esc(i.name)} × ${formatQty(i.quantity)}${i.free ? ` <span class="sub-line">+${formatQty(i.free)} free</span>` : ''}`).join('<br>')}</td>
      <td>${rupees(p.gstAmount)}</td>
      <td><strong>${rupees(p.total)}</strong></td>
      <td>${canDelete ? `<button class="btn-danger btn-small" onclick="deletePurchase('${p.id}')">Delete</button>` : ''}</td>
    </tr>
  `).join('') || '<tr><td colspan="7" class="empty-cell">No supplier bills yet</td></tr>';
}

async function deletePurchase(id) {
  const purchase = purchases.find(p => p.id === id);
  if (!confirm(`Delete bill ${purchase.billNo}? Its stock is taken out again, and a payment made with it is removed.`)) return;
  try {
    await apiFetch(`${API_URL}/purchases/${id}`, { method: 'DELETE' });
    await loadAllData();
    await loadPurchases();
    showMessage('✓ Bill deleted');
  } catch (error) {
    showError(error.message);
  }
}

function showPurchaseModal() {
  if (allData.suppliers.length === 0) {
    showError('Add a supplier first, on the Suppliers page');
    return;
  }
  document.getElementById('purchaseSupplier').innerHTML = '<option value="">Select Supplier</option>' +
    allData.suppliers.map(s => `<option value="${s.id}">${esc(s.name)}</option>`).join('');
  document.getElementById('purchaseBillNo').value = '';
  document.getElementById('purchaseDate').value = todayIso();
  document.getElementById('purchaseSearch').value = '';
  document.getElementById('purchaseResults').innerHTML = '';
  document.getElementById('purchaseItems').innerHTML = '';
  document.getElementById('purchaseDiscount').value = 0;
  document.getElementById('purchasePaid').value = 0;
  updatePurchaseTotal();
  openModal('purchaseModal');
}

function matchingPurchaseProducts() {
  const search = document.getElementById('purchaseSearch').value.toLowerCase().trim();
  if (!search) return [];
  const exact = allData.products.filter(p => [p.barcode, p.sku].some(code => code && code.toLowerCase() === search));
  return exact.length ? exact : allData.products.filter(p => [p.name, p.genericName, p.sku, p.barcode]
    .some(text => (text || '').toLowerCase().includes(search))).slice(0, 8);
}

function searchPurchaseProducts() {
  const search = document.getElementById('purchaseSearch').value.trim();
  document.getElementById('purchaseResults').innerHTML = matchingPurchaseProducts().map(p => `
    <div class="pick-item" onclick="addPurchaseItem('${p.id}')">
      <div><strong>${esc(p.name)}</strong></div><div class="sub-line">${esc(stockText(p))} in stock</div>
    </div>
  `).join('') || (search ? '<div class="empty-cell">Not found. Add it on the Products page first.</div>' : '');
}

function pickFirstPurchaseProduct() {
  const [first] = matchingPurchaseProducts();
  if (first) addPurchaseItem(first.id);
}

function addPurchaseItem(productId) {
  const p = findProduct(productId);
  const input = (name, value, type = 'number') => `<input type="${type}" data-field="${name}" value="${esc(value)}" ${type === 'number' ? 'min="0" step="any"' : ''} oninput="updatePurchaseTotal()">`;
  const row = document.createElement('tr');
  row.dataset.productId = p.id;
  row.innerHTML = `
    <td><strong>${esc(p.name)}</strong><div class="sub-line">${esc(p.unit)}</div></td>
    <td class="medical-only">${input('batchNo', '', 'text')}</td>
    <td class="medical-only">${input('expiryDate', '', 'month')}</td>
    <td>${input('quantity', 1)}</td><td>${input('free', 0)}</td><td>${input('cost', roundMoney(p.cost || 0))}</td>
    <td>${input('gstRate', p.gstRate || 0)}</td><td>${input('price', p.price)}</td><td>${input('mrp', p.mrp || 0)}</td>
    <td class="amount"></td>
    <td><button class="btn-danger btn-small" onclick="this.closest('tr').remove(); updatePurchaseTotal()">×</button></td>`;
  document.getElementById('purchaseItems').appendChild(row);
  document.getElementById('purchaseSearch').value = '';
  document.getElementById('purchaseResults').innerHTML = '';
  updatePurchaseTotal();
  row.querySelector('[data-field="quantity"]').select();
}

function readPurchaseItems() {
  return [...document.querySelectorAll('#purchaseItems tr')].map(row => {
    const item = { productId: row.dataset.productId };
    row.querySelectorAll('[data-field]').forEach(input => { item[input.dataset.field] = input.value; });
    return item;
  });
}

// Shown while typing. The server calculates the saved total.
function updatePurchaseTotal() {
  const rows = [...document.querySelectorAll('#purchaseItems tr')];
  const items = readPurchaseItems();
  const amounts = items.map(i => roundMoney((parseFloat(i.quantity) || 0) * (parseFloat(i.cost) || 0)));
  const subtotal = amounts.reduce((a, b) => a + b, 0);
  const discount = parseFloat(document.getElementById('purchaseDiscount').value) || 0;
  const kept = subtotal ? (subtotal - discount) / subtotal : 1;
  const gst = items.reduce((sum, item, n) => sum + roundMoney(amounts[n] * kept * (parseFloat(item.gstRate) || 0) / 100), 0);
  rows.forEach((row, n) => { row.querySelector('.amount').textContent = rupees(amounts[n]); });
  document.getElementById('purchaseTotal').innerHTML = rows.length === 0 ? 'Add the items of the bill.'
    : `Goods ${rupees(subtotal - discount)} + GST ${rupees(gst)} = <strong>${rupees(subtotal - discount + gst)}</strong>. Match this with the paper bill.`;
}

function savePurchase() {
  return saveOnce(async () => {
    await postJson('/purchases', {
      supplierId: document.getElementById('purchaseSupplier').value,
      billNo: document.getElementById('purchaseBillNo').value,
      billDate: document.getElementById('purchaseDate').value,
      discount: document.getElementById('purchaseDiscount').value,
      paid: document.getElementById('purchasePaid').value,
      method: document.getElementById('purchaseMethod').value,
      items: readPurchaseItems()
    });
    closeModal('purchaseModal');
    await loadAllData();
    await showPurchaseTab('bills');
    showMessage('✓ Bill saved and stock added');
  });
}

// ============ SUPPLIER DUES ============
let openSupplierId = null;

async function loadSupplierDues() {
  const suppliers = await getJson('/supplier-dues');
  document.getElementById('supplierDuesTotal').innerHTML =
    `Total to pay: <strong>${rupees(suppliers.reduce((sum, s) => sum + Math.max(s.due, 0), 0))}</strong>`;
  document.getElementById('supplierDuesTable').innerHTML = suppliers.map(s => `
    <tr>
      <td><strong>${esc(s.name)}</strong></td>
      <td>${esc(s.phone || '-')}</td>
      <td style="font-weight: 700; color: ${s.due > 0 ? '#e74c3c' : '#27ae60'};">${rupees(s.due)}${s.due < 0 ? ' <span class="sub-line">advance</span>' : ''}</td>
      <td><button class="btn-primary btn-small" onclick="openSupplierLedger('${s.id}')">Ledger / Pay</button></td>
    </tr>
  `).join('') || '<tr><td colspan="4" class="empty-cell">No suppliers yet</td></tr>';
}

async function openSupplierLedger(id) {
  try {
    const { supplier, entries } = await getJson(`/supplier-dues/${id}`);
    openSupplierId = id;
    document.getElementById('supplierLedgerName').textContent = supplier.name;
    document.getElementById('supplierDue').textContent = rupees(supplier.due);
    document.getElementById('supplierAmount').value = '';
    const labels = { purchase: 'Bill', opening: 'Old amount', payment: 'Paid' };
    document.getElementById('supplierLedger').innerHTML = [...entries].reverse().map(e => `
      <tr>
        <td>${shortDate(e.date)}</td>
        <td>${labels[e.type]} <span class="sub-line">${esc(e.detail || '')}</span></td>
        <td>${e.amount > 0 ? rupees(e.amount) : ''}</td>
        <td style="color: #27ae60;">${e.amount < 0 ? rupees(-e.amount) : ''}</td>
        <td><strong>${rupees(e.balance)}</strong></td>
      </tr>
    `).join('') || '<tr><td colspan="5" class="empty-cell">No entries yet</td></tr>';
    openModal('supplierLedgerModal');
  } catch (error) {
    showError(error.message);
  }
}

function saveSupplierPayment() {
  return saveOnce(async () => {
    await postJson(`/supplier-dues/${openSupplierId}/payments`, {
      amount: document.getElementById('supplierAmount').value,
      method: document.getElementById('supplierMethod').value
    });
    await loadSupplierDues();
    await openSupplierLedger(openSupplierId);
    showMessage('✓ Payment saved');
  });
}

function addSupplierOpening() {
  const amount = prompt('How much was left to pay from before this app?');
  if (!amount) return;
  return saveOnce(async () => {
    await postJson(`/supplier-dues/${openSupplierId}/opening`, { amount, date: todayIso() });
    await loadSupplierDues();
    await openSupplierLedger(openSupplierId);
  });
}

// ============ ORDER LIST ============
async function loadOrderList() {
  const items = await getJson('/order-list');
  const groups = {};
  items.forEach(item => (groups[item.supplierId || ''] ||= []).push(item));
  document.getElementById('orderList').innerHTML = Object.entries(groups).map(([supplierId, list]) => `
    <div class="order-group" data-supplier-id="${esc(supplierId)}">
      <div class="page-header">
        <h3>${esc(allData.suppliers.find(s => s.id === supplierId)?.name || 'No supplier yet')}</h3>
        <button class="btn-primary btn-small" onclick="sendOrder(this)">Send on WhatsApp</button>
      </div>
      ${list.map(i => `
        <div class="sum-line" data-name="${esc(i.name)}" data-unit="${esc(i.unit)}">
          <span>${esc(i.name)} <span class="sub-line">${esc(stockText(i))} left, minimum ${formatQty(i.minStock)}</span></span>
          <span><input type="number" min="0" step="1" value="${i.suggested}"> ${esc(i.unit)}</span>
        </div>`).join('')}
    </div>
  `).join('') || '<div class="card">Nothing to order. All products are above their minimum ✓</div>';
}

function orderText(group) {
  const lines = [...group.querySelectorAll('.sum-line')]
    .map(row => ({ name: row.dataset.name, unit: row.dataset.unit, quantity: parseFloat(row.querySelector('input').value) || 0 }))
    .filter(row => row.quantity > 0);
  if (lines.length === 0) return null;
  return [`Namaste, ${allData.settings.businessName} ka order:`, '', ...lines.map((l, n) => `${n + 1}. ${l.name} - ${l.quantity} ${l.unit}`)].join('\n');
}

function sendOrder(button) {
  const group = button.closest('.order-group');
  const text = orderText(group);
  if (!text) { showError('Enter at least one quantity'); return; }
  openWhatsApp(allData.suppliers.find(s => s.id === group.dataset.supplierId)?.phone, text);
}

// ============ DAY CLOSE ============
let daySummary = null;

function openDaybook() {
  document.getElementById('daybookDate').value = todayIso();
  document.getElementById('daybookDate').max = todayIso();
  return loadDaybook();
}

async function loadDaybook() {
  try {
    const [day, history] = await Promise.all([
      getJson(`/daybook?day=${document.getElementById('daybookDate').value}`), getJson('/daybook/history')]);
    daySummary = day;
    const card = (icon, label, value) => `<div class="stat-card"><div class="stat-icon">${icon}</div><div class="stat-label">${label}</div><div class="stat-value">${value}</div></div>`;
    document.getElementById('daybookStats').innerHTML = card('🧾', `Sales (${day.bills} bills)`, rupees(day.sales)) +
      card('📒', 'Given on udhaar', rupees(day.udhaar)) + card('✅', 'Old udhaar received', rupees(day.oldDues)) +
      card('↩️', 'Refunds', rupees(day.refunds));
    const received = Object.entries(day.received);
    document.getElementById('daybookReceived').innerHTML = received.map(([method, amount]) =>
      `<div class="sum-line"><span>${esc(method)}</span><span>${rupees(amount)}</span></div>`).join('') +
      `<div class="sum-line total"><span>Total, less refunds</span><span>${rupees(received.reduce((sum, [, amount]) => sum + amount, 0))}</span></div>`;
    document.getElementById('daybookOpening').value = day.openingCash;
    document.getElementById('daybookCounted').value = day.close ? day.close.countedCash : '';
    document.getElementById('daybookWithdrawn').value = day.close ? day.close.withdrawn : 0;
    document.getElementById('daybookNotes').value = day.close?.notes || '';
    updateDrawer();
    document.getElementById('daybookHistory').innerHTML = history.map(h => `
      <tr><td>${shortDate(h.day)}</td><td>${rupees(h.openingCash)}</td><td>${rupees(h.expectedCash)}</td><td>${rupees(h.countedCash)}</td>
        <td>${differenceText(h.countedCash - h.expectedCash)}</td><td>${rupees(h.withdrawn)}</td><td>${esc(h.closedBy || '-')}</td></tr>
    `).join('') || '<tr><td colspan="7" class="empty-cell">No day closed yet</td></tr>';
  } catch (error) {
    showError(error.message);
  }
}

function differenceText(difference) {
  const amount = roundMoney(difference);
  if (amount === 0) return '<span class="badge badge-success">Matches ✓</span>';
  return `<span class="badge ${amount < 0 ? 'badge-danger' : 'badge-warning'}">${rupees(Math.abs(amount))} ${amount < 0 ? 'short' : 'extra'}</span>`;
}

function updateDrawer() {
  const opening = parseFloat(document.getElementById('daybookOpening').value) || 0;
  const counted = document.getElementById('daybookCounted').value;
  const { cashExpenses, cashToSuppliers, cashChange } = daySummary;
  const line = (label, value) => `<div class="sum-line"><span>${label}</span><span>${value}</span></div>`;
  document.getElementById('daybookExpected').innerHTML =
    line('+ Cash received, less refunds', rupees(cashChange + cashExpenses + cashToSuppliers)) +
    line('− Expenses in cash', rupees(cashExpenses)) + line('− Paid to suppliers in cash', rupees(cashToSuppliers)) +
    `<div class="sum-line total"><span>Should be in the drawer</span><span>${rupees(opening + cashChange)}</span></div>`;
  document.getElementById('daybookDifference').innerHTML = counted === '' ? 'Count the cash and enter it above.'
    : `Difference: ${differenceText(parseFloat(counted) - opening - cashChange)}`;
}

function saveDayClose() {
  return saveOnce(async () => {
    await postJson('/daybook', {
      day: daySummary.day,
      openingCash: document.getElementById('daybookOpening').value,
      countedCash: document.getElementById('daybookCounted').value,
      withdrawn: document.getElementById('daybookWithdrawn').value,
      notes: document.getElementById('daybookNotes').value
    });
    await loadDaybook();
    showMessage('✓ Day closed');
  });
}

// ============ GST REPORT ============
let gstData = null;

async function loadGstReport() {
  const month = document.getElementById('gstMonth');
  month.value ||= todayIso().slice(0, 7);
  try {
    gstData = await getJson(`/reports/gst?month=${month.value}`);
    const sum = (rows, key) => rows.reduce((total, r) => total + r[key], 0);
    const head = names => `<thead><tr>${names.map(n => `<th>${n}</th>`).join('')}</tr></thead>`;
    const cells = r => `<td>${rupees(r.taxable)}</td><td>${rupees(r.cgst)}</td><td>${rupees(r.sgst)}</td><td>${rupees(r.tax)}</td>`;
    const table = (title, names, rows, first) => `
      <div class="card" style="margin-bottom: 16px;"><div class="card-title">${title}</div><div class="table-wrap"><table class="table">
        ${head([...names, 'Taxable', 'CGST', 'SGST', 'Total GST'])}
        <tbody>${rows.map(r => `<tr>${first(r)}${cells(r)}</tr>`).join('') || `<tr><td colspan="${names.length + 4}" class="empty-cell">Nothing in this month</td></tr>`}</tbody>
      </table></div></div>`;
    document.getElementById('gstReport').innerHTML = `
      ${gstData.billsWithoutGst ? `<div class="backup-warning">${gstData.billsWithoutGst} bills of this month were made without item GST and are not in this report. Turn it on in Settings → GST on bills.</div>` : ''}
      <div class="info-strip">GST on sales <strong>${rupees(sum(gstData.rates, 'tax'))}</strong> • GST paid on purchases <strong>${rupees(sum(gstData.purchases, 'tax'))}</strong></div>
      ${table('Sales by GST rate, less returns', ['Rate'], gstData.rates, r => `<td>${formatQty(r.rate)}%</td>`)}
      ${table('Sales by HSN code', ['HSN', 'Rate', 'Qty'], gstData.hsn, r => `<td>${esc(r.hsn || 'Not filled')}</td><td>${formatQty(r.rate)}%</td><td>${formatQty(r.quantity)}</td>`)}
      <p class="hint">Calculated as CGST + SGST, for sales inside your own state. Show the figures to your CA before filing.</p>`;
  } catch (error) {
    showError(error.message);
  }
}

function downloadGstSales() {
  if (!gstData) return;
  downloadCsv(`gst-sales-${gstData.month}.csv`, [
    ['Type', 'Date', 'Bill No', 'Customer', 'Customer GSTIN', 'GST %', 'Taxable', 'CGST', 'SGST', 'Total GST'],
    ...gstData.bills.map(b => [b.type, b.date, b.invoiceNo, b.customer || 'Walk-in', b.gstin, b.rate, b.taxable, b.cgst, b.sgst, b.tax])]);
}

function downloadGstPurchases() {
  if (!gstData) return;
  downloadCsv(`gst-purchases-${gstData.month}.csv`, [
    ['Date', 'Bill No', 'Supplier', 'Supplier GSTIN', 'GST %', 'Taxable', 'CGST', 'SGST', 'Total GST'],
    ...gstData.purchases.map(b => [b.date, b.billNo, b.supplier, b.gstin, b.rate, b.taxable, b.cgst, b.sgst, b.tax])]);
}

// ============ PRESCRIPTION REGISTER ============
let registerRows = [];

async function loadRegister() {
  const month = document.getElementById('registerMonth');
  month.value ||= todayIso().slice(0, 7);
  try {
    registerRows = await getJson(`/reports/prescriptions?month=${month.value}`);
    renderRegister();
  } catch (error) {
    showError(error.message);
  }
}

function renderRegister() {
  const rows = registerRows.filter(r => r.h1 || !document.getElementById('registerH1').checked);
  document.getElementById('registerTable').innerHTML = `
    <table class="table">
      <thead><tr><th>Date</th><th>Bill</th><th>Patient</th><th>Doctor</th><th>Medicine</th><th>Batch</th><th>Qty</th></tr></thead>
      <tbody>${rows.map(r => `
        <tr><td>${shortDate(r.date)}</td><td>${esc(r.invoiceNo)}</td><td>${esc(r.patient || '-')}</td><td>${esc(r.doctor || '-')}</td>
          <td>${esc(r.medicine)} <span class="sub-line">${esc(r.manufacturer || '')}</span></td>
          <td>${esc(r.batchNo || '-')}${r.expiryDate ? ` <span class="sub-line">${esc(formatExpiry(r.expiryDate))}</span>` : ''}</td>
          <td>${esc(itemQty(r))}${r.returnedQty > 0 ? ` <span class="sub-line">${esc(itemQty(r, r.returnedQty))} returned</span>` : ''}</td></tr>
      `).join('') || '<tr><td colspan="7" class="empty-cell">Nothing in this month</td></tr>'}</tbody>
    </table>`;
}

function printRegister() {
  const h1 = document.getElementById('registerH1').checked;
  const s = allData.settings;
  openPrintWindow('Register', `@page { size: A4 landscape; margin: 12mm; } body { font: 11px Arial, sans-serif; }
    table { width: 100%; border-collapse: collapse; } th, td { border: 1px solid #999; padding: 5px; text-align: left; }`,
    `<h2>${h1 ? 'Schedule H1' : 'Prescription'} Register, ${esc(document.getElementById('registerMonth').value)}</h2>
     <p>${esc(s.businessName)}, ${esc(s.businessAddress)}${s.drugLicenseNo ? ` • D.L. No: ${esc(s.drugLicenseNo)}` : ''}</p>
     ${document.getElementById('registerTable').innerHTML}`);
}

// ============ REFILL REMINDERS ============
let refillList = [];

async function loadRefills() {
  if (!isMedical()) return;
  try {
    refillList = await loadList('/refills');
    document.getElementById('refillList').innerHTML = refillList.map(r => `
      <div class="expiry-row">
        <div><strong>${esc(r.name)}</strong><div class="sub-line">${esc(r.medicines || `Bill ${r.invoiceNo}`)} • runs out ${shortDate(r.refillDate)}</div></div>
        <div class="row-actions">
          <button class="btn-primary btn-small" onclick="sendRefill('${r.id}')">WhatsApp</button>
          <button class="btn-secondary btn-small" onclick="finishRefill('${r.id}')">Done</button>
        </div>
      </div>
    `).join('') || '<div class="chip">No medicine runs out in the next 3 days ✓</div>';
  } catch (error) {
    showError(error.message);
  }
}

// The message does not name the medicine, because others may see the phone
function sendRefill(id) {
  const refill = refillList.find(r => r.id === id);
  openWhatsApp(refill.phone, `Namaste ${refill.name} ji, aapki dawai khatam hone wali hai. Nayi dawai ke liye ${allData.settings.businessName} par aayein ya yahin message karein. Dhanyavaad!`);
}

async function finishRefill(id) {
  try {
    await postJson(`/refills/${id}/done`, {});
    await loadRefills();
  } catch (error) {
    showError(error.message);
  }
}
