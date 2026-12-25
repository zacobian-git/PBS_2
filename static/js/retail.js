// Loose sale, offers, GST on bills, receipts, labels, product import and phone access.

const CART_STEP = { pack: 1, loose: 1, gram: 100, amount: 10 }; // added when a product is tapped again
const MEASURED = { Kilogram: 'Gram', Liter: 'ml' };

function findProduct(id) {
  return allData.products.find(p => p.id === id);
}

function formatQty(value) {
  return String(Math.round((value || 0) * 1000) / 1000);
}

// "9 Strip + 7 Tablet" for packs that are sold loose, else a plain number
function stockText(product, stock = product.stock) {
  if (!(product.packSize > 1)) return formatQty(stock);
  const pieces = Math.round(stock * product.packSize);
  const packs = Math.floor(pieces / product.packSize);
  const loose = pieces - packs * product.packSize;
  return `${packs} ${product.unit}${loose ? ` + ${loose} ${product.looseUnit}` : ''}`;
}

// ============ PRODUCT FORM ============
const RETAIL_FIELDS = { Mrp: 'mrp', OfferBuy: 'offerBuy', OfferFree: 'offerFree', PackSize: 'packSize', GstRate: 'gstRate' };

function readRetailFields(prefix) {
  const values = {
    hsn: document.getElementById(`${prefix}Hsn`).value.trim(),
    looseUnit: document.getElementById(`${prefix}LooseUnit`).value.trim()
  };
  Object.entries(RETAIL_FIELDS).forEach(([id, field]) => {
    values[field] = parseFloat(document.getElementById(prefix + id).value) || 0;
  });
  values.packSize = values.packSize || 1;
  return values;
}

function fillRetailFields(prefix, product) {
  document.getElementById(`${prefix}Hsn`).value = product.hsn || '';
  document.getElementById(`${prefix}LooseUnit`).value = product.looseUnit || '';
  Object.entries(RETAIL_FIELDS).forEach(([id, field]) => {
    const value = product[field] || 0;
    document.getElementById(prefix + id).value = value > (field === 'packSize' ? 1 : 0) ? value : '';
  });
}

// ============ CART ============
// A cart item keeps what was typed (entered) and in which unit (mode).
// The same calculation as _quantity_and_price() in app/sales.py.

function round6(value) {
  return Math.round(value * 1e6) / 1e6;
}

function offerPrice(product, quantity, price) {
  const { offerBuy: buy, offerFree: free } = product || {};
  if (!buy || !free || !Number.isInteger(quantity) || quantity <= 0) return { price, offer: '' };
  const freeItems = Math.floor(quantity / (buy + free)) * free;
  if (!freeItems) return { price, offer: '' };
  return { price: round6(price * (quantity - freeItems) / quantity), offer: `${buy} + ${free} free` };
}

function cartQuantity(item) {
  const product = findProduct(item.productId);
  if (item.mode === 'loose') return round6(item.entered / (product?.packSize || 1));
  if (item.mode === 'gram') return round6(item.entered / 1000);
  if (item.mode === 'amount') return round6(item.entered / item.price);
  return item.entered;
}

function cartLine(item) {
  const product = findProduct(item.productId);
  const quantity = cartQuantity(item);
  const { price, offer } = item.mode === 'pack' ? offerPrice(product, quantity, item.price) : { price: item.price, offer: '' };
  let note = `× ₹${item.price.toFixed(2)}`;
  if (item.mode === 'loose') note = `× ₹${(item.price / product.packSize).toFixed(2)}`;
  if (item.mode === 'gram') note = `at ₹${item.price.toFixed(2)} / ${item.unit}`;
  if (item.mode === 'amount') note = `= ${formatQty(quantity)} ${item.unit}`;
  return { quantity, total: price * quantity, offer, note };
}

function cartItemFits(item) {
  const product = findProduct(item.productId);
  return !product || cartQuantity(item) <= product.sellable + 0.0001;
}

function cartModeSelect(item, idx) {
  const product = findProduct(item.productId);
  const modes = [['pack', item.unit]];
  if (product?.packSize > 1) modes.push(['loose', product.looseUnit]);
  if (MEASURED[item.unit]) modes.push(['gram', MEASURED[item.unit]], ['amount', '₹ worth']);
  if (modes.length === 1) return `<span class="sub-line">${esc(item.unit)}</span>`;
  return `<select onchange="setCartMode(${idx}, this.value)">${modes.map(([mode, label]) =>
    `<option value="${mode}" ${mode === item.mode ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select>`;
}

function setCartMode(idx, mode) {
  const changed = { ...posCart[idx], mode, entered: CART_STEP[mode] };
  if (cartItemFits(changed)) posCart[idx] = changed;
  else showError('Insufficient stock');
  updatePOSCart();
}

// What the server needs to bill this cart item
function saleItem(item) {
  return {
    productId: item.productId,
    price: item.price,
    mode: item.mode === 'gram' ? 'pack' : item.mode,
    quantity: item.mode === 'gram' ? cartQuantity(item) : item.entered
  };
}

// Close to what the server will store. It rounds every line, this rounds once.
function includedGst(lines, subtotal, total) {
  if (!subtotal) return 0;
  return roundMoney(lines.reduce((sum, { total: amount, product }) => {
    const rate = product?.gstRate || 0;
    return sum + amount * total / subtotal * rate / (100 + rate);
  }, 0));
}

// Other brands with the same salt, when this one cannot be sold. Returns false if there are none.
function showAlternatives(product) {
  const salt = (product.genericName || '').toLowerCase().replace(/\s+/g, ' ').trim();
  const others = isMedical() && salt ? allData.products.filter(p => p.id !== product.id && p.sellable > 0 &&
    (p.genericName || '').toLowerCase().replace(/\s+/g, ' ').trim() === salt) : [];
  if (others.length === 0) return false;
  document.getElementById('alternativesInfo').textContent =
    `${product.name} is not in stock. These have the same salt: ${product.genericName}`;
  document.getElementById('alternativesList').innerHTML = others.map(p => `
    <div class="pick-item" onclick="closeModal('alternativesModal'); addToCart('${p.id}')">
      <div><strong>${esc(p.name)}</strong><div class="sub-line">${esc(p.manufacturer || '')} ${p.rack ? `• Rack ${esc(p.rack)}` : ''}</div></div>
      <div>₹${p.price.toFixed(2)}<div class="sub-line">${esc(stockText(p, p.sellable))}</div></div>
    </div>
  `).join('');
  openModal('alternativesModal');
  return true;
}

// ============ ITEMS ON A BILL ============
function itemQty(item, quantity = item.quantity) {
  if (item.looseUnit) return `${formatQty(quantity * item.packSize)} ${item.looseUnit}`;
  return `${formatQty(quantity)} ${item.unit || findProduct(item.productId)?.unit || ''}`.trim();
}

function itemRate(item) {
  const price = item.listPrice || item.price;
  return item.looseUnit ? price / item.packSize : price;
}

function itemDetails(item) {
  const text = [
    item.offer && `Offer: ${item.offer}`,
    item.mrp > 0 && `MRP: ₹${item.mrp.toFixed(2)}`,
    item.taxable != null && `GST ${formatQty(item.gstRate)}%`,
    item.taxable != null && item.hsn && `HSN ${item.hsn}`
  ].filter(Boolean).join(' | ');
  return text ? `<div style="font-size: 10px; color: #777;">${esc(text)}</div>` : '';
}

function gstByRate(invoice) {
  const rates = {};
  (invoice.items || []).filter(i => i.gstAmount > 0).forEach(i => {
    const row = rates[i.gstRate] ||= { rate: i.gstRate, taxable: 0, tax: 0 };
    row.taxable += i.taxable;
    row.tax += i.gstAmount;
  });
  return Object.values(rates).sort((a, b) => a.rate - b.rate).map(row => {
    const tax = roundMoney(row.tax);
    const cgst = Math.floor(Math.round(tax * 100) / 2) / 100;
    return { ...row, taxable: roundMoney(row.taxable), cgst, sgst: roundMoney(tax - cgst) };
  });
}

function gstTable(invoice) {
  const rows = invoice.taxInclusive ? gstByRate(invoice) : [];
  if (rows.length === 0) return '';
  const cell = 'padding: 4px 8px; text-align: right;';
  return `
    <table style="width: 100%; border-collapse: collapse; margin-top: 16px; font-size: 10px; color: #555;">
      <tr style="border-bottom: 1px solid #ddd;"><th style="padding: 4px 8px; text-align: left;">GST included</th><th style="${cell}">Taxable</th><th style="${cell}">CGST</th><th style="${cell}">SGST</th></tr>
      ${rows.map(r => `<tr><td style="padding: 4px 8px;">${formatQty(r.rate)}%</td><td style="${cell}">${r.taxable.toFixed(2)}</td><td style="${cell}">${r.cgst.toFixed(2)}</td><td style="${cell}">${r.sgst.toFixed(2)}</td></tr>`).join('')}
    </table>`;
}

function savedAmount(items) {
  return items.reduce((sum, i) => sum + Math.max((i.mrp || i.listPrice || i.price) - i.price, 0) * i.quantity, 0);
}

function savedLine(items) {
  const saved = savedAmount(items);
  return saved >= 0.01 ? `<div style="text-align: right; margin-top: 10px; font-size: 11px; color: #27ae60; font-weight: 700;">You saved ₹${saved.toFixed(2)}</div>` : '';
}

// ============ THERMAL RECEIPT ============
function openPrintWindow(title, css, body) {
  const win = window.open('', '', 'height=600,width=800');
  if (!win) {
    showError('Allow pop-ups for this page to print');
    return;
  }
  win.document.write(`<!DOCTYPE html><html><head><title>${esc(title)}</title><style>${css}</style></head><body>${body}</body></html>`);
  win.document.close();
  // Barcode pictures must be there before printing
  const images = [...win.document.images].map(img => img.complete ? null : new Promise(done => { img.onload = img.onerror = done; }));
  Promise.all(images).then(() => win.print());
}

function receiptHtml(inv) {
  const s = allData.settings;
  const customer = allData.customers.find(c => c.id === inv.customerId);
  const line = (left, right, bold) => `<div class="row ${bold ? 'bold' : ''}"><span>${left}</span><span>${right}</span></div>`;
  const cash = value => `₹${Number(value || 0).toFixed(2)}`;
  const saved = savedAmount(inv.items);
  return `
    <div class="center"><div class="big">${esc(s.businessName)}</div>${esc(s.businessAddress)}<br>Ph: ${esc(s.businessPhone)}
      ${s.gstNumber ? `<br>GSTIN: ${esc(s.gstNumber)}` : ''}${isMedical() && s.drugLicenseNo ? `<br>D.L. No: ${esc(s.drugLicenseNo)}` : ''}</div>
    <hr>${inv.taxInclusive ? '<div class="center bold">TAX INVOICE</div>' : ''}
    <div>${esc(inv.invoiceNo)}</div><div>${esc(inv.today)}</div>
    ${customer ? `<div>${esc(customer.name)}${customer.phone ? `, ${esc(customer.phone)}` : ''}</div>` : ''}
    ${inv.patientName ? `<div>Patient: ${esc(inv.patientName)}</div>` : ''}${inv.doctorName ? `<div>Doctor: ${esc(inv.doctorName)}</div>` : ''}
    <hr>
    ${inv.items.map(i => `<div>${esc(i.description || i.name)}</div>
      ${line(`&nbsp;${esc(itemQty(i))} × ${itemRate(i).toFixed(2)}`, (i.price * i.quantity).toFixed(2))}${batchLine(i)}${itemDetails(i)}`).join('')}
    <hr>
    ${inv.discountAmount > 0 ? line('Subtotal', cash(inv.subtotal)) + line('Discount', `-${cash(inv.discountAmount)}`) : ''}
    ${!inv.taxInclusive && inv.taxAmount > 0 ? line(esc(s.taxName || 'Tax'), cash(inv.taxAmount)) : ''}
    <div class="big">${line('TOTAL', cash(inv.total))}</div>
    ${inv.returnedAmount > 0 ? line('Returned', `-${cash(inv.returnedAmount)}`) : ''}
    ${line('Paid', cash(inv.paidAmount))}${inv.balance > 0 ? line('Udhaar', cash(inv.balance), true) : ''}
    ${inv.taxInclusive ? gstByRate(inv).map(r => `<div class="small">GST ${formatQty(r.rate)}%: CGST ${r.cgst.toFixed(2)} + SGST ${r.sgst.toFixed(2)} on ${r.taxable.toFixed(2)}</div>`).join('') : ''}
    ${saved >= 0.01 ? `<div class="center bold">You saved ${cash(saved)}</div>` : ''}
    <hr><div class="center">Thank you, visit again!</div>`;
}

function printReceipt(invoice, width) {
  const printable = width === '58' ? 48 : 72;
  openPrintWindow('Bill', `
    @page { size: ${width}mm auto; margin: 0; }
    body { width: ${printable}mm; margin: 0 auto; padding: 2mm 0 6mm; font: ${width === '58' ? 11 : 12}px/1.35 'Courier New', monospace; color: #000; }
    .row { display: flex; justify-content: space-between; gap: 6px; }
    .center { text-align: center; } .bold { font-weight: bold; } .big { font-size: 1.25em; font-weight: bold; } .small { font-size: 0.85em; }
    div { color: #000 !important; overflow-wrap: anywhere; } hr { border: none; border-top: 1px dashed #000; margin: 4px 0; }
  `, receiptHtml(invoice));
}

// ============ BILL ON WHATSAPP ============
function billText(inv) {
  return [
    `*${allData.settings.businessName}*`,
    `Bill: ${inv.invoiceNo} (${inv.today})`,
    '',
    ...inv.items.map(i => `${i.description || i.name}: ${itemQty(i)} = ₹${(i.price * i.quantity).toFixed(2)}`),
    '',
    inv.discountAmount > 0 ? `Discount: ₹${inv.discountAmount.toFixed(2)}` : null,
    `*Total: ₹${inv.total.toFixed(2)}*`,
    inv.balance > 0 ? `Udhaar baaki: ₹${inv.balance.toFixed(2)}` : null,
    'Dhanyavaad!'
  ].filter(line => line !== null).join('\n');
}

// Without a phone number WhatsApp asks whom to send it to
function openWhatsApp(phone, text) {
  window.open(whatsAppLink(phone, text) || `https://wa.me/?text=${encodeURIComponent(text)}`, '_blank', 'noopener');
}

function sendBillOnWhatsApp() {
  const inv = window.currentInvoiceData;
  openWhatsApp(allData.customers.find(c => c.id === inv.customerId)?.phone, billText(inv));
}

// ============ IMPORT ============
function showImportModal() {
  document.getElementById('importFile').value = '';
  document.getElementById('importResult').innerHTML = '';
  document.getElementById('importButton').style.display = 'none';
  openModal('importModal');
}

function downloadImportSample() {
  const rows = [['Name', 'Price', 'MRP', 'Cost', 'Stock', 'Unit', 'Category', 'Barcode', 'GST', 'HSN'],
    ['Parle-G 100g', '10', '10', '8.5', '48', 'Pieces', 'Biscuit', '', '5', '1905']];
  if (isMedical()) {
    rows[0].push('Salt', 'Company', 'Rack', 'Batch', 'Expiry', 'Pack size');
    rows[1].push('', '', '', '', '', '');
    rows.push(['Paracetamol 500', '18', '20', '12', '20', 'Strip', 'Tablet', '', '5', '3004', 'Paracetamol 500mg', 'ABC', 'A-3', 'B123', '03/2028', '10']);
  }
  downloadCsv('products-sample.csv', rows);
}

async function sendImport(preview) {
  const form = new FormData();
  form.append('file', document.getElementById('importFile').files[0]);
  if (preview) form.append('preview', '1');
  return apiFetch(`${API_URL}/products/import`, { method: 'POST', body: form }).then(r => r.json());
}

async function previewImport() {
  const button = document.getElementById('importButton');
  const box = document.getElementById('importResult');
  button.style.display = 'none';
  box.innerHTML = '';
  if (!document.getElementById('importFile').files[0]) return;
  try {
    const result = await sendImport(true);
    box.innerHTML = `
      <div class="info-strip"><strong>${result.added}</strong> products are ready.${result.problemCount ? ` <strong>${result.problemCount}</strong> rows will be skipped:` : ''}</div>
      ${result.problems.map(p => `<div class="sub-line">Row ${p.row}: ${esc(p.name || '-')} – ${esc(p.problem)}</div>`).join('')}`;
    button.textContent = `Import ${result.added} products`;
    button.style.display = result.added ? '' : 'none';
  } catch (error) {
    showError(error.message);
  }
}

function runImport() {
  return saveOnce(async () => {
    const result = await sendImport(false);
    closeModal('importModal');
    await loadAllData();
    showMessage(`✓ ${result.added} products added`);
  });
}

// ============ BARCODE LABELS ============
const MAX_LABELS = 500;
let labelCounts = {};

function showLabelsModal() {
  labelCounts = {};
  document.getElementById('labelSearch').value = '';
  renderLabelProducts();
  openModal('labelsModal');
}

function renderLabelProducts() {
  const search = document.getElementById('labelSearch').value.toLowerCase().trim();
  document.getElementById('labelProducts').innerHTML = allData.products
    .filter(p => (p.barcode || p.sku) && p.name.toLowerCase().includes(search)).slice(0, 50).map(p => `
      <div class="pick-item">
        <div><strong>${esc(p.name)}</strong><div class="sub-line">${esc(p.barcode || p.sku)} • ₹${p.price.toFixed(2)}</div></div>
        <input type="number" class="return-qty" min="0" step="1" value="${labelCounts[p.id] || 0}" title="Number of labels" oninput="labelCounts['${p.id}'] = parseInt(this.value) || 0">
      </div>
    `).join('') || '<div class="empty-cell">No products found</div>';
}

async function printLabels() {
  const labels = Object.entries(labelCounts).flatMap(([id, count]) => Array(Math.min(Math.max(count, 0), MAX_LABELS)).fill(findProduct(id)));
  if (labels.length === 0) { showError('Enter how many labels you need'); return; }
  if (labels.length > MAX_LABELS) { showError(`Print at most ${MAX_LABELS} labels at once`); return; }
  // Loaded here first, because the print window cannot be relied on to fetch them
  const images = {};
  try {
    await Promise.all([...new Set(labels)].map(async p => {
      const response = await apiFetch(`${API_URL}/barcode/${encodeURIComponent(p.barcode || p.sku)}?plain=1`)
        .catch(() => { throw new Error(`${p.name}: no barcode can be made from "${p.barcode || p.sku}". Change its SKU to English letters or numbers.`); });
      images[p.id] = URL.createObjectURL(await response.blob());
    }));
  } catch (error) {
    showError(error.message);
    return;
  }
  const size = document.getElementById('labelSize').value;
  const [width, height] = size === 'A4' ? [38, 21] : size.split('x');
  const page = size === 'A4'
    ? '@page { size: A4; margin: 10mm 8mm; } body { display: grid; grid-template-columns: repeat(5, 38mm); gap: 0 1mm; }'
    : `@page { size: ${width}mm ${height}mm; margin: 0; } .label { break-after: page; }`;
  openPrintWindow('Labels', `${page} body { margin: 0; font-family: Arial, sans-serif; color: #000; }
    .label { width: ${width}mm; height: ${height}mm; box-sizing: border-box; padding: 1mm; text-align: center; overflow: hidden; break-inside: avoid; }
    .name { font-size: 7.5pt; font-weight: bold; white-space: nowrap; overflow: hidden; } .price { font-size: 8pt; }
    .code { font-size: 6.5pt; line-height: 1; } img { display: block; width: 100%; height: ${height - 12}mm; }`,
    labels.map(p => `<div class="label"><div class="name">${esc(p.name)}</div>
      <img src="${images[p.id]}">
      <div class="code">${esc(p.barcode || p.sku)}</div>
      <div class="price">${p.mrp > p.price ? `MRP <s>₹${p.mrp.toFixed(2)}</s> ` : ''}<strong>₹${p.price.toFixed(2)}</strong></div></div>`).join(''));
}

// ============ PHONES ON THE SHOP'S WI-FI (admin only) ============
function showNetwork(status) {
  document.getElementById('lanAccess').checked = status.enabled || (status.fixed && status.active);
  document.getElementById('lanAccess').disabled = status.fixed;
  document.getElementById('networkInfo').innerHTML =
    status.active && (status.enabled || status.fixed) ? `Open <strong>${esc(status.address)}</strong> in the phone's browser. The phone must be on the same Wi-Fi. Everyone logs in with their own username.`
      : status.enabled ? 'Close the app and start it again to turn this on. The address will show here.'
      : status.active ? 'Close the app and start it again to turn this off.'
      : 'Off. Only this computer can open the app.';
}

async function loadNetworkCard() {
  const isAdmin = currentUser?.roleName === 'admin';
  document.getElementById('networkCard').style.display = isAdmin ? '' : 'none';
  if (!isAdmin) return;
  try {
    showNetwork(await apiFetch(`${API_URL}/network`).then(r => r.json()));
  } catch (error) {
    showError(error.message);
  }
}

function saveNetwork() {
  return saveOnce(async () => {
    showNetwork(await apiFetch(`${API_URL}/network`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: document.getElementById('lanAccess').checked })
    }).then(r => r.json()));
  });
}
