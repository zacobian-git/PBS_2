// Shop type, medicine details, udhaar khata and returns. Uses the helpers in pbs.js.

const EXPIRY_WARNING_DAYS = 90;

function rupees(value) {
  return `${getCurrencySymbol()}${Number(value || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function shortDate(value) {
  return parseDbDate(value).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' });
}

function daysFromToday(value) {
  const day = parseDbDate(value);
  return Math.round((day.setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
}

function todayIso() {
  return new Date().toLocaleDateString('en-CA'); // YYYY-MM-DD in local time
}

// Run a CSS animation again on an element that is already on the page
function playOnce(element, className) {
  element.classList.remove(className);
  void element.offsetWidth;
  element.classList.add(className);
}

function postJson(path, data) {
  return apiFetch(`${API_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data)
  }).then(r => r.json());
}

// ============ SHOP TYPE ============
function isMedical() {
  return allData.settings?.shopType === 'medical';
}

// CSS hides .medical-only parts for a general store
function applyShopType(type) {
  document.body.dataset.shopType = type || 'general';
  document.body.dataset.gst = allData.settings?.gstMode || 'off';
}

// ============ MEDICINE DETAILS ============
function readExtraFields(prefix) {
  return {
    genericName: document.getElementById(`${prefix}GenericName`).value.trim(),
    manufacturer: document.getElementById(`${prefix}Manufacturer`).value.trim(),
    rack: document.getElementById(`${prefix}Rack`).value.trim(),
    prescriptionRequired: document.getElementById(`${prefix}Rx`).checked,
    scheduleH1: document.getElementById(`${prefix}H1`).checked,
    ...readRetailFields(prefix)
  };
}

function fillExtraFields(prefix, product) {
  document.getElementById(`${prefix}GenericName`).value = product.genericName || '';
  document.getElementById(`${prefix}Manufacturer`).value = product.manufacturer || '';
  document.getElementById(`${prefix}Rack`).value = product.rack || '';
  document.getElementById(`${prefix}Rx`).checked = Boolean(product.prescriptionRequired);
  document.getElementById(`${prefix}H1`).checked = Boolean(product.scheduleH1);
  fillRetailFields(prefix, product);
}

function formatExpiry(date) {
  return `${date.slice(5, 7)}/${date.slice(0, 4)}`;
}

function expiryBadge(date) {
  const days = daysFromToday(date);
  const style = days < 0 ? 'badge-danger' : days <= EXPIRY_WARNING_DAYS ? 'badge-warning' : 'badge-info';
  return `<span class="badge ${style}">${days < 0 ? 'Expired' : 'Exp'} ${esc(formatExpiry(date))}</span>`;
}

// Salt, rack and expiry under a product name
function medicineInfo(product) {
  if (!isMedical()) return '';
  const text = [product.genericName, product.rack && `Rack ${product.rack}`].filter(Boolean).join(' • ');
  return `
    ${text ? `<div class="sub-line">${esc(text)}</div>` : ''}
    ${product.prescriptionRequired ? `<span class="badge badge-danger">${product.scheduleH1 ? 'H1' : 'Rx'}</span>` : ''}
    ${product.nearestExpiry ? expiryBadge(product.nearestExpiry) : ''}
  `;
}

// Batch and expiry under an item on a bill
function batchLine(item) {
  const parts = [item.batchNo && `Batch: ${item.batchNo}`, item.expiryDate && `Exp: ${formatExpiry(item.expiryDate)}`];
  const text = parts.filter(Boolean).join(' | ');
  return text ? `<div style="font-size: 10px; color: #777;">${esc(text)}</div>` : '';
}

function renderExpiryLists() {
  const soon = (allData.batches || []).filter(b => b.expiryDate && daysFromToday(b.expiryDate) <= EXPIRY_WARNING_DAYS);
  const canWriteOff = ['admin', 'manager', 'accountant'].includes(currentUser?.roleName);
  const html = soon.length === 0
    ? '<div class="chip">Nothing expires in the next 90 days ✓</div>'
    : soon.map(b => {
        const expired = daysFromToday(b.expiryDate) < 0;
        return `
          <div class="expiry-row ${expired ? 'expired' : ''}">
            <div>
              <strong>${esc(b.productName)}</strong>
              <div class="sub-line">Batch ${esc(b.batchNo || '-')}${b.rack ? ` • Rack ${esc(b.rack)}` : ''} • ${formatQty(b.quantity)} ${esc(b.unit || '')}</div>
            </div>
            <div class="row-actions">
              ${expiryBadge(b.expiryDate)}
              ${expired && canWriteOff ? `<button class="btn-danger btn-small" onclick="writeOffBatch('${b.id}')">Remove from stock</button>` : ''}
            </div>
          </div>
        `;
      }).join('');
  document.querySelectorAll('.expiry-list').forEach(list => { list.innerHTML = html; });
}

async function writeOffBatch(batchId) {
  const batch = allData.batches.find(b => b.id === batchId);
  if (!batch || !confirm(`Remove ${formatQty(batch.quantity)} of ${batch.productName} (batch ${batch.batchNo || '-'}) from stock?`)) return;
  try {
    await postJson('/stock-movements', {
      productId: batch.productId, batchId, type: 'out', quantity: batch.quantity, reason: 'Expired'
    });
    await loadAllData();
    showMessage('✓ Expired stock removed');
  } catch (error) {
    showError(error.message);
  }
}

function updateStockBatchFields() {
  const isStockIn = document.getElementById('stockType').value === 'in';
  document.getElementById('stockBatchFields').style.display = isStockIn ? '' : 'none';
}

// Show the udhaar and prescription fields only when this cart needs them
function updatePOSExtras() {
  const onCredit = document.getElementById('posPaymentMethod').value === 'Udhaar';
  const needsDoctor = isMedical() && posCart.some(item =>
    allData.products.find(p => p.id === item.productId)?.prescriptionRequired);
  document.getElementById('posCreditFields').classList.toggle('open', onCredit);
  document.getElementById('posRxFields').classList.toggle('open', needsDoctor);
}

// ============ UDHAAR KHATA ============
let khataList = [];
let khataCustomerId = null;

async function loadKhataPage() {
  document.getElementById('addOldDueBtn').style.display = currentUser.roleName === 'cashier' ? 'none' : '';
  const options = allData.customers.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  document.getElementById('khataOpenCustomer').innerHTML = `<option value="">Open any customer's khata...</option>${options}`;
  try {
    khataList = await loadList('/khata');
    renderKhata();
  } catch (error) {
    showError(error.message);
  }
}

function renderKhata() {
  const total = khataList.reduce((sum, k) => sum + k.due, 0);
  // The age is that of the customer's oldest unpaid bill
  const old = khataList.filter(k => daysFromToday(k.since) < -30).reduce((sum, k) => sum + k.due, 0);
  document.getElementById('khataTotal').textContent = rupees(total);
  document.getElementById('khataCount').textContent = khataList.length;
  document.getElementById('khataOld').textContent = rupees(old);

  const search = document.getElementById('khataSearch').value.toLowerCase().trim();
  const rows = khataList.filter(k => `${k.name} ${k.phone || ''}`.toLowerCase().includes(search));
  document.getElementById('khataTable').innerHTML = rows.length === 0
    ? `<tr><td colspan="6" class="empty-cell">${khataList.length ? 'No match' : 'No udhaar. All clear! 🎉'}</td></tr>`
    : rows.map(k => {
        const days = -daysFromToday(k.since);
        return `
          <tr>
            <td><strong>${esc(k.name)}</strong></td>
            <td>${esc(k.phone || '-')}</td>
            <td>${k.bills}</td>
            <td><span class="badge ${days > 30 ? 'badge-danger' : 'badge-info'}">${days <= 0 ? 'Today' : `${days} days`}</span></td>
            <td style="color: #e74c3c; font-weight: 700;">${rupees(k.due)}</td>
            <td>
              <button class="btn-primary btn-small" onclick="openKhata('${k.customerId}')">Khata / Jama</button>
              <button class="btn-secondary btn-small" onclick="sendReminder('${k.customerId}')">WhatsApp</button>
            </td>
          </tr>
        `;
      }).join('');
}

async function openKhata(customerId) {
  if (!customerId) return;
  try {
    const khata = await apiFetch(`${API_URL}/khata/${customerId}`).then(r => r.json());
    khataCustomerId = customerId;
    document.getElementById('khataCustomerName').textContent = `📒 ${khata.customer.name}`;
    document.getElementById('khataDue').textContent = rupees(khata.due);
    document.getElementById('khataPaymentForm').style.display = khata.due > 0 ? '' : 'none';
    document.getElementById('khataAmount').value = '';

    const labels = { bill: 'Bill', opening: 'Old udhaar', payment: 'Payment', refund: 'Refund', return: 'Return' };
    document.getElementById('khataLedger').innerHTML = khata.entries.length === 0
      ? '<tr><td colspan="5" class="empty-cell">No entries yet</td></tr>'
      : [...khata.entries].reverse().map(e => `
          <tr>
            <td>${shortDate(e.date)}</td>
            <td>${labels[e.type]} <span class="sub-line">${esc(e.invoiceNo)}${e.type === 'payment' ? ` • ${esc(e.method)}` : ''}</span></td>
            <td style="color: #e74c3c;">${e.amount > 0 ? rupees(e.amount) : ''}</td>
            <td style="color: #27ae60;">${e.amount < 0 ? rupees(-e.amount) : ''}</td>
            <td><strong>${rupees(e.balance)}</strong></td>
          </tr>
        `).join('');
    openModal('khataModal');
  } catch (error) {
    showError(error.message);
  }
}

let savingStoreForm = false; // stops a double click from saving twice
async function saveOnce(action) {
  if (savingStoreForm) return;
  savingStoreForm = true;
  try {
    await action();
  } catch (error) {
    showError(error.message);
  } finally {
    savingStoreForm = false;
  }
}

function saveKhataPayment() {
  return saveOnce(async () => {
    const amount = parseFloat(document.getElementById('khataAmount').value);
    if (!(amount > 0)) throw new Error('Enter the amount received');
    const result = await postJson(`/khata/${khataCustomerId}/payments`, {
      amount, method: document.getElementById('khataMethod').value
    });
    await loadAllData();
    await loadKhataPage();
    await openKhata(khataCustomerId);
    playOnce(document.getElementById('khataDue'), 'bump');
    showMessage(result.due > 0 ? `✓ Payment saved. ${rupees(result.due)} still due` : '✓ Payment saved. Khata is clear 🎉');
  });
}

function showOldDueModal() {
  document.getElementById('oldDueCustomer').innerHTML = '<option value="">Select Customer</option>' +
    allData.customers.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  document.getElementById('oldDueAmount').value = '';
  document.getElementById('oldDueNotes').value = '';
  document.getElementById('oldDueDate').value = todayIso();
  openModal('oldDueModal');
}

function saveOldDue() {
  return saveOnce(async () => {
    await postJson('/old-dues', {
      customerId: document.getElementById('oldDueCustomer').value,
      amount: document.getElementById('oldDueAmount').value,
      date: document.getElementById('oldDueDate').value,
      notes: document.getElementById('oldDueNotes').value
    });
    closeModal('oldDueModal');
    await loadAllData();
    await loadKhataPage();
    showMessage('✓ Old udhaar added');
  });
}

function whatsAppLink(phone, text) {
  let digits = (phone || '').replace(/\D/g, '').replace(/^0+/, '');
  if (digits.length === 10) digits = `91${digits}`;
  if (digits.length < 11) return null;
  return `https://wa.me/${digits}?text=${encodeURIComponent(text)}`;
}

function reminderLink(entry) {
  const shop = allData.settings.businessName || 'hamari dukaan';
  return whatsAppLink(entry.phone, `Namaste ${entry.name} ji, ${shop} mein aapka ${rupees(entry.due)} udhaar baaki hai. Kripya samay par jama kar dein. Dhanyavaad!`);
}

// Opens WhatsApp with the message filled in. The shopkeeper presses send.
function sendReminder(customerId) {
  const link = reminderLink(khataList.find(k => k.customerId === customerId));
  if (!link) {
    showError('This customer has no valid phone number');
    return;
  }
  window.open(link, '_blank', 'noopener');
}

// ============ RETURNS ============
let returnInvoice = null;

function canReturn(invoice) {
  return allowedPages.includes('returns') && invoice.kind === 'sale' && invoice.items.some(i => leftToReturn(i) > 0);
}

// Items sold loose are returned in tablets or pieces, not in packs
function unitsPerPack(item) {
  return item.looseUnit ? item.packSize : 1;
}

function leftToReturn(item) {
  return Math.round((item.quantity - (item.returnedQty || 0)) * unitsPerPack(item) * 1000) / 1000;
}

async function loadReturnsPage() {
  try {
    const returns = await loadList('/returns');
    document.getElementById('returnsTable').innerHTML = returns.length === 0
      ? '<tr><td colspan="8" class="empty-cell">No returns yet</td></tr>'
      : returns.map(r => `
          <tr>
            <td>${shortDate(r.returnDate)}</td>
            <td>${esc(r.invoiceNo)}</td>
            <td>${esc(r.customerName || 'Walk-in Customer')}</td>
            <td>${r.items.map(i => `${esc(i.name)} × ${esc(itemQty(i))}${i.restocked ? '' : ' <span class="sub-line">not restocked</span>'}`).join('<br>') || 'Whole bill'}</td>
            <td>${esc(r.reason || '-')}</td>
            <td>${rupees(r.totalAmount)}</td>
            <td>${r.refundAmount > 0 && r.status === 'Approved' ? `${rupees(r.refundAmount)} <span class="sub-line">${esc(r.refundMethod || '')}</span>` : '-'}</td>
            <td>${r.status === 'Pending'
              ? `<button class="btn-primary btn-small" onclick="approveReturn('${r.id}')">Approve</button>`
              : '<span class="badge badge-success">Done</span>'}</td>
          </tr>
        `).join('');
  } catch (error) {
    showError(error.message);
  }
}

async function approveReturn(id) {
  if (!confirm('Approve the return of this whole bill?')) return;
  try {
    await apiFetch(`${API_URL}/returns/${id}/approve`, { method: 'PUT' });
    await loadAllData();
    await loadReturnsPage();
    showMessage('✓ Return approved');
  } catch (error) {
    showError(error.message);
  }
}

function showReturnModal(invoiceId = null) {
  returnInvoice = null;
  document.getElementById('returnDetails').style.display = 'none';
  document.getElementById('returnInvoiceSearchGroup').style.display = invoiceId ? 'none' : '';
  document.getElementById('returnInvoiceSearch').value = '';
  if (invoiceId) selectReturnInvoice(invoiceId);
  else searchReturnInvoices();
  openModal('returnModal');
}

function searchReturnInvoices() {
  const search = document.getElementById('returnInvoiceSearch').value.toLowerCase().trim();
  const matches = allData.invoices.filter(inv => canReturn(inv) &&
    [inv.invoiceNo, inv.customerName, ...inv.items.map(i => i.description)]
      .some(text => (text || '').toLowerCase().includes(search))).slice(0, 8);
  document.getElementById('returnInvoiceResults').innerHTML = matches.map(inv => `
    <div class="pick-item" onclick="selectReturnInvoice('${inv.id}')">
      <div><strong>${esc(inv.invoiceNo)}</strong> ${esc(inv.customerName || 'Walk-in Customer')}
        <div class="sub-line">${esc(inv.items.map(i => i.description).join(', '))}</div></div>
      <div>${rupees(inv.total)}<div class="sub-line">${shortDate(inv.invoiceDate || inv.createdAt)}</div></div>
    </div>
  `).join('') || '<div class="empty-cell">No bill found</div>';
}

function selectReturnInvoice(invoiceId) {
  returnInvoice = allData.invoices.find(i => i.id === invoiceId);
  document.getElementById('returnInvoiceResults').innerHTML = '';
  document.getElementById('returnInvoiceInfo').innerHTML =
    `<strong>${esc(returnInvoice.invoiceNo)}</strong> • ${esc(returnInvoice.customerName || 'Walk-in Customer')} • Total ${rupees(returnInvoice.total)}` +
    (returnInvoice.dueAmount > 0 ? ` • <span style="color: #e74c3c;">Udhaar ${rupees(returnInvoice.dueAmount)}</span>` : '');
  document.getElementById('returnItems').innerHTML = returnInvoice.items.map(item => {
    const left = leftToReturn(item);
    return `
      <tr data-item-id="${item.id}">
        <td>${esc(item.description)}${batchLine(item)}</td>
        <td>${esc(itemQty(item))}${item.returnedQty > 0 ? `<div class="sub-line">${esc(itemQty(item, item.returnedQty))} returned</div>` : ''}</td>
        <td><input type="number" class="return-qty" value="0" min="0" max="${left}" step="any" ${left > 0 ? '' : 'disabled'} oninput="updateReturnSummary()">
          ${left > 0 ? `<button class="btn-secondary btn-small" onclick="fillReturnQty(this, ${left})">All</button>` : ''}</td>
        <td><input type="checkbox" class="return-restock" checked title="Untick for damaged or expired items"></td>
      </tr>
    `;
  }).join('');
  document.getElementById('returnDetails').style.display = 'block';
  updateReturnSummary();
}

function fillReturnQty(button, quantity) {
  button.parentElement.querySelector('.return-qty').value = quantity;
  updateReturnSummary();
}

function readReturnItems() {
  return [...document.querySelectorAll('#returnItems tr')].map(row => ({
    invoiceItemId: Number(row.dataset.itemId),
    quantity: parseFloat(row.querySelector('.return-qty').value) || 0,
    loose: Boolean(returnInvoice.items.find(i => i.id === Number(row.dataset.itemId)).looseUnit),
    restock: row.querySelector('.return-restock').checked
  })).filter(item => item.quantity > 0);
}

// Same calculation as create_return() in app/sales.py, which has the final say
function updateReturnSummary() {
  const inv = returnInvoice;
  const items = readReturnItems();
  const remaining = roundMoney(inv.total - (inv.returnedAmount || 0));
  const everything = inv.items.every(i => leftToReturn(i) === (items.find(r => r.invoiceItemId === i.id)?.quantity || 0));
  const goods = items.reduce((sum, r) => {
    const item = inv.items.find(i => i.id === r.invoiceItemId);
    return sum + r.quantity / unitsPerPack(item) * item.price;
  }, 0);
  const value = everything ? remaining
    : Math.min(inv.subtotal > 0 ? roundMoney(goods * inv.total / inv.subtotal) : 0, remaining);
  const refund = Math.max(roundMoney(inv.paidAmount - (remaining - value)), 0);

  document.getElementById('saveReturnBtn').disabled = items.length === 0;
  document.getElementById('returnRefundMethod').disabled = refund <= 0;
  document.getElementById('returnSummary').innerHTML = items.length === 0
    ? 'Enter the quantity that came back.'
    : `Return value <strong>${rupees(value)}</strong>` +
      (value - refund > 0.004 ? ` • Udhaar reduces by <strong>${rupees(value - refund)}</strong>` : '') +
      ` • Give back <strong style="color: #e74c3c;">${rupees(refund)}</strong>`;
}

function saveReturn() {
  return saveOnce(async () => {
    const result = await postJson('/returns', {
      invoiceId: returnInvoice.id,
      items: readReturnItems(),
      reason: document.getElementById('returnReason').value,
      refundMethod: document.getElementById('returnRefundMethod').value
    });
    closeModal('returnModal');
    await loadAllData();
    if (document.getElementById('returns').classList.contains('active')) await loadReturnsPage();
    const refund = result.return.refundAmount;
    showMessage(refund > 0 ? `✓ Return done. Give back ${rupees(refund)}` : '✓ Return done. Nothing to give back');
  });
}

// ============ ONLINE BACKUP (admin only) ============
let restoreId = null;

function backupTime(value) {
  return new Date(value).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function sendBackupRequest(method, path, data) {
  return apiFetch(`${API_URL}/backup${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data || {})
  }).then(r => r.json());
}

// Warn on the dashboard when no backup went through for two days
async function checkBackup() {
  const warning = document.getElementById('backupWarning');
  warning.style.display = 'none';
  if (currentUser?.roleName !== 'admin') return;
  try {
    const status = await apiFetch(`${API_URL}/backup`).then(r => r.json());
    const late = !status.lastSuccess || Date.now() - new Date(status.lastSuccess) > 2 * 86400000;
    if (!status.configured || !late || !status.lastError) return;
    warning.textContent = `⚠️ Online backup is not working: ${status.lastError}`;
    warning.style.display = 'block';
  } catch (error) {
    console.error(error);
  }
}

async function loadBackupCard() {
  const isAdmin = currentUser?.roleName === 'admin';
  document.getElementById('backupCard').style.display = isAdmin ? '' : 'none';
  if (!isAdmin) return;
  try {
    const status = await apiFetch(`${API_URL}/backup`).then(r => r.json());
    document.getElementById('backupConnect').style.display = status.configured ? 'none' : '';
    document.getElementById('backupTools').style.display = status.configured ? '' : 'none';
    document.getElementById('backupDisconnect').style.display = status.fixed ? 'none' : '';
    document.getElementById('backupStatus').innerHTML = !status.configured
      ? 'Backup is off. Connect an online database to start.'
      : `Connected to <strong>${esc(status.host)}</strong><br>` +
        (status.lastSuccess ? `✓ Last backup: ${backupTime(status.lastSuccess)}` : 'No backup from this computer yet') +
        (status.lastError ? `<br><span style="color: #c0392b;">${esc(status.lastError)}</span>` : '');
    if (!status.configured) return;

    const list = document.getElementById('backupList');
    list.innerHTML = '<div class="empty-cell">Loading...</div>';
    try {
      const copies = await apiFetch(`${API_URL}/backup/copies`).then(r => r.json());
      list.innerHTML = copies.map(c => `
        <div class="expiry-row backup-row">
          <div><strong>${backupTime(c.createdAt)}</strong>
            <div class="sub-line">${esc(c.shopName || '')} • ${c.invoices} bills • ${c.products} products • ${c.customers} customers • ${Math.ceil(c.size / 1024)} KB</div></div>
          <button class="btn-secondary btn-small" data-info="${esc(`${backupTime(c.createdAt)} • ${c.invoices} bills`)}" onclick="showRestoreModal(${c.id}, this.dataset.info)">Restore</button>
        </div>
      `).join('') || '<div class="empty-cell">No backups yet</div>';
    } catch (error) {
      list.innerHTML = `<div class="empty-cell">${esc(error.message)}</div>`;
    }
  } catch (error) {
    showError(error.message);
  }
}

function connectBackup() {
  return saveOnce(async () => {
    const field = document.getElementById('backupUrl');
    if (!field.value.trim()) throw new Error('Paste the connection string');
    showMessage('Connecting...');
    await sendBackupRequest('PUT', '/connection', { url: field.value });
    field.value = '';
    await loadBackupCard();
    showMessage('✓ Online backup is on');
  });
}

function disconnectBackup() {
  if (!confirm('Stop the daily backup? Backups already online stay there.')) return;
  return saveOnce(async () => {
    await sendBackupRequest('PUT', '/connection', { url: '' });
    await loadBackupCard();
  });
}

function runBackup() {
  return saveOnce(async () => {
    showMessage('Backup is running...');
    try {
      await sendBackupRequest('POST', '/copies');
      showMessage('✓ Backup saved online');
    } finally {
      await loadBackupCard();
    }
  });
}

function showRestoreModal(id, info) {
  restoreId = id;
  document.getElementById('restoreInfo').textContent = info;
  document.getElementById('restorePassword').value = '';
  openModal('restoreModal');
}

function restoreBackup() {
  return saveOnce(async () => {
    await sendBackupRequest('POST', `/copies/${restoreId}/restore`, {
      adminPassword: document.getElementById('restorePassword').value
    });
    closeModal('restoreModal');
    alert('Backup restored. Please log in again.');
    logout(true);
  });
}
