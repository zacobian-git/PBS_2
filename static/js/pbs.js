const API_URL = '/api';
const APP_CONFIG = window.APP_CONFIG || {};
const PAGE_ROUTES = APP_CONFIG.pageRoutes || { dashboard: '/' };
const ROUTE_TO_PAGE = Object.fromEntries(
  Object.entries(PAGE_ROUTES).map(([page, route]) => [route, page])
);
const INITIAL_PAGE = APP_CONFIG.initialPage || document.body?.dataset.initialPage || 'dashboard';
let allData = {
  invoices: [],
  customers: [],
  products: [],
  suppliers: [],
  payments: [],
  settings: {},
  stockMovements: [],
  expenses: []
};
let posCart = [];

function getCurrencySymbol() {
  return (allData.settings && allData.settings.currency) || '₹';
}

// Escape text before putting it in innerHTML. Use for every value that a user typed.
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

function roundMoney(value) {
  return Math.round((value + Number.EPSILON) * 100) / 100;
}

// The database stores times as UTC "YYYY-MM-DD HH:MM:SS"
function parseDbDate(value) {
  return new Date(/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/.test(value) ? value.replace(' ', 'T') + 'Z' : value);
}

// fetch() that throws the server's error message when a request fails
async function apiFetch(url, options) {
  const response = await fetch(url, options);
  if (response.ok) return response;

  let message = `Request failed (${response.status})`;
  try {
    const body = await response.json();
    message = body.error || body.message || message;
  } catch (e) { /* not JSON */ }

  // Session ended on the server: go back to the login page
  if (response.status === 401 && currentUser) {
    currentUser = null;
    window.location.reload();
  }
  const error = new Error(message);
  error.status = response.status;
  throw error;
}

// Load a list, or an empty one when this role may not see it
async function loadList(path) {
  try {
    return await (await apiFetch(`${API_URL}${path}`)).json();
  } catch (error) {
    if (error.status === 403) return [];
    throw error;
  }
}

// Initialize
let currentUser = null;
let allowedPages = [];

// Camera helpers used by barcode scanner to pick the most reliable camera
async function getPreferredCameraDeviceId() {
  if (!navigator.mediaDevices?.enumerateDevices) return null;
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const videoInputs = devices.filter(d => d.kind === 'videoinput');
    if (videoInputs.length === 0) return null;

    // Try to pick a back/rear/environment camera on mobile first
    const backCamera = videoInputs.find(d => /back|rear|environment/i.test(d.label));
    return (backCamera || videoInputs[0]).deviceId || null;
  } catch (error) {
    console.warn('Unable to list cameras:', error);
    return null;
  }
}

function buildVideoConstraints(preferredDeviceId) {
  const baseConstraints = {
    width: { ideal: 1280 },
    height: { ideal: 720 }
  };

  if (preferredDeviceId) {
    return { video: { ...baseConstraints, deviceId: { exact: preferredDeviceId } }, audio: false };
  }
  return { video: { ...baseConstraints, facingMode: { ideal: 'environment' } }, audio: false };
}

function getCurrentRoutePage() {
  return ROUTE_TO_PAGE[window.location.pathname] || INITIAL_PAGE || 'dashboard';
}

async function handleLogin(e) {
  e.preventDefault();
  const username = document.getElementById('username').value;
  const password = document.getElementById('password').value;
  const loginBtn = document.getElementById('loginBtn');
  const errorMsg = document.getElementById('loginErrorMsg');
  
  errorMsg.style.display = 'none';
  loginBtn.disabled = true;
  loginBtn.innerHTML = 'Logging in<span class="loading-dots"></span>';
  
  try {
    const response = await fetch(`${API_URL}/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password })
    });
    
    const contentType = response.headers.get('content-type') || '';
    let result = null;

    if (contentType.includes('application/json')) {
      result = await response.json();
    } else {
      const text = await response.text();
      throw new Error(`Expected JSON response from backend, got ${response.status} ${response.statusText}: ${text.slice(0, 120)}`);
    }

    if (!response.ok) {
      errorMsg.textContent = result?.message || `Login failed: ${response.status} ${response.statusText}`;
      errorMsg.style.display = 'block';
      return;
    }

    if (result.success) {
      if (result.mustChangePassword) {
        showForcePasswordForm(password);
      } else {
        await startApp(result);
        showMessage(`Welcome back, ${currentUser.fullName}!`);
      }
    } else {
      errorMsg.textContent = result.message || 'Invalid username or password';
      errorMsg.style.display = 'block';
    }
  } catch (error) {
    console.error('Login error:', error);
    errorMsg.textContent = `Connection error: ${error.message}. Is the backend running?`;
    errorMsg.style.display = 'block';
  } finally {
    loginBtn.disabled = false;
    loginBtn.textContent = 'Login to System';
  }
}

function updateUserInfo() {
  const logoSub = document.querySelector('.logo-sub');
  if (currentUser && logoSub) {
    logoSub.textContent = `${currentUser.roleName || 'User'} | ${currentUser.fullName}`;
  }
}

async function startApp(sessionData) {
  currentUser = sessionData.user;
  allowedPages = sessionData.pages;
  document.getElementById('loginPage').classList.add('hidden');
  updateUserInfo();
  applyPermissions();
  startInactivityMonitoring();
  await loadAllData();
  startUpdateChecks();
  switchPage(getCurrentRoutePage(), { updateUrl: false });
}

// Hide menu items this role cannot open. The server enforces the same rules.
function applyPermissions() {
  document.querySelectorAll('.nav-item').forEach(item => {
    const page = item.getAttribute('onclick')?.match(/switchPage\('(\w+)'\)/)?.[1];
    if (page) item.style.display = allowedPages.includes(page) ? '' : 'none';
  });
}

function showForcePasswordForm(currentPassword = '') {
  document.getElementById('loginForm').style.display = 'none';
  document.getElementById('forcePasswordForm').style.display = 'block';
  document.getElementById('forceCurrentPassword').value = currentPassword;
}

async function handleForcePasswordChange(e) {
  e.preventDefault();
  const errorMsg = document.getElementById('loginErrorMsg');
  const newPassword = document.getElementById('forceNewPassword').value;
  errorMsg.style.display = 'none';
  try {
    if (newPassword !== document.getElementById('forceConfirmPassword').value) {
      throw new Error('Passwords do not match');
    }
    await apiFetch(`${API_URL}/account/password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        currentPassword: document.getElementById('forceCurrentPassword').value,
        newPassword
      })
    });
    const me = await apiFetch(`${API_URL}/me`).then(r => r.json());
    document.getElementById('forcePasswordForm').reset();
    await startApp(me);
    showMessage('✓ Password changed');
  } catch (error) {
    errorMsg.textContent = error.message;
    errorMsg.style.display = 'block';
  }
}

async function logout(skipConfirm = false) {
  if (!skipConfirm && !window.confirm('Are you sure you want to logout?')) {
    return;
  }

  stopInactivityMonitoring();
  currentUser = null;
  try {
    await apiFetch(`${API_URL}/logout`, { method: 'POST' });
  } catch (error) {
    showError('Could not log out. Check the connection and try again.');
    return;
  }
  // Reload so that no business data stays on the page
  window.location.reload();
}

async function init() {
  localStorage.removeItem('currentUser'); // left over from older versions
  try {
    const me = await apiFetch(`${API_URL}/me`).then(r => r.json());
    if (me.mustChangePassword) {
      showForcePasswordForm();
    } else {
      await startApp(me);
    }
  } catch (error) {
    document.getElementById('loginPage').classList.remove('hidden');
  }

  // Register service worker for PWA
  if ('serviceWorker' in navigator) {
    try {
      await navigator.serviceWorker.register('/static/sw.js');
      console.log('Service worker registered');
    } catch (error) {
      console.log('Service worker registration failed:', error);
    }
  }
}

async function loadAllData() {
  try {
    const [settings, customers, products, suppliers, invoices, payments, movements, users, roles, batches] = await Promise.all([
      apiFetch(`${API_URL}/settings`).then(r => r.json()),
      loadList('/customers'),
      loadList('/products'),
      loadList('/suppliers'),
      loadList('/invoices'),
      loadList('/payments'),
      loadList('/stock-movements'),
      loadList('/users'),
      loadList('/roles'),
      loadList('/batches')
    ]);

    allData = { settings, customers, products, suppliers, invoices, payments, stockMovements: movements, users, roles, batches, vendors: [], expenses: [], staff: [], vendorCategories: [] };
  await loadVendorsAndExpenses();
  await loadStaffAndCategories();
  updateSidebarFromSettings();
    applyShopType(settings.shopType);
    renderExpiryLists();
    populateSelects();
    loadSettingsPage();
    loadProductsPage();
    loadInvoicesPage();
    loadCustomersPage();
    loadSuppliersPage();
    loadPaymentsPage();
    loadInventoryPage();
    loadPOSProducts();

    if (typeof applyDefaultTaxToPOS === 'function') applyDefaultTaxToPOS();
    if (typeof updatePOSCart === 'function') updatePOSCart();
    if (typeof updateInvoiceTotals === 'function') updateInvoiceTotals();
  } catch (error) {
    console.error('Error loading data:', error);
    showError(error.message || 'Failed to load data. Check API connection.');
  }
}

let toastTimer;
// Only the latest message is shown, so an old error does not stay next to a success
function showToast(id, msg) {
  clearTimeout(toastTimer);
  ['successMsg', 'errorMsg'].forEach(other => document.getElementById(other).classList.remove('show'));
  const el = document.getElementById(id);
  el.textContent = msg;
  el.classList.add('show');
  toastTimer = setTimeout(() => el.classList.remove('show'), id === 'errorMsg' ? 5000 : 3000);
}

function showMessage(msg) {
  showToast('successMsg', msg);
}

function showError(msg) {
  showToast('errorMsg', msg);
}

function switchPage(page, options = {}) {
  const { updateUrl = true } = options;
  if (!document.getElementById(page) || !allowedPages.includes(page)) {
    page = allowedPages[0];
    if (!page) {
      showError('Your account has no role. Ask the admin to set one.');
      return;
    }
  }

  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  document.getElementById(page).classList.add('active');

  // Highlight selected menu item
  document.querySelectorAll('.nav-item').forEach(item => {
    item.classList.remove('active');
    if (item.getAttribute('onclick')?.includes(`'${page}'`)) {
      item.classList.add('active');
    }
  });

  if (updateUrl) {
    const nextRoute = PAGE_ROUTES[page] || PAGE_ROUTES.dashboard || '/';
    if (window.location.pathname !== nextRoute) {
      window.history.pushState({ page }, '', nextRoute);
    }
  }

  // Close sidebar on mobile after selection
  if (window.innerWidth <= 768) {
    document.getElementById('sidebar').classList.remove('active');
    document.getElementById('sidebarOverlay').classList.remove('active');
  }

  applyShopType(allData.settings?.shopType); // drop an unsaved preview from Settings
  if (page === 'dashboard') {
    loadDashboard();
    checkBackup();
    loadRefills();
  }
  if (page === 'pos') loadPOSProducts();
  if (page === 'khata') loadKhataPage();
  if (page === 'returns') loadReturnsPage();
  if (page === 'purchases') showPurchaseTab('bills');
  if (page === 'daybook') openDaybook();
  if (page === 'expenses') loadExpensesPage();
  if (page === 'vendors') loadVendorsPage();
  if (page === 'staff') loadStaffPage();
  if (page === 'attendance') prepareAttendancePage();
  if (page === 'reports') loadReports();
  if (page === 'settings') loadSettingsPage();
  if (page === 'create') prepareCreateInvoicePage();
}

function switchSettingsTab(tabId) {
  // Hide all tab contents
  document.querySelectorAll('.settings-tab-content').forEach(content => {
    content.style.display = 'none';
    content.classList.remove('active');
  });
  
  // Deactivate all tab buttons
  const settingsPage = document.getElementById('settings');
  settingsPage.querySelectorAll('.tab-btn').forEach(btn => {
    btn.classList.remove('active');
  });
  
  // Show target tab content
  const targetContent = document.getElementById(tabId);
  if (targetContent) {
    targetContent.style.display = 'block';
    targetContent.classList.add('active');
  }
  if (tabId === 'database-settings') loadBackupCard();
  if (tabId === 'other-settings') loadNetworkCard();
  
  // Activate target button
  const targetBtn = settingsPage.querySelector(`.tab-btn[onclick*="${tabId}"]`);
  if (targetBtn) {
    targetBtn.classList.add('active');
  }
}

function toggleSidebar() {
  const sidebar = document.getElementById('sidebar');
  const overlay = document.getElementById('sidebarOverlay');
  const isMobile = window.innerWidth <= 768;

  if (isMobile) {
    sidebar.classList.toggle('active');
    overlay.classList.toggle('active');
  } else {
    sidebar.classList.toggle('collapsed');
  }
}

// Mobile swipe gestures for sidebar
let touchStartX = 0;
let touchStartY = 0;
let touchEndX = 0;
let touchEndY = 0;

document.addEventListener('touchstart', e => {
  touchStartX = e.changedTouches[0].screenX;
  touchStartY = e.changedTouches[0].screenY;
}, { passive: true });

document.addEventListener('touchend', e => {
  touchEndX = e.changedTouches[0].screenX;
  touchEndY = e.changedTouches[0].screenY;
  handleSwipe();
}, { passive: true });

function handleSwipe() {
  const isMobile = window.innerWidth <= 768;
  if (!isMobile) return;

  const deltaX = touchEndX - touchStartX;
  const deltaY = touchEndY - touchStartY;
  const absDeltaX = Math.abs(deltaX);
  const absDeltaY = Math.abs(deltaY);

  // Only handle horizontal swipes
  if (absDeltaX > absDeltaY && absDeltaX > 50) {
    const sidebar = document.getElementById('sidebar');
    const overlay = document.getElementById('sidebarOverlay');

    if (deltaX > 0 && !sidebar.classList.contains('active')) {
      // Swipe right to open sidebar
      sidebar.classList.add('active');
      overlay.classList.add('active');
    } else if (deltaX < 0 && sidebar.classList.contains('active')) {
      // Swipe left to close sidebar
      sidebar.classList.remove('active');
      overlay.classList.remove('active');
    }
  }
}

// Haptic feedback simulation for mobile
function hapticFeedback() {
  if ('vibrate' in navigator) {
    navigator.vibrate(50);
  }
}

// Add haptic feedback to buttons
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.btn-primary, .btn-secondary, .btn-danger, .btn-success, .nav-item').forEach(btn => {
    btn.addEventListener('touchstart', hapticFeedback, { passive: true });
  });
});

function openModal(id) { document.getElementById(id).classList.add('active'); }
function closeModal(id) { document.getElementById(id).classList.remove('active'); }

async function previewBarcode(inputId) {
  const barcodeValue = document.getElementById(inputId).value.trim();
  if (!barcodeValue) {
    showError('Please enter a SKU or barcode value first.');
    return;
  }

  try {
    const response = await apiFetch(`${API_URL}/barcode/${encodeURIComponent(barcodeValue)}`);
    if (!response.ok) {
      throw new Error('Failed to generate barcode image.');
    }
    
    const imageBlob = await response.blob();
    const imageUrl = URL.createObjectURL(imageBlob);
    
    document.getElementById('barcodeImage').src = imageUrl;
    document.getElementById('barcodeValue').textContent = barcodeValue;
    openModal('barcodePreviewModal');

  } catch (error) {
    showError(error.message || 'Error generating barcode');
    console.error(error);
  }
}

// ============ PRODUCTS ============
async function saveProduct() {
  const name = document.getElementById('productName').value.trim();
  if (!name) { showError('Product name required'); return; }

  const data = {
    name,
    category: document.getElementById('productCategory').value,
    unit: document.getElementById('productUnit').value,
    price: parseFloat(document.getElementById('productPrice').value) || 0,
    cost: parseFloat(document.getElementById('productCost').value) || 0,
    stock: parseFloat(document.getElementById('productStock').value) || 0,
    minStock: parseFloat(document.getElementById('productMinStock').value) || 10,
    sku: document.getElementById('productSKU').value,
    batchNo: document.getElementById('productBatchNo').value,
    expiryDate: document.getElementById('productExpiry').value,
    ...readExtraFields('product')
  };

  try {
    await apiFetch(`${API_URL}/products`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('productModal');
    await loadAllData();
    showMessage('✓ Product added');
  } catch (error) {
    showError(error.message || 'Error saving product');
    console.error(error);
  }
}

function loadProductsPage() {
  const tbody = document.getElementById('productsTable');
  const search = document.getElementById('productSearch')?.value.toLowerCase().trim() || '';
  const filteredProducts = allData.products.filter(p => {
    if (!search) return true;
    return p.name.toLowerCase().includes(search) ||
      (p.category && p.category.toLowerCase().includes(search)) ||
      (p.sku && p.sku.toLowerCase().includes(search)) ||
      (p.genericName && p.genericName.toLowerCase().includes(search));
  });

  if (filteredProducts.length === 0) {
    tbody.innerHTML = '<tr><td colspan="9" style="text-align: center; padding: 30px;">No products found</td></tr>';
    return;
  }

  tbody.innerHTML = filteredProducts.map(p => {
    const status = p.stock <= 0 ? '<span class="badge badge-danger">Out of Stock</span>' 
                 : p.stock <= p.minStock ? '<span class="badge badge-warning">Low Stock</span>'
                 : '<span class="badge badge-success">In Stock</span>';
    const margin = ((p.price - (p.cost || 0)) / p.price * 100).toFixed(1);
    return `
      <tr>
        <td>${esc(p.name)}${medicineInfo(p)}</td>
        <td>${esc(p.category || '-')}</td>
        <td>${esc(p.unit || 'Pieces')}</td>
        <td>₹${(p.cost || 0).toFixed(2)}</td>
        <td>₹${p.price.toFixed(2)}</td>
        <td>${esc(stockText(p))}</td>
        <td>${esc(p.minStock)}</td>
        <td>${status}</td>
        <td>
          <button class="btn-secondary btn-small" onclick="editProduct('${p.id}')">Edit</button>
          <button class="btn-danger btn-small" onclick="deleteProduct('${p.id}')">Delete</button>
        </td>
      </tr>
    `;
  }).join('');
}

async function deleteProduct(id) {
  if (!confirm('Delete this product?')) return;
  try {
    await apiFetch(`${API_URL}/products/${id}`, { method: 'DELETE' });
    await loadAllData();
    showMessage('✓ Product deleted');
  } catch (error) {
    showError(error.message || 'Error deleting product');
  }
}

function showAddProductModal() {
  document.getElementById('productName').value = '';
  document.getElementById('productCategory').value = '';
  document.getElementById('productUnit').value = 'Pieces';
  document.getElementById('productPrice').value = '';
  document.getElementById('productCost').value = '';
  document.getElementById('productStock').value = '0';
  document.getElementById('productMinStock').value = '10';
  document.getElementById('productSKU').value = '';
  document.getElementById('productBatchNo').value = '';
  document.getElementById('productExpiry').value = '';
  fillExtraFields('product', {});
  openModal('productModal');
}

// ============ POS ============
let currentPosCategory = 'all';

function loadPOSProducts() {
  const categories = [...new Set(allData.products.map(p => p.category).filter(c => c))];
  
  // Update category filters
  const filterContainer = document.getElementById('posCategoryFilters');
  filterContainer.innerHTML = `<button class="btn-secondary btn-small ${currentPosCategory === 'all' ? 'active' : ''}" onclick="filterPosByCategory('all')">All</button>` + 
    categories.map(cat => `<button class="btn-secondary btn-small ${currentPosCategory === cat ? 'active' : ''}" data-category="${esc(cat)}" onclick="filterPosByCategory(this.dataset.category)">${esc(cat)}</button>`).join('');

  filterPosProducts();
}

function filterPosByCategory(category) {
  currentPosCategory = category;
  loadPOSProducts();
}

function filterPosProducts() {
  const search = document.getElementById('posSearch').value.toLowerCase();
  const grid = document.getElementById('posProductsGrid');
  
  const filtered = allData.products.filter(p => {
    const matchesSearch = [p.name, p.category, p.genericName, p.sku, p.barcode]
      .some(text => (text || '').toLowerCase().includes(search));
    const matchesCategory = currentPosCategory === 'all' || p.category === currentPosCategory;
    return matchesSearch && matchesCategory;
  });

  if (filtered.length === 0) {
    grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 40px; color: #888;">No products found</div>';
    return;
  }

  grid.innerHTML = filtered.map(p => {
    const isOutOfStock = p.sellable <= 0;
    const isLowStock = p.sellable > 0 && p.sellable <= p.minStock;
    return `
      <div class="pos-item ${isOutOfStock ? 'out-of-stock' : ''} ${isLowStock ? 'low-stock-warning' : ''}" 
           onclick="addToCart('${p.id}')">
        <div class="pos-item-name">${esc(p.name)}</div>
        ${medicineInfo(p)}
        <div class="pos-item-price">₹${p.price.toFixed(2)}</div>
        <div style="font-size: 11px; color: #666; margin-bottom: 4px;">Unit: ${esc(p.unit || 'Pieces')}</div>
        <div class="pos-item-stock">
          ${isOutOfStock ? (p.stock > 0 ? 'Expired' : 'Out of stock') : `${esc(stockText(p, p.sellable))} in stock`}
        </div>
      </div>
    `;
  }).join('');
}

function addToCart(productId) {
  const product = allData.products.find(p => p.id === productId);
  if (!product) {
    showError('Product not found');
    return;
  }
  if (product.sellable <= 0) {
    if (!showAlternatives(product)) showError('Product is out of stock and cannot be added to the cart.');
    return;
  }

  const existingItem = posCart.find(i => i.productId === productId);
  if (existingItem) {
    const more = { ...existingItem, entered: existingItem.entered + CART_STEP[existingItem.mode] };
    if (!cartItemFits(more)) {
      showError('Insufficient stock');
      return;
    }
    existingItem.entered = more.entered;
  } else {
    const item = { productId, name: product.name, price: product.price, unit: product.unit || 'Pieces', mode: 'pack', entered: 1 };
    // Less than one pack left: sell the rest loose, or by weight
    if (!cartItemFits(item)) {
      if (product.packSize > 1) item.mode = 'loose';
      else item.entered = Math.floor(product.sellable * 1000) / 1000;
    }
    posCart.push(item);
  }
  updatePOSCart();
  playOnce(document.getElementById('posTotal'), 'bump');
}

async function startBarcodeScanForSKU(inputId) {
  try {
    const barcode = await scanBarcodeFromCamera();
    if (!barcode) {
      showError('No barcode detected');
      return;
    }
    const el = document.getElementById(inputId);
    if (el) el.value = barcode;
    showMessage('SKU set from barcode: ' + barcode);
  } catch (error) {
    console.error(error);
    showError(error.message || 'Barcode scan failed');
  }
}

async function startBarcodeScanPOS() {
  try {
    const barcode = await scanBarcodeFromCamera();
    if (!barcode) {
      showError('No barcode detected');
      return;
    }
    const normalizedScan = normalizeBarcodeValue(barcode);
    const product = allData.products.find(p => {
      const sku = normalizeBarcodeValue(p?.sku);
      const storedBarcode = normalizeBarcodeValue(p?.barcode);
      return sku === normalizedScan || storedBarcode === normalizedScan;
    });
    if (!product) {
      showError('Product not found for barcode: ' + barcode);
      return;
    }
    addToCart(product.id);
    showMessage('Added to cart via barcode: ' + product.name);
  } catch (error) {
    console.error(error);
    showError(error.message || 'Barcode scan failed');
  }
}

async function scanBarcodeFromCamera() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error('Camera not supported');
  }

  const video = document.getElementById('barcodeScannerVideo');
  if (!video) throw new Error('Scanner video element missing');

  const modal = document.getElementById('barcodeScannerModal');
  modal?.classList.add('active');

  let stream = null;
  const scanTimeoutMs = 20000;
  try {
    const constraints = {
      video: {
        facingMode: { ideal: 'environment' },
        width: { ideal: 1280 },
        height: { ideal: 720 }
      },
      audio: false
    };

    try {
      stream = await navigator.mediaDevices.getUserMedia(constraints);
    } catch (primaryError) {
      // Fallback for desktops or browsers that do not honor camera direction constraints.
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    }

    video.srcObject = stream;
    video.setAttribute('playsinline', 'true');
    video.muted = true;
    await video.play();

    if (!window.BarcodeDetector) {
      // Fallback for browsers without BarcodeDetector support (for example Firefox/iOS).
      if (window.ZXing && typeof window.ZXing.BrowserMultiFormatReader === 'function') {
        if (stream) {
          stream.getTracks().forEach(track => track.stop());
          stream = null;
          video.srcObject = null;
        }
        const value = await scanBarcodeWithZXing(video, scanTimeoutMs);
        stopBarcodeScanner();
        return value;
      }
      stopBarcodeScanner();
      throw new Error('Barcode scanning is not supported in this browser.');
    }

    const detector = new BarcodeDetector({ formats: ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'code_39', 'qr_code'] });
    const start = Date.now();

    while (Date.now() - start < scanTimeoutMs) {
      if (video.readyState >= 2) {
        try {
          const codes = await detector.detect(video);
          if (codes.length > 0) {
            const value = codes[0].rawValue;
            stopBarcodeScanner();
            return value;
          }
        } catch (detectError) {
          // Ignore frame-level detect errors and keep scanning until timeout.
        }
      }
      await new Promise(r => setTimeout(r, 250));
    }

    stopBarcodeScanner();
    throw new Error('No barcode detected in time (20s)');
  } catch (error) {
    stopBarcodeScanner();
    throw error;
  }
}

let activeZXingReader = null;

async function scanBarcodeWithZXing(videoEl, timeoutMs) {
  return new Promise((resolve, reject) => {
    const reader = new window.ZXing.BrowserMultiFormatReader();
    activeZXingReader = reader;
    let done = false;

    const finish = (result, error) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      try {
        reader.reset();
      } catch (e) {
        // Ignore teardown errors.
      }
      activeZXingReader = null;

      if (error) {
        reject(error);
        return;
      }
      resolve(result);
    };

    const timer = setTimeout(() => {
      finish(null, new Error('No barcode detected in time (20s)'));
    }, timeoutMs);

    try {
      reader.decodeFromVideoDevice(null, videoEl, (result, err) => {
        if (result && result.text) {
          finish(result.text, null);
          return;
        }
        if (err && err.name !== 'NotFoundException') {
          // Keep scanning for transient decode errors until timeout.
        }
      });
    } catch (e) {
      finish(null, e);
    }
  });
}

function normalizeBarcodeValue(value) {
  if (value === null || value === undefined) return '';
  return String(value).trim();
}

function stopBarcodeScanner() {
  const modal = document.getElementById('barcodeScannerModal');
  modal?.classList.remove('active');
  const video = document.getElementById('barcodeScannerVideo');
  if (!video) return;
  const stream = video.srcObject;
  if (stream) {
    stream.getTracks().forEach(track => track.stop());
  }
  if (activeZXingReader) {
    try {
      activeZXingReader.reset();
    } catch (e) {
      // Ignore scanner reset errors.
    }
    activeZXingReader = null;
  }
  video.pause();
  video.srcObject = null;
}

function applyDefaultTaxToPOS() {
  const posTaxInput = document.getElementById('posTax');
  if (!posTaxInput) return;
  const defaultTax = parseFloat(allData?.settings?.taxRate ?? 0);
  if (!Number.isNaN(defaultTax)) {
    posTaxInput.value = defaultTax;
  }
}

function updatePOSCart() {
  updatePOSExtras();
  const itemsDiv = document.getElementById('posCartItems');
  const discountInput = document.getElementById('posDiscount');
  const discountPercent = parseFloat(discountInput.value) || 0;
  const taxInput = document.getElementById('posTax');
  const gstMode = allData.settings?.gstMode === 'item';
  const taxPercent = gstMode ? 0 : parseFloat(taxInput?.value) || 0;
  const currency = getCurrencySymbol();

  if (posCart.length === 0) {
    itemsDiv.innerHTML = '<div style="text-align: center; color: #888; padding: 20px 0;">Cart empty</div>';
    document.getElementById('posSubtotal').textContent = `${currency}0`;
    const discountRow = document.getElementById('posDiscountRow');
    const taxRow = document.getElementById('posTaxRow');
    if (discountRow) discountRow.style.display = 'none';
    if (taxRow) taxRow.style.display = 'none';
    document.getElementById('posTotal').textContent = `${currency}0`;
    return;
  }

  let subtotal = 0;
  itemsDiv.innerHTML = posCart.map((item, idx) => {
    const line = cartLine(item);
    subtotal += line.total;
    return `
      <div class="cart-item">
        <div style="flex: 1;">
          <div style="font-weight: 500;">${esc(item.name)}</div>
          <div class="cart-qty">
            <input type="number" value="${esc(item.entered)}" min="0" step="any" onchange="updateCartItemQuantity(${idx}, this.value)">
            ${cartModeSelect(item, idx)}
            <span class="sub-line">${esc(line.note)}</span>
          </div>
          ${line.offer ? `<span class="badge badge-success">${esc(line.offer)}</span>` : ''}
        </div>
        <div class="cart-item-total">
          <div>₹${line.total.toFixed(2)}</div>
          <button class="btn-danger btn-small" onclick="removeFromCart(${idx})" style="padding: 2px 6px; font-size: 11px; margin-top: 4px;">Remove</button>
        </div>
      </div>
    `;
  }).join('');

  subtotal = roundMoney(subtotal);
  const discountAmount = roundMoney(subtotal * (discountPercent / 100));
  const discountedSubtotal = Math.max(subtotal - discountAmount, 0);
  const taxAmount = roundMoney(discountedSubtotal * (taxPercent / 100));
  const total = discountedSubtotal + taxAmount;

  document.getElementById('posSubtotal').textContent = `${currency}${subtotal.toFixed(2)}`;

  const discountRow = document.getElementById('posDiscountRow');
  const discountAmountEl = document.getElementById('posDiscountAmount');
  if (discountRow && discountAmountEl) {
    if (discountPercent > 0) {
      discountRow.style.display = 'flex';
      discountAmountEl.textContent = `${currency}${discountAmount.toFixed(2)}`;
    } else {
      discountRow.style.display = 'none';
    }
  }

  const taxRow = document.getElementById('posTaxRow');
  const taxAmountEl = document.getElementById('posTaxAmount');
  const taxLabelEl = document.getElementById('posTaxLabel');
  if (taxRow && taxAmountEl && taxLabelEl) {
    if (taxPercent > 0) {
      taxRow.style.display = 'flex';
      taxLabelEl.textContent = `${allData.settings?.taxName || 'Tax'} (${taxPercent.toFixed(2)}%)`;
      taxAmountEl.textContent = `${currency}${taxAmount.toFixed(2)}`;
    } else if (gstMode) {
      const lines = posCart.map(item => ({ total: cartLine(item).total, product: findProduct(item.productId) }));
      taxRow.style.display = 'flex';
      taxLabelEl.textContent = 'GST (included)';
      taxAmountEl.textContent = `${currency}${includedGst(lines, subtotal, total).toFixed(2)}`;
    } else {
      taxRow.style.display = 'none';
    }
  }

  document.getElementById('posTotal').textContent = `${currency}${total.toFixed(2)}`;
}

function updateCartItemQuantity(idx, val) {
  const quantity = parseFloat(val);
  if (isNaN(quantity) || quantity <= 0) {
    showError('Invalid quantity');
    updatePOSCart();
    return;
  }
  
  if (!cartItemFits({ ...posCart[idx], entered: quantity })) {
    showError('Insufficient stock');
    updatePOSCart();
    return;
  }

  posCart[idx].entered = quantity;
  updatePOSCart();
}

function removeFromCart(idx) {
  posCart.splice(idx, 1);
  updatePOSCart();
}

function clearPOSCart() {
  posCart = [];
  document.getElementById('posDiscount').value = 0;
  document.getElementById('posPaymentMethod').value = 'Cash';
  document.getElementById('posReceived').value = 0;
  document.getElementById('posDoctor').value = '';
  document.getElementById('posPatient').value = '';
  document.getElementById('posRefillDays').value = '';
  updatePOSCart();
}

// Take current prices into the cart, for example after a price was changed elsewhere
function refreshCartPrices() {
  posCart.forEach(item => {
    const product = allData.products.find(p => p.id === item.productId);
    if (product) item.price = product.price;
  });
  updatePOSCart();
}

let posSaleInProgress = false; // stops a double click from billing twice
async function completePOSSale() {
  if (posSaleInProgress) return;
  if (posCart.length === 0) {
    showError('Add items to cart first');
    return;
  }

  const customerId = document.getElementById('posCustomerSelect').value;
  const paymentMethod = document.getElementById('posPaymentMethod').value;
  const discountPercent = parseFloat(document.getElementById('posDiscount').value) || 0;
  const taxPercent = parseFloat(document.getElementById('posTax').value) || 0;

  if (paymentMethod === 'Udhaar' && !customerId) {
    showError('Select a customer to sell on udhaar');
    return;
  }

  if (isMedical() && document.getElementById('posRefillDays').value && !customerId) {
    showError('Select a customer to set a refill reminder');
    return;
  }

  posSaleInProgress = true;
  try {
    const response = await apiFetch(`${API_URL}/pos/sale`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        customerId,
        items: posCart.map(saleItem),
        paymentMethod,
        discountPercent,
        taxPercent,
        initialPayment: paymentMethod === 'Udhaar' ? parseFloat(document.getElementById('posReceived').value) || 0 : undefined,
        doctorName: document.getElementById('posDoctor').value,
        patientName: document.getElementById('posPatient').value,
        refillDays: isMedical() && customerId ? document.getElementById('posRefillDays').value : undefined
      })
    });
    
    if (!response.ok) throw new Error('Sale failed');
    const saleData = await response.json();
    
    // Show invoice preview
    showInvoicePreview(saleData);
    clearPOSCart();
    await loadAllData(); // new stock, invoice and payment
  } catch (error) {
    console.error(error);
    await loadAllData();
    refreshCartPrices();
    showError(error.message || 'Error completing sale');
  } finally {
    posSaleInProgress = false;
  }
}

let heldCarts = [];
function holdPOSCart() {
  if (posCart.length === 0) return;
  
  const cartName = prompt("Enter a name for this held cart:", `Cart ${heldCarts.length + 1}`);
  if (cartName === null) return;

  heldCarts.push({
    name: cartName || `Cart ${heldCarts.length + 1}`,
    items: [...posCart],
    customerId: document.getElementById('posCustomerSelect').value,
    time: new Date().toLocaleTimeString()
  });
  
  clearPOSCart();
   showMessage("Cart held successfully");
 }
 
 function showHeldCarts() {
   if (heldCarts.length === 0) {
     alert("No held carts available.");
     return;
   }
   
   const list = heldCarts.map((c, i) => `${i+1}. ${esc(c.name)} (${c.items.length} items) - ${c.time}`).join('\n');
   const choice = prompt(`Select a cart to resume (1-${heldCarts.length}):\n${list}`);
   
   if (choice && heldCarts[choice-1]) {
     const cart = heldCarts.splice(choice-1, 1)[0];
     posCart = cart.items;
     const custSelect = document.getElementById('posCustomerSelect');
     if (custSelect) custSelect.value = cart.customerId || '';
     refreshCartPrices();
     showMessage(`Resumed: ${cart.name}`);
   }
 }

// ============ SUPPLIERS ============
function showAddSupplierModal() {
  document.getElementById('supplierName').value = '';
  document.getElementById('supplierContact').value = '';
  document.getElementById('supplierEmail').value = '';
  document.getElementById('supplierPhone').value = '';
  document.getElementById('supplierCity').value = '';
  document.getElementById('supplierGstin').value = '';
  openModal('supplierModal');
}

async function saveSupplier() {
  const name = document.getElementById('supplierName').value.trim();
  if (!name) { showError('Supplier name required'); return; }

  const data = {
    name,
    contactPerson: document.getElementById('supplierContact').value,
    email: document.getElementById('supplierEmail').value,
    phone: document.getElementById('supplierPhone').value,
    city: document.getElementById('supplierCity').value,
    gstin: document.getElementById('supplierGstin').value.trim().toUpperCase()
  };

  try {
    await apiFetch(`${API_URL}/suppliers`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('supplierModal');
    await loadAllData();
    showMessage('✓ Supplier added');
  } catch (error) {
    showError(error.message || 'Error saving supplier');
  }
}

function loadSuppliersPage() {
  const tbody = document.getElementById('suppliersTable');
  const search = document.getElementById('supplierSearch')?.value.toLowerCase().trim() || '';
  const filteredSuppliers = allData.suppliers.filter(s => {
    if (!search) return true;
    return (s.name && s.name.toLowerCase().includes(search)) ||
      (s.contactPerson && s.contactPerson.toLowerCase().includes(search)) ||
      (s.email && s.email.toLowerCase().includes(search)) ||
      (s.phone && s.phone.toLowerCase().includes(search)) ||
      (s.city && s.city.toLowerCase().includes(search));
  });

  if (filteredSuppliers.length === 0) {
    tbody.innerHTML = '<tr><td colspan="6" style="text-align: center; padding: 30px;">No suppliers found</td></tr>';
    return;
  }

  tbody.innerHTML = filteredSuppliers.map(s => `
    <tr>
      <td>${esc(s.name)}</td>
      <td>${esc(s.contactPerson || '-')}</td>
      <td>${esc(s.email || '-')}</td>
      <td>${esc(s.phone || '-')}</td>
      <td>${esc(s.city || '-')}</td>
      <td>
        <button class="btn-secondary btn-small" onclick="editSupplier('${s.id}')">Edit</button>
        <button class="btn-danger btn-small" onclick="deleteSupplier('${s.id}')">Delete</button>
      </td>
    </tr>
  `).join('');
}

async function deleteSupplier(id) {
  if (!confirm('Delete supplier?')) return;
  try {
    await apiFetch(`${API_URL}/suppliers/${id}`, { method: 'DELETE' });
    await loadAllData();
    showMessage('✓ Supplier deleted');
  } catch (error) {
    showError(error.message || 'Error deleting supplier');
  }
}

// ============ CREATE INVOICE ============
function prepareCreateInvoicePage() {
    // Set invoice date to today
    const today = new Date();
    document.getElementById('invoiceDate').valueAsDate = today;
    
    // Set due date to 15 days from today
    const dueDate = new Date();
    dueDate.setDate(today.getDate() + 15);
    document.getElementById('invoiceDueDate').valueAsDate = dueDate;

    // Populate customers
    const customerSelect = document.getElementById('invoiceCustomer');
    customerSelect.innerHTML = '<option value="">Select Customer</option>' + 
        allData.customers.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');

    // Clear any existing items
    document.getElementById('invoiceItems').innerHTML = '';
    document.getElementById('invoiceDiscount').value = 0;
    document.getElementById('invoiceTax').value = allData.settings?.taxRate || 0;
    document.getElementById('invoiceInitialPayment').value = 0;
    document.getElementById('invoiceNotes').value = '';
    document.getElementById('invoiceDoctor').value = '';
    document.getElementById('invoicePatient').value = '';
    document.getElementById('customerDetails').style.display = 'none';
    
    addInvoiceItem(); // Add the first item row
    updateInvoiceTotals();
}

function updateCustomerDetails() {
    const id = document.getElementById('invoiceCustomer').value;
    const div = document.getElementById('customerDetails');
    
    if (!id) {
        div.style.display = 'none';
        return;
    }
    
    const customer = allData.customers.find(c => c.id === id);
    if (customer) {
        div.innerHTML = `
            <strong>Customer Details:</strong> ${esc(customer.email || 'No email')} | ${esc(customer.phone || 'No phone')} | ${esc(customer.city || 'No city')}
            <br><strong>Loyalty:</strong> ${esc(customer.loyaltyTier || 'Bronze')} (${esc(customer.loyaltyPoints || 0)} pts)
        `;
        div.style.display = 'block';
    }
}

function addInvoiceItem() {
    const tbody = document.getElementById('invoiceItems');
    const tr = document.createElement('tr');
    tr.innerHTML = `
        <td style="padding: 12px; position: relative;">
            <div class="product-search-container">
                <input type="text" class="form-control product-search-input" placeholder="Search product..." 
                       oninput="handleProductSearch(this)" onfocus="handleProductSearch(this)" 
                       style="border: 1px solid #e0e0e0; height: 38px; width: 100%;">
                <input type="hidden" class="selected-product-id">
                <input type="hidden" class="selected-product-unit" value="Pieces">
                <div class="product-results"></div>
            </div>
        </td>
        <td class="category" style="padding: 12px; color: #666; font-size: 13px;">-</td>
        <td style="padding: 12px;">
            <input type="number" class="form-control quantity" value="1" min="0.001" step="1" oninput="updateInvoiceTotals()" style="border: 1px solid #e0e0e0; height: 38px; text-align: center;">
            <div class="unit-label" style="font-size: 10px; color: #888; text-align: center; margin-top: 4px;">Pieces</div>
        </td>
        <td class="price" style="padding: 12px; text-align: right; color: #666;">₹0.00</td>
        <td class="total" style="padding: 12px; text-align: right; font-weight: 600; color: #2c3e3a;">₹0.00</td>
        <td style="padding: 12px; text-align: center;"><button class="btn-danger btn-small" onclick="removeInvoiceItem(this)" style="background: transparent; color: #e74c3c; border: none; font-size: 16px;">×</button></td>
    `;
    tbody.appendChild(tr);
}

// Global click listener for product search results
document.addEventListener('click', function(e) {
    if (!e.target.closest('.product-search-container')) {
        document.querySelectorAll('.product-results').forEach(el => el.style.display = 'none');
    }
});

function handleProductSearch(input) {
    const tr = input.closest('tr');
    const resultsDiv = tr.querySelector('.product-results');
    const query = input.value.toLowerCase().trim();
    
    // Filter products
    const filtered = allData.products.filter(p => 
        p.name.toLowerCase().includes(query) || 
        (p.category && p.category.toLowerCase().includes(query)) ||
        (p.sku && p.sku.toLowerCase().includes(query)) ||
        (p.genericName && p.genericName.toLowerCase().includes(query))
    );

    if (filtered.length > 0) {
        resultsDiv.innerHTML = filtered.map(p => `
            <div class="product-result-item" onclick="selectProductFromSearch(this, '${p.id}')">
                <div>
                    <div class="p-name">${esc(p.name)}</div>
                    <div class="p-meta">${esc(p.category || 'No Category')} | Stock: ${esc(stockText(p, p.sellable))}</div>
                </div>
                <div class="p-price">₹${p.price.toFixed(2)}</div>
            </div>
        `).join('');
        resultsDiv.style.display = 'block';
    } else {
        resultsDiv.innerHTML = '<div style="padding: 10px; color: #888; font-size: 12px;">No products found</div>';
        resultsDiv.style.display = 'block';
    }
}

function selectProductFromSearch(itemEl, productId) {
    const tr = itemEl.closest('tr');
    const product = allData.products.find(p => p.id === productId);
    
    if (product) {
        const input = tr.querySelector('.product-search-input');
        const hiddenId = tr.querySelector('.selected-product-id');
        const hiddenUnit = tr.querySelector('.selected-product-unit');
        const categoryCell = tr.querySelector('.category');
        const priceCell = tr.querySelector('.price');
        const qtyInput = tr.querySelector('.quantity');
        const unitLabel = tr.querySelector('.unit-label');
        
        input.value = product.name;
        hiddenId.value = product.id;
        hiddenUnit.value = product.unit || 'Pieces';
        categoryCell.textContent = product.category || '-';
        priceCell.textContent = `₹${product.price.toFixed(2)}`;
        priceCell.dataset.price = product.price;

        const isWeightUnit = product.unit === 'Kilogram' || product.unit === 'Liter';
        qtyInput.step = isWeightUnit ? '0.001' : '1';
        unitLabel.textContent = product.unit || 'Pieces';
        
        tr.querySelector('.product-results').style.display = 'none';
        updateInvoiceTotals();
    }
}

function removeInvoiceItem(button) {
    const tbody = document.getElementById('invoiceItems');
    if (tbody.rows.length > 1) {
        button.closest('tr').remove();
        updateInvoiceTotals();
    } else {
        showError('Invoice must have at least one item');
    }
}

function updateInvoiceTotals() {
    const gstMode = allData.settings?.gstMode === 'item';
    const lines = [];
    let subtotal = 0;
    document.querySelectorAll('#invoiceItems tr').forEach(tr => {
        const productId = tr.querySelector('.selected-product-id').value;
        const quantity = parseFloat(tr.querySelector('.quantity').value) || 0;
        const priceCell = tr.querySelector('.price');
        const price = productId ? parseFloat(priceCell.dataset.price || 0) : 0;
        
        const total = quantity * offerPrice(findProduct(productId), quantity, price).price;
        lines.push({ total, product: findProduct(productId) });
        tr.querySelector('.total').textContent = `₹${total.toFixed(2)}`;
        subtotal += total;
    });

    const discountPercent = parseFloat(document.getElementById('invoiceDiscount').value) || 0;
    subtotal = roundMoney(subtotal);
    const discountAmount = roundMoney(subtotal * (discountPercent / 100));
    const afterDiscount = subtotal - discountAmount;

    const taxPercent = gstMode ? 0 : parseFloat(document.getElementById('invoiceTax').value) || 0;
    const addedTax = roundMoney(afterDiscount * (taxPercent / 100));
    const total = roundMoney(afterDiscount + addedTax);
    const taxAmount = gstMode ? includedGst(lines, subtotal, total) : addedTax;

    const initialPayment = parseFloat(document.getElementById('invoiceInitialPayment').value) || 0;
    const balance = total - initialPayment;

    document.getElementById('invoiceSubtotal').textContent = `₹${subtotal.toFixed(2)}`;
    document.getElementById('invoiceTaxLabel').textContent = gstMode ? 'GST (included)' : 'Tax Amount';
    document.getElementById('invoiceTaxAmount').textContent = `₹${taxAmount.toFixed(2)}`;
    document.getElementById('invoiceTotal').textContent = `₹${total.toFixed(2)}`;
    document.getElementById('invoiceBalance').textContent = `₹${balance.toFixed(2)}`;
}

async function saveCreatedInvoice() {
    const customerId = document.getElementById('invoiceCustomer').value;
    const invoiceDate = document.getElementById('invoiceDate').value;
    const dueDate = document.getElementById('invoiceDueDate').value;
    const notes = document.getElementById('invoiceNotes').value;
    const discount = parseFloat(document.getElementById('invoiceDiscount').value) || 0;
    const taxPercent = parseFloat(document.getElementById('invoiceTax').value) || 0;
    const initialPayment = parseFloat(document.getElementById('invoiceInitialPayment').value) || 0;
    
    const items = [];
    let hasError = false;
    
    document.querySelectorAll('#invoiceItems tr').forEach(tr => {
        const productId = tr.querySelector('.selected-product-id').value;
        const productName = tr.querySelector('.product-search-input').value;
        const quantity = parseFloat(tr.querySelector('.quantity').value) || 0;
        const price = parseFloat(tr.querySelector('.price').dataset.price || 0);

        if (productId && productName) {
            items.push({
                productId: productId,
                description: productName,
                quantity: quantity,
                price: price
            });
        } else {
            hasError = true;
        }
    });

    if (!customerId) { showError('Please select a customer'); return; }
    if (items.length === 0 || hasError) { showError('Please search and select products for all rows'); return; }

    const invoiceData = {
        customerId,
        invoiceDate,
        dueDate,
        notes,
        discountPercent: discount,
        taxPercent: taxPercent,
        items,
        initialPayment,
        doctorName: document.getElementById('invoiceDoctor').value,
        patientName: document.getElementById('invoicePatient').value
    };

    try {
        await apiFetch(`${API_URL}/invoices`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(invoiceData)
        });
        
        showMessage('Invoice created successfully');
        switchPage('invoices');
        await loadAllData();
    } catch (error) {
        showError(error.message || 'Error creating invoice');
        console.error(error);
    }
}

// ============ INVENTORY ============
function showStockMovementModal(productId = '') {
  document.getElementById('stockProduct').value = productId;
  ['stockQuantity', 'stockReason', 'stockBatchNo', 'stockExpiry'].forEach(id => {
    document.getElementById(id).value = '';
  });
  document.getElementById('stockType').value = 'in';
  updateStockBatchFields();
  openModal('stockModal');
}

async function saveStockMovement() {
  const productId = document.getElementById('stockProduct').value;
  if (!productId) { showError('Select product'); return; }

  const qty = parseFloat(document.getElementById('stockQuantity').value);
  if (isNaN(qty) || qty <= 0) { showError('Enter valid quantity'); return; }

  const data = {
    productId,
    type: document.getElementById('stockType').value,
    quantity: qty,
    reason: document.getElementById('stockReason').value,
    batchNo: document.getElementById('stockBatchNo').value,
    expiryDate: document.getElementById('stockExpiry').value
  };

  try {
    await apiFetch(`${API_URL}/stock-movements`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('stockModal');
    await loadAllData();
    showMessage('✓ Stock updated');
  } catch (error) {
    showError(error.message || 'Error updating stock');
  }
}

function loadInventoryPage() {
  // Summary
  const summary = document.getElementById('inventorySummary');
  const report = {
    totalProducts: allData.products.length,
    lowStockItems: allData.products.filter(p => p.stock <= p.minStock).length,
    outOfStock: allData.products.filter(p => p.stock <= 0).length,
    totalValue: allData.products.reduce((sum, p) => sum + (p.stock * p.price), 0)
  };

  summary.innerHTML = `
    <div style="margin-bottom: 12px;">Total Products: <strong>${report.totalProducts}</strong></div>
    <div style="margin-bottom: 12px;">Low Stock: <span style="color: #e74c3c;">${report.lowStockItems}</span></div>
    <div style="margin-bottom: 12px;">Out of Stock: <span style="color: #e74c3c;">${report.outOfStock}</span></div>
    <div style="margin-top: 20px; padding-top: 12px; border-top: 1px solid #ddd; font-weight: 600; color: #3bb89e;">
      Total Inventory Value: ₹${report.totalValue.toFixed(2)}
    </div>
  `;

  // Stock levels table
  const tbody = document.getElementById('stockTable');
  if (allData.products.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" style="text-align: center; padding: 20px;">No products</td></tr>';
    return;
  }

  tbody.innerHTML = allData.products.map(p => {
    const status = p.stock <= 0 ? 'out-of-stock' : p.stock <= p.minStock ? 'low-stock' : 'in-stock';
    const statusText = p.stock <= 0 ? 'Out of Stock' : p.stock <= p.minStock ? 'Low Stock' : 'OK';
    return `
      <tr>
        <td><strong>${esc(p.name)}</strong></td>
        <td>${esc(stockText(p))}</td>
        <td>${esc(p.minStock)}</td>
        <td><span class="${status === 'out-of-stock' ? 'low-stock' : status}">${statusText}</span></td>
        <td><button class="btn-secondary btn-small" onclick="editStockFor('${p.id}')">Adjust</button></td>
      </tr>
    `;
  }).join('');

  // Recent movements
  const movements = document.getElementById('stockMovementsList');
  if (allData.stockMovements.length === 0) {
    movements.innerHTML = 'No movements yet';
    return;
  }

  movements.innerHTML = allData.stockMovements.slice(0, 5).map(m => {
    return `
      <div style="margin-bottom: 10px; padding-bottom: 10px; border-bottom: 1px solid #eee;">
        <div style="font-weight: 500;">${esc(m.productName || 'Unknown')}</div>
        <div style="font-size: 12px; color: #888;">
          ${m.type === 'in' ? '+' : '-'}${formatQty(m.quantity)} | ${esc(m.reason || 'Adjustment')}${m.source === 'manual' ? ` |
          <button class="btn-secondary btn-small" style="padding: 2px 8px; font-size: 10px;" onclick="editStockMovement('${m.id}')">Edit</button>
          <button class="btn-danger btn-small" style="padding: 2px 8px; font-size: 10px;" onclick="deleteStockMovement('${m.id}')">Delete</button>` : ` | ${esc(m.reference)}`}
        </div>
      </div>
    `;
  }).join('');
}

function editStockFor(productId) {
  showStockMovementModal(productId);
}

// ============ INVOICES ============
// Nothing left to pay
function isSettled(invoice) {
  return invoice.dueAmount <= 0;
}

function loadInvoicesPage() {
  const tbody = document.getElementById('invoicesTable');
  const search = document.getElementById('invoiceSearch')?.value.toLowerCase().trim() || '';
  const filteredInvoices = allData.invoices.filter(inv => {
    if (!search) return true;
    const customerName = (inv.customerName || '').toLowerCase();
    return (inv.invoiceNo && inv.invoiceNo.toLowerCase().includes(search)) ||
      customerName.includes(search) ||
      (inv.status && inv.status.toLowerCase().includes(search)) ||
      (inv.notes && inv.notes.toLowerCase().includes(search));
  });

  if (filteredInvoices.length === 0) {
    tbody.innerHTML = '<tr><td colspan="8" style="text-align: center; padding: 30px;">No invoices found</td></tr>';
    return;
  }

  tbody.innerHTML = filteredInvoices.map(inv => {
    const date = parseDbDate(inv.invoiceDate || inv.createdAt).toLocaleDateString();
    
    const paidAmount = inv.paidAmount;
    const balance = inv.dueAmount;

    const statusBadges = {
      'Draft': 'badge-info',
      'Sent': 'badge-info',
      'Pending': 'badge-warning',
      'Paid': 'badge-success',
      'Partial': 'badge-warning',
      'Returned': 'badge-danger'
    };
    
    const status = inv.status;

    return `
      <tr>
        <td>${esc(inv.invoiceNo)}</td>
        <td>${esc(inv.customerName || 'Walk-in Customer')}</td>
        <td>${date}</td>
        <td>₹${(inv.total || 0).toFixed(2)}${inv.returnedAmount > 0 ? `<div class="sub-line">Returned ₹${inv.returnedAmount.toFixed(2)}</div>` : ''}</td>
        <td style="color: #27ae60; font-weight: 600;">₹${paidAmount.toFixed(2)}</td>
        <td style="color: ${balance > 0 ? '#e74c3c' : '#27ae60'}; font-weight: 600;">₹${balance.toFixed(2)}</td>
        <td><span class="badge ${statusBadges[status] || 'badge-info'}">${esc(status)}</span></td>
        <td><button class="btn-secondary btn-small" onclick="viewInvoice('${inv.id}')">View</button>
          ${canReturn(inv) ? `<button class="btn-secondary btn-small" onclick="showReturnModal('${inv.id}')">Return</button>` : ''}</td>
      </tr>
    `;
  }).join('');
}

// ============ PAYMENTS ============
function showAddPaymentModal() {
  const select = document.getElementById('paymentInvoice');
  select.innerHTML = '<option value="">Select Invoice</option>';
  allData.invoices
    .filter(inv => !isSettled(inv))
    .forEach(inv => {
      const option = document.createElement('option');
      option.value = inv.id;
      option.textContent = `${inv.invoiceNo} - ${inv.customerName || 'Walk-in Customer'} (₹${inv.dueAmount.toFixed(2)} due)`;
      select.appendChild(option);
    });
  openModal('paymentModal');
}

async function savePayment() {
  const invoiceId = document.getElementById('paymentInvoice').value;
  if (!invoiceId) { showError('Select invoice'); return; }

  const amount = parseFloat(document.getElementById('paymentAmount').value);
  if (!amount || amount <= 0) { showError('Enter valid amount'); return; }

  const data = {
    invoiceId,
    amount,
    method: document.getElementById('paymentMethod').value,
    reference: document.getElementById('paymentRef').value,
    status: 'Completed'
  };

  try {
    const response = await apiFetch(`${API_URL}/payments`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    
    if (!response.ok) throw new Error('Payment failed');
    closeModal('paymentModal');
    await loadAllData();
    showMessage('✓ Payment recorded successfully');

  } catch (error) {
    showError(error.message || 'Error recording payment');
    console.error(error);
  }
}

function loadPaymentsPage() {
  const tbody = document.getElementById('paymentsTable');
  const search = document.getElementById('paymentSearch')?.value.toLowerCase().trim() || '';
  const filteredPayments = allData.payments.filter(pay => {
    if (!search) return true;
    const invoice = allData.invoices.find(i => i.id === pay.invoiceId);
    return (pay.id && pay.id.toLowerCase().includes(search)) ||
      (invoice?.invoiceNo && invoice.invoiceNo.toLowerCase().includes(search)) ||
      (pay.method && pay.method.toLowerCase().includes(search)) ||
      (pay.reference && pay.reference.toLowerCase().includes(search));
  });

  if (filteredPayments.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; padding: 30px;">No payments found</td></tr>';
    return;
  }

  tbody.innerHTML = filteredPayments.map(pay => {
    const invoice = allData.invoices.find(i => i.id === pay.invoiceId);
    const date = parseDbDate(pay.createdAt).toLocaleDateString();
    
    const balance = invoice?.dueAmount || 0;

    return `
      <tr>
        <td>${pay.id.substring(0, 8)}</td>
        <td>${esc(invoice?.invoiceNo || '-')}</td>
        <td style="color: #27ae60; font-weight: 600;">₹${pay.amount?.toFixed(2) || '0'}</td>
        <td style="color: #e74c3c; font-weight: 600;">₹${balance.toFixed(2)}</td>
        <td>${esc(pay.method)}</td>
        <td>${date}</td>
        <td><span class="badge badge-success">${esc(pay.status)}</span></td>
      </tr>
    `;
  }).join('');
}

// ============ STAFF & CATEGORIES ============
async function loadStaffAndCategories() {
  try {
    const [staff, categories] = await Promise.all([
      loadList('/staff'),
      loadList('/vendor-categories')
    ]);
    allData.staff = staff;
    allData.vendorCategories = categories;
    
    if (document.getElementById('staff').classList.contains('active')) loadStaffPage();
    updateVendorCategorySelects();
  } catch (error) {
    console.error('Error loading staff/categories:', error);
  }
}

function loadStaffPage() {
  const tbody = document.getElementById('staffTable');
  const search = document.getElementById('staffSearch').value.toLowerCase();
  const deptFilter = document.getElementById('staffDeptFilter').value;

  const filtered = allData.staff.filter(s => {
    const matchesSearch = s.fullName.toLowerCase().includes(search) || 
                         (s.designation && s.designation.toLowerCase().includes(search)) ||
                         (s.department && s.department.toLowerCase().includes(search));
    const matchesDept = deptFilter === 'all' || s.department === deptFilter;
    return matchesSearch && matchesDept;
  });

  // Update Stats
  document.getElementById('totalStaffCount').textContent = allData.staff.length;
  const payroll = allData.staff.reduce((sum, s) => sum + (s.salary || 0), 0);
  document.getElementById('totalPayroll').textContent = `₹${payroll.toLocaleString()}`;
  const depts = [...new Set(allData.staff.map(s => s.department).filter(d => d))];
  document.getElementById('deptCount').textContent = depts.length;

  // Update Dept Filter
  const deptSelect = document.getElementById('staffDeptFilter');
  const currentDept = deptSelect.value;
  deptSelect.innerHTML = '<option value="all">All Departments</option>' + 
    depts.map(d => `<option value="${esc(d)}">${esc(d)}</option>`).join('');
  deptSelect.value = currentDept;

  if (filtered.length === 0) {
    tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; padding: 20px;">No staff members found</td></tr>';
    return;
  }

  tbody.innerHTML = filtered.map(s => `
    <tr>
      <td><strong>${esc(s.fullName)}</strong></td>
      <td>${esc(s.designation || '-')}</td>
      <td><span class="badge badge-info">${esc(s.department || '-')}</span></td>
      <td>
        <div style="font-size: 12px;">${esc(s.phone || '')}</div>
        <div style="font-size: 12px; color: #888;">${esc(s.email || '')}</div>
      </td>
      <td style="font-weight: 600;">₹${(s.salary || 0).toFixed(2)}</td>
      <td>${s.joiningDate ? new Date(s.joiningDate).toLocaleDateString() : '-'}</td>
      <td>
        <button class="btn-secondary btn-small" onclick="editStaff('${s.id}')">Edit</button>
        <button class="btn-danger btn-small" onclick="deleteStaff('${s.id}')">Delete</button>
      </td>
    </tr>
  `).join('');
}

function filterStaff() {
  loadStaffPage();
}

function showAddStaffModal() {
  document.getElementById('staffModalTitle').textContent = 'Add Staff Member';
  document.getElementById('staffId').value = '';
  document.getElementById('staffName').value = '';
  document.getElementById('staffDesignation').value = '';
  document.getElementById('staffDepartment').value = '';
  document.getElementById('staffSalary').value = '';
  document.getElementById('staffJoiningDate').valueAsDate = new Date();
  document.getElementById('staffEmail').value = '';
  document.getElementById('staffPhone').value = '';
  document.getElementById('staffAddress').value = '';
  document.getElementById('staffNotes').value = '';
  openModal('staffModal');
}

async function saveStaff() {
  const name = document.getElementById('staffName').value.trim();
  if (!name) { showError('Full name is required'); return; }

  const id = document.getElementById('staffId').value;
  const data = {
    fullName: name,
    designation: document.getElementById('staffDesignation').value,
    department: document.getElementById('staffDepartment').value,
    salary: parseFloat(document.getElementById('staffSalary').value) || 0,
    joiningDate: document.getElementById('staffJoiningDate').value,
    email: document.getElementById('staffEmail').value,
    phone: document.getElementById('staffPhone').value,
    address: document.getElementById('staffAddress').value,
    notes: document.getElementById('staffNotes').value
  };

  try {
    const url = id ? `${API_URL}/staff/${id}` : `${API_URL}/staff`;
    const method = id ? 'PUT' : 'POST';
    
    const response = await apiFetch(url, {
      method: method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    
    if (response.ok) {
      closeModal('staffModal');
      await loadStaffAndCategories();
      showMessage(id ? '✓ Staff updated' : '✓ Staff added');
    }
  } catch (error) {
    showError(error.message || 'Error saving staff member');
  }
}

function editStaff(id) {
  const member = allData.staff.find(s => s.id === id);
  if (!member) return;

  document.getElementById('staffModalTitle').textContent = 'Edit Staff Member';
  document.getElementById('staffId').value = id;
  document.getElementById('staffName').value = member.fullName;
  document.getElementById('staffDesignation').value = member.designation || '';
  document.getElementById('staffDepartment').value = member.department || '';
  document.getElementById('staffSalary').value = member.salary || '';
  document.getElementById('staffJoiningDate').value = member.joiningDate || '';
  document.getElementById('staffEmail').value = member.email || '';
  document.getElementById('staffPhone').value = member.phone || '';
  document.getElementById('staffAddress').value = member.address || '';
  document.getElementById('staffNotes').value = member.notes || '';
  
  openModal('staffModal');
}

async function deleteStaff(id) {
  if (!confirm('Are you sure you want to delete this staff member?')) return;
  try {
    await apiFetch(`${API_URL}/staff/${id}`, { method: 'DELETE' });
    await loadStaffAndCategories();
    showMessage('✓ Staff member removed');
  } catch (error) {
    showError(error.message || 'Error deleting staff member');
  }
}

// ============ ATTENDANCE ============
function prepareAttendancePage() {
  const dateInput = document.getElementById('attendanceDate');
  if (!dateInput.value) {
    dateInput.valueAsDate = new Date();
  }
  loadAttendance();
}

async function loadAttendance() {
  const date = document.getElementById('attendanceDate').value;
  const tbody = document.getElementById('attendanceTable');
  
  try {
    const response = await apiFetch(`${API_URL}/attendance?date=${date}`);
    const data = await response.json();
    
    if (data.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" style="text-align: center; padding: 20px;">No staff members found. Add staff first.</td></tr>';
      return;
    }

    tbody.innerHTML = data.map(record => `
      <tr data-staff-id="${record.staffId}">
        <td><strong>${esc(record.fullName)}</strong></td>
        <td>
          <select class="form-control status-select" onchange="updateAttendanceStats()" style="padding: 4px; font-size: 12px;">
            <option value="" ${!record.status ? 'selected' : ''}>-- Mark --</option>
            <option value="Present" ${record.status === 'Present' ? 'selected' : ''}>Present</option>
            <option value="Absent" ${record.status === 'Absent' ? 'selected' : ''}>Absent</option>
            <option value="Late" ${record.status === 'Late' ? 'selected' : ''}>Late</option>
            <option value="Half Day" ${record.status === 'Half Day' ? 'selected' : ''}>Half Day</option>
            <option value="Leave" ${record.status === 'Leave' ? 'selected' : ''}>Leave</option>
          </select>
        </td>
        <td><input type="time" class="form-control clock-in" value="${esc(record.clockIn || '')}" style="padding: 2px; font-size: 12px;"></td>
        <td><input type="time" class="form-control clock-out" value="${esc(record.clockOut || '')}" style="padding: 2px; font-size: 12px;"></td>
        <td><input type="text" class="form-control att-notes" value="${esc(record.notes || '')}" placeholder="Notes..." style="padding: 4px; font-size: 12px;"></td>
      </tr>
    `).join('');
    
    updateAttendanceStats();
  } catch (error) {
    console.error('Error loading attendance:', error);
    showError(error.message || 'Failed to load attendance');
  }
}

function updateAttendanceStats() {
  const selects = document.querySelectorAll('.status-select');
  let present = 0, absent = 0, late = 0, leave = 0;
  
  selects.forEach(s => {
    if (s.value === 'Present') present++;
    else if (s.value === 'Absent') absent++;
    else if (s.value === 'Late' || s.value === 'Half Day') late++;
    else if (s.value === 'Leave') leave++;
  });
  
  document.getElementById('statPresent').textContent = present;
  document.getElementById('statAbsent').textContent = absent;
  document.getElementById('statLate').textContent = late;
  document.getElementById('statLeave').textContent = leave;
}

async function saveAttendance() {
  const date = document.getElementById('attendanceDate').value;
  const rows = document.querySelectorAll('#attendanceTable tr[data-staff-id]');
  const data = [];
  
  rows.forEach(row => {
    const status = row.querySelector('.status-select').value;
    if (status) {
      data.push({
        staffId: row.dataset.staffId,
        date: date,
        status: status,
        clockIn: row.querySelector('.clock-in').value,
        clockOut: row.querySelector('.clock-out').value,
        notes: row.querySelector('.att-notes').value
      });
    }
  });
  
  if (data.length === 0) {
    showError('Please mark at least one staff member');
    return;
  }
  
  try {
    const response = await apiFetch(`${API_URL}/attendance`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    
    if (response.ok) {
      showMessage('✓ Attendance saved successfully');
      loadAttendance();
    } else {
      showError('Failed to save attendance');
    }
  } catch (error) {
    console.error('Error saving attendance:', error);
    showError(error.message || 'Error saving attendance');
  }
}

// ============ VENDOR CATEGORIES ============
function updateVendorCategorySelects() {
  const select = document.getElementById('vendorCategory');
  if (!select) return;

  const currentVal = select.value;
  const defaultOptions = ['Supplier', 'Service Provider', 'Landlord', 'Utility', 'Other'];
  
  let html = defaultOptions.map(opt => `<option value="${opt}">${opt}</option>`).join('');
  html += allData.vendorCategories.map(cat => `<option value="${esc(cat.name)}">${esc(cat.name)}</option>`).join('');
  
  select.innerHTML = html;
  if (currentVal) select.value = currentVal;

  // Also update expense category if needed, or keep it separate. 
  // Usually expense categories are different from vendor categories.
}

function showAddVendorCategoryModal() {
  document.getElementById('newVendorCategoryName').value = '';
  openModal('vendorCategoryModal');
}

async function saveVendorCategory() {
  const name = document.getElementById('newVendorCategoryName').value.trim();
  if (!name) { showError('Category name required'); return; }

  try {
    const response = await apiFetch(`${API_URL}/vendor-categories`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name })
    });
    
    if (response.ok) {
      closeModal('vendorCategoryModal');
      await loadStaffAndCategories();
      showMessage('✓ Category added');
    } else {
      const err = await response.json();
      showError(err.error || 'Error adding category');
    }
  } catch (error) {
    showError(error.message || 'Error adding category');
  }
}

// ============ VENDORS & EXPENSES ============
async function loadVendorsAndExpenses() {
  try {
    const [vendors, expenses] = await Promise.all([
      loadList('/vendors'),
      loadList('/expenses')
    ]);
    allData.vendors = vendors;
    allData.expenses = expenses;
    
    if (document.getElementById('vendors').classList.contains('active')) loadVendorsPage();
    if (document.getElementById('expenses').classList.contains('active')) loadExpensesPage();
  } catch (error) {
    console.error('Error loading vendors/expenses:', error);
  }
}

function loadVendorsPage() {
  const tbody = document.getElementById('vendorsTable');
  const search = document.getElementById('vendorSearch')?.value.toLowerCase().trim() || '';
  const filteredVendors = allData.vendors.filter(v => {
    if (!search) return true;
    return (v.name && v.name.toLowerCase().includes(search)) ||
      (v.contactPerson && v.contactPerson.toLowerCase().includes(search)) ||
      (v.category && v.category.toLowerCase().includes(search)) ||
      (v.email && v.email.toLowerCase().includes(search)) ||
      (v.phone && v.phone.toLowerCase().includes(search));
  });

  if (filteredVendors.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" style="text-align: center; padding: 20px;">No vendors found</td></tr>';
    return;
  }

  tbody.innerHTML = filteredVendors.map(v => `
    <tr>
      <td><strong>${esc(v.name)}</strong></td>
      <td>${esc(v.contactPerson || '-')}</td>
      <td><span class="badge badge-info">${esc(v.category || 'Other')}</span></td>
      <td>
        <div style="font-size: 12px;">${esc(v.email || '')}</div>
        <div style="font-size: 12px; color: #888;">${esc(v.phone || '')}</div>
      </td>
      <td>
        <button class="btn-secondary btn-small" onclick="editVendor('${v.id}')">Edit</button>
        <button class="btn-danger btn-small" onclick="deleteVendor('${v.id}')">Delete</button>
      </td>
    </tr>
  `).join('');
}

function showAddVendorModal() {
  document.getElementById('vendorModalTitle').textContent = 'Add Vendor';
  document.getElementById('vendorName').value = '';
  document.getElementById('vendorCategory').value = 'Supplier';
  document.getElementById('vendorContact').value = '';
  document.getElementById('vendorEmail').value = '';
  document.getElementById('vendorPhone').value = '';
  document.getElementById('vendorAddress').value = '';
  openModal('vendorModal');
}

async function saveVendor() {
  const name = document.getElementById('vendorName').value.trim();
  if (!name) { showError('Vendor name is required'); return; }

  const data = {
    name,
    category: document.getElementById('vendorCategory').value,
    contactPerson: document.getElementById('vendorContact').value,
    email: document.getElementById('vendorEmail').value,
    phone: document.getElementById('vendorPhone').value,
    address: document.getElementById('vendorAddress').value
  };

  try {
    const response = await apiFetch(`${API_URL}/vendors`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    
    if (response.ok) {
      closeModal('vendorModal');
      await loadVendorsAndExpenses();
      populateSelects();
      showMessage('✓ Vendor added');
    }
  } catch (error) {
    showError(error.message || 'Error saving vendor');
  }
}

async function deleteVendor(id) {
  if (!confirm('Are you sure you want to delete this vendor?')) return;
  try {
    await apiFetch(`${API_URL}/vendors/${id}`, { method: 'DELETE' });
    await loadVendorsAndExpenses();
    populateSelects();
    showMessage('✓ Vendor deleted');
  } catch (error) {
    showError(error.message || 'Error deleting vendor');
  }
}

function loadExpensesPage() {
  const tbody = document.getElementById('expenseList');
  if (!tbody) return;

  const search = document.getElementById('expenseSearch').value.toLowerCase();
  const categoryFilter = document.getElementById('expenseCategoryFilter').value;
  const vendorFilter = document.getElementById('expenseVendorFilter').value;

  const filtered = allData.expenses.filter(e => {
    const matchesSearch = e.expenseNo.toLowerCase().includes(search) || 
                         (e.description && e.description.toLowerCase().includes(search)) ||
                         (e.vendorName && e.vendorName.toLowerCase().includes(search));
    const matchesCategory = categoryFilter === 'all' || e.category === categoryFilter;
    const matchesVendor = vendorFilter === 'all' || e.vendorId === vendorFilter;
    return matchesSearch && matchesCategory && matchesVendor;
  });

  // Calculate stats
  const now = new Date();
  const firstDayMTD = new Date(now.getFullYear(), now.getMonth(), 1);
  
  const mtdExpenses = allData.expenses.filter(e => new Date(e.expenseDate) >= firstDayMTD);
  const totalMTD = mtdExpenses.reduce((sum, e) => sum + e.totalAmount, 0);
  const countMTD = mtdExpenses.length;
  const pending = allData.expenses.filter(e => e.status === 'Pending').reduce((sum, e) => sum + e.totalAmount, 0);

  document.getElementById('expTotalMTD').textContent = `₹${totalMTD.toLocaleString(undefined, {minimumFractionDigits: 2})}`;
  document.getElementById('expCountMTD').textContent = countMTD.toLocaleString();
  document.getElementById('expPending').textContent = `₹${pending.toLocaleString(undefined, {minimumFractionDigits: 2})}`;

  if (filtered.length === 0) {
    tbody.innerHTML = '<tr><td colspan="8" style="text-align: center; padding: 20px;">No expenses found</td></tr>';
    return;
  }

  tbody.innerHTML = filtered.map(e => `
    <tr>
      <td>${new Date(e.expenseDate).toLocaleDateString()}</td>
      <td><span style="font-family: monospace; font-size: 11px;">${esc(e.expenseNo)}</span></td>
      <td><span class="badge badge-info">${esc(e.category)}</span></td>
      <td><strong>${esc(e.vendorName || '-')}</strong></td>
      <td>${esc(e.description || '-')}</td>
      <td style="font-weight: 700;">₹${e.totalAmount.toFixed(2)}</td>
      <td><span class="badge ${e.status === 'Paid' ? 'badge-success' : 'badge-warning'}">${esc(e.status)}</span></td>
      <td>
        <button class="btn-danger btn-small" onclick="deleteExpense('${e.id}')">Delete</button>
      </td>
    </tr>
  `).join('');
}

function filterExpenses() {
  loadExpensesPage();
}

function calculateExpenseTotal() {
  const amount = parseFloat(document.getElementById('expenseAmount').value) || 0;
  document.getElementById('expenseTotalPreview').textContent = `₹${amount.toFixed(2)}`;
}

function showAddExpenseModal() {
  const vendorSelect = document.getElementById('expenseVendor');
  vendorSelect.innerHTML = '<option value="">Select Vendor</option>' + 
    allData.vendors.map(v => `<option value="${v.id}">${esc(v.name)}</option>`).join('');

  document.getElementById('expenseDate').valueAsDate = new Date();
  document.getElementById('expenseAmount').value = '';
  document.getElementById('expenseDesc').value = '';
  document.getElementById('expenseNotes').value = '';
  document.getElementById('expenseRef').value = '';
  calculateExpenseTotal();
  openModal('expenseModal');
}

async function saveExpense() {
  const amount = parseFloat(document.getElementById('expenseAmount').value);
  if (!amount || amount <= 0) { showError('Please enter a valid amount'); return; }

  const data = {
    category: document.getElementById('expenseCategory').value,
    expenseDate: document.getElementById('expenseDate').value,
    vendorId: document.getElementById('expenseVendor').value || null,
    amount: amount,
    paymentMethod: document.getElementById('expenseMethod').value,
    referenceNo: document.getElementById('expenseRef').value,
    description: document.getElementById('expenseDesc').value,
    notes: document.getElementById('expenseNotes').value,
    status: 'Paid'
  };

  try {
    const response = await apiFetch(`${API_URL}/expenses`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    
    if (response.ok) {
      closeModal('expenseModal');
      await loadVendorsAndExpenses();
      showMessage('✓ Expense recorded');
    }
  } catch (error) {
    showError(error.message || 'Error saving expense');
  }
}

async function deleteExpense(id) {
  if (!confirm('Are you sure you want to delete this expense?')) return;
  try {
    const response = await apiFetch(`${API_URL}/expenses/${id}`, { method: 'DELETE' });
    if (response.ok) {
      await loadVendorsAndExpenses();
      showMessage('✓ Expense deleted');
    }
  } catch (error) {
    showError(error.message || 'Error deleting expense');
  }
}

function exportExpenses() {
  if (allData.expenses.length === 0) { showError('No data to export'); return; }
  
  const headers = ['Date', 'Number', 'Category', 'Vendor', 'Description', 'Amount', 'Total', 'Method', 'Status'];
  const rows = allData.expenses.map(e => [
    new Date(e.expenseDate).toLocaleDateString(),
    e.expenseNo,
    e.category,
    e.vendorName || '',
    e.description || '',
    e.amount,
    e.totalAmount,
    e.paymentMethod,
    e.status
  ]);

  let csvContent = "data:text/csv;charset=utf-8," 
    + headers.join(",") + "\n"
    + rows.map(r => r.join(",")).join("\n");

  const encodedUri = encodeURI(csvContent);
  const link = document.createElement("a");
  link.setAttribute("href", encodedUri);
  link.setAttribute("download", `expenses_${new Date().toISOString().split('T')[0]}.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

// ============ CUSTOMERS ============
function showAddCustomerModal() {
  document.getElementById('customerName').value = '';
  document.getElementById('customerEmail').value = '';
  document.getElementById('customerPhone').value = '';
  document.getElementById('customerCity').value = '';
  document.getElementById('customerAddress').value = '';
  document.getElementById('customerGstin').value = '';
  openModal('customerModal');
}

async function saveCustomer() {
  const name = document.getElementById('customerName').value.trim();
  if (!name) { showError('Customer name required'); return; }

  const data = {
    name,
    email: document.getElementById('customerEmail').value,
    phone: document.getElementById('customerPhone').value,
    city: document.getElementById('customerCity').value,
    address: document.getElementById('customerAddress').value,
    gstin: document.getElementById('customerGstin').value.trim().toUpperCase()
  };

  try {
    await apiFetch(`${API_URL}/customers`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('customerModal');
    await loadAllData();
    showMessage('✓ Customer added');
  } catch (error) {
    showError(error.message || 'Error saving customer');
  }
}

function loadCustomersPage() {
  const tbody = document.getElementById('customersTable');
  const search = document.getElementById('customerSearch')?.value.toLowerCase().trim() || '';
  const filteredCustomers = allData.customers.filter(c => {
    if (!search) return true;
    return (c.name && c.name.toLowerCase().includes(search)) ||
      (c.email && c.email.toLowerCase().includes(search)) ||
      (c.phone && c.phone.toLowerCase().includes(search)) ||
      (c.city && c.city.toLowerCase().includes(search));
  });

  if (filteredCustomers.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" style="text-align: center; padding: 30px;">No customers found</td></tr>';
    return;
  }

  tbody.innerHTML = filteredCustomers.map(c => `
    <tr>
      <td>${esc(c.name)}</td>
      <td>${esc(c.email || '-')}</td>
      <td>${esc(c.phone || '-')}</td>
      <td>${esc(c.city || '-')}</td>
      <td>
        <button class="btn-secondary btn-small" onclick="editCustomer('${c.id}')">Edit</button>
        <button class="btn-danger btn-small" onclick="deleteCustomer('${c.id}')">Delete</button>
      </td>
    </tr>
  `).join('');
}

async function deleteCustomer(id) {
  if (!confirm('Delete customer?')) return;
  try {
    await apiFetch(`${API_URL}/customers/${id}`, { method: 'DELETE' });
    await loadAllData();
    showMessage('✓ Customer deleted');
  } catch (error) {
    showError(error.message || 'Error deleting customer');
  }
}

// ============ DASHBOARD ============
async function loadDashboard() {
  try {
    const stats = await apiFetch(`${API_URL}/dashboard/stats`).then(r => r.json());
    const report = await apiFetch(`${API_URL}/reports/dashboard`).then(r => r.json());
    const inventory = await apiFetch(`${API_URL}/reports/inventory`).then(r => r.json());

    // Calculate 30d ranges
    const thirtyDaysAgo = new Date();
    thirtyDaysAgo.setDate(thirtyDaysAgo.getDate() - 30);

    const last30dInvoices = allData.invoices.filter(i =>
      i.status === 'Paid' && i.kind === 'sale' && parseDbDate(i.invoiceDate || i.createdAt) > thirtyDaysAgo);
    const revenue30d = last30dInvoices.reduce((sum, i) => sum + (i.total || 0) - (i.returnedAmount || 0), 0);
    const salesCount30d = last30dInvoices.length || 0;

    // Profit from sales: price less discount and returns, minus the cost of goods that
    // did not come back to stock. Tax is not profit.
    let profitFromSales = 0;
    last30dInvoices.forEach(invoice => {
      const kept = invoice.total > 0 ? 1 - (invoice.returnedAmount || 0) / invoice.total : 1;
      profitFromSales += (invoice.subtotal - (invoice.discount || 0) - (invoice.taxInclusive ? invoice.taxAmount : 0)) * kept;
      invoice.items.forEach(item => {
        profitFromSales -= (item.cost || 0) * (item.quantity - (item.restockedQty || 0));
      });
    });

    const totalExpenses30d = allData.expenses
      .filter(e => new Date(e.expenseDate) > thirtyDaysAgo)
      .reduce((sum, e) => sum + e.totalAmount, 0);

    // Total profit = profit from sales - expenses
    const profit30d = profitFromSales - totalExpenses30d;

    document.getElementById('dashInvoices').textContent = allData.invoices.filter(i => i.kind === 'sale').length;
    document.getElementById('dashUdhaar').textContent = `₹${allData.invoices.reduce((sum, i) => sum + (i.customerId ? i.dueAmount : 0), 0).toFixed(2)}`;
    document.getElementById('dashRevenue').textContent = `₹${revenue30d.toFixed(2)}`;
    document.getElementById('dashSalesCount').textContent = salesCount30d;
    document.getElementById('dashProducts').textContent = stats.totalProducts || 0;
    document.getElementById('dashInventory').textContent = `₹${(inventory.inventoryValue || 0).toFixed(2)}`;
    document.getElementById('dashExpenses').textContent = `₹${totalExpenses30d.toFixed(2)}`;
    document.getElementById('dashCustomers').textContent = stats.totalCustomers || 0;

    const profitEl = document.getElementById('dashProfit');
    if (profitEl) {
      profitEl.textContent = `₹${profit30d.toFixed(2)}`;
      profitEl.classList.toggle('negative', profit30d < 0);
    }

    // Low stock
    const low = document.getElementById('lowStockList');
    const lowItems = inventory.lowStockProducts || [];
    const criticalItems = lowItems.filter(p => (p.stock || 0) <= Math.max(1, Math.floor((p.minStock || 1) * 0.3)));
    const warnItems = lowItems.filter(p => (p.stock || 0) < (p.minStock || 1) && !criticalItems.includes(p));

    if (lowItems.length === 0) {
      low.innerHTML = '<div class=\"chip\">All items well stocked ✓</div>';
    } else {
      const listMarkup = lowItems.slice(0, 5).map(p => {
        const pctRaw = (p.stock || 0) / (p.minStock || 1) * 100;
        const pct = Math.max(0, Math.min(110, Math.round(pctRaw)));
        const isCritical = pct < 40;
        return `
          <div class=\"low-stock-item ${isCritical ? 'critical' : ''}\">
            <div>
              <div class=\"low-name\">${esc(p.name)}</div>
              <div class=\"low-meta\">Stock ${esc(stockText(p))}, minimum ${esc(p.minStock)} • ${esc((p.category || 'General'))}</div>
              <div class=\"low-progress\"><span style=\"width:${pct}%\"></span></div>
            </div>
            <div class=\"low-badge\">${p.stock <= 0 ? 'Out' : 'Reorder'}</div>
          </div>
        `;
      }).join('');

      low.innerHTML = `
        <div class=\"low-stock-summary\">
          <span class=\"chip critical\">⛔ Critical: ${criticalItems.length}</span>
          <span class=\"chip alert\">⚠️ Reorder Soon: ${warnItems.length}</span>
          <span class=\"chip\">📦 Items Listed: ${Math.min(5, lowItems.length)}</span>
        </div>
        <div class=\"low-stock-list\">${listMarkup}</div>
      `;
    }

    // Revenue chart
    const monthly = await apiFetch(`${API_URL}/dashboard/monthly`).then(r => r.json());
    drawRevenueChart(monthly);
  } catch (error) {
    console.error('Error loading dashboard:', error);
  }
}

function drawRevenueChart(data) {
  const ctx = document.getElementById('revenueChart');
  if (!ctx) return;
  
  // Clear old chart if exists
  if (window.myRevenueChart) {
    window.myRevenueChart.destroy();
  }
  
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const values = months.map(m => data[m] || 0);
  
  window.myRevenueChart = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: months,
      datasets: [{
        label: 'Revenue',
        data: values,
        backgroundColor: '#3bb89e',
        borderRadius: 6
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: { beginAtZero: true } }
    }
  });
}

// ============ REPORTS ============
function showReportTab(tab) {
  document.querySelectorAll('.report-tab').forEach(t => t.style.display = 'none');
  const targetTab = document.getElementById(tab + 'ReportTab');
  if (targetTab) targetTab.style.display = 'block';
  
  document.querySelectorAll('#reports .tab-btn').forEach(b => b.classList.remove('active'));
  document.querySelector(`#reports .tab-btn[onclick*="'${tab}'"]`)?.classList.add('active');
  
  if (tab === 'sales') loadSalesReport();
  if (tab === 'inventory') loadInventoryReport();
  if (tab === 'gst') loadGstReport();
  if (tab === 'register') loadRegister();
}

async function loadSalesReport() {
  try {
    const salesData = await apiFetch(`${API_URL}/reports/sales`).then(r => r.json());
    const summary = document.getElementById('salesSummary');
    
    summary.innerHTML = `
      <div style="margin-bottom: 12px;">Total Revenue: <strong>₹${salesData.totalRevenue.toFixed(2)}</strong></div>
      <div style="margin-bottom: 12px;">Revenue by Status:</div>
      <ul style="margin-left: 20px; margin-bottom: 12px;">
        ${Object.entries(salesData.revenueByStatus).map(([status, rev]) => `<li>${esc(status)}: ₹${rev.toFixed(2)}</li>`).join('')}
      </ul>
      <div style="margin-bottom: 12px;">Top Products:</div>
      <ul style="margin-left: 20px;">
        ${salesData.topProducts.map(p => `<li>${esc(p.name)}: ₹${p.revenue.toFixed(2)} (${formatQty(p.quantity)} units)</li>`).join('')}
      </ul>
    `;
    
    // Draw daily sales chart (using revenue by month for now as an example)
    drawDailySalesChart(salesData.revenueByMonth);
  } catch (error) {
    console.error('Error loading sales report:', error);
  }
}

function drawDailySalesChart(data) {
  const ctx = document.getElementById('dailySalesChart');
  if (!ctx) return;

  if (window.myDailySalesChart) {
    window.myDailySalesChart.destroy();
  }

  const labels = Object.keys(data).reverse();
  const values = Object.values(data).reverse();

  window.myDailySalesChart = new Chart(ctx, {
    type: 'line',
    data: {
      labels: labels,
      datasets: [{
        label: 'Monthly Revenue',
        data: values,
        borderColor: '#3bb89e',
        backgroundColor: 'rgba(59, 184, 158, 0.1)',
        fill: true,
        tension: 0.4
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: { beginAtZero: true } }
    }
  });
}

async function loadInventoryReport() {
  try {
    const inventory = await apiFetch(`${API_URL}/reports/inventory`).then(r => r.json());
    
    document.getElementById('totalInvValue').textContent = `₹${inventory.inventoryValue?.toFixed(2) || '0'}`;
    
    const status = document.getElementById('inventoryStatus');
    status.innerHTML = `
      <div style="margin-bottom: 12px;">Total Items in Stock: <strong>${inventory.totalItems}</strong></div>
      <div style="margin-bottom: 12px; color: #e74c3c;">Low Stock Products: <strong>${inventory.lowStockProducts.length}</strong></div>
      <div style="margin-bottom: 12px;">Inventory by Category:</div>
      <ul style="margin-left: 20px;">
        ${inventory.productsByCategory.map(c => `<li>${esc(c.category || 'Uncategorized')}: ${formatQty(c.stock)} units (${c.count} types)</li>`).join('')}
      </ul>
    `;
  } catch (error) {
    console.error('Error loading inventory report:', error);
  }
}

function loadReports() {
  showReportTab('sales');
}

// ============ SETTINGS ============
let logoBase64 = '';

function handleLogoUpload(event) {
  const file = event.target.files[0];
  if (!file) return;

  const reader = new FileReader();
  reader.onload = function(e) {
    logoBase64 = e.target.result;
    const preview = document.getElementById('logoPreview');
    const placeholder = document.getElementById('logoPlaceholder');
    const removeBtn = document.getElementById('removeLogoBtn');
    
    preview.src = logoBase64;
    preview.style.display = 'block';
    placeholder.style.display = 'none';
    removeBtn.style.display = 'inline-block';
  };
  reader.readAsDataURL(file);
}

function removeLogo() {
  logoBase64 = '';
  const preview = document.getElementById('logoPreview');
  const placeholder = document.getElementById('logoPlaceholder');
  const removeBtn = document.getElementById('removeLogoBtn');
  const uploadInput = document.getElementById('logoUpload');
  
  preview.src = '';
  preview.style.display = 'none';
  placeholder.style.display = 'block';
  removeBtn.style.display = 'none';
  uploadInput.value = '';
}

function loadSettingsPage() {
  const s = allData.settings || {};
  document.getElementById('businessName').value = s.businessName || '';
  document.getElementById('businessEmail').value = s.businessEmail || '';
  document.getElementById('businessPhone').value = s.businessPhone || '';
  document.getElementById('businessAddress').value = s.businessAddress || '';
  document.getElementById('invoicePrefix').value = s.invoicePrefix || 'INV';
  document.getElementById('taxName').value = s.taxName || 'Tax';
  document.getElementById('taxRate').value = s.taxRate ?? 0;
  document.getElementById('gstNumber').value = s.gstNumber || '';
  document.getElementById('gstMode').value = s.gstMode || 'off';
  document.getElementById('printSize').value = s.printSize || 'A4';
  
  document.getElementById('drugLicenseNo').value = s.drugLicenseNo || '';
  document.querySelectorAll('input[name="shopType"]').forEach(input => {
    input.checked = input.value === (s.shopType || 'general');
  });
  applyShopType(s.shopType);

  // Other Settings
  document.getElementById('currencySymbol').value = s.currency || '₹';
  document.getElementById('dateFormat').value = s.dateFormat || 'DD/MM/YYYY';
  document.getElementById('itemsPerPage').value = s.itemsPerPage || 10;
  document.getElementById('notifyLowStock').checked = s.notifyLowStock !== false;
  document.getElementById('notifyOverdue').checked = s.notifyOverdue !== false;
  
  logoBase64 = s.logo || '';
  const preview = document.getElementById('logoPreview');
  const placeholder = document.getElementById('logoPlaceholder');
  const removeBtn = document.getElementById('removeLogoBtn');
  
  if (logoBase64) {
    preview.src = logoBase64;
    preview.style.display = 'block';
    placeholder.style.display = 'none';
    removeBtn.style.display = 'inline-block';
  } else {
    preview.src = '';
    preview.style.display = 'none';
    placeholder.style.display = 'block';
    removeBtn.style.display = 'none';
  }

  loadUsersSection();
  
  // Show/hide reset database button based on user role
  const resetBtn = document.getElementById('resetDatabaseBtn');
  const resetNotAuth = document.getElementById('resetDatabaseNotAuthorized');
  if (resetBtn && resetNotAuth) {
    if (currentUser && currentUser.roleName === 'admin') {
      resetBtn.style.display = 'block';
      resetNotAuth.style.display = 'none';
    } else {
      resetBtn.style.display = 'none';
      resetNotAuth.style.display = 'block';
    }
  }
}

function loadUsersSection() {
  const users = allData.users || [];
  const roles = allData.roles || [];

  // Update pills
  const totalUsersEl = document.getElementById('totalUsersCount');
  const adminUsersEl = document.getElementById('adminUsersCount');
  const inactiveUsersEl = document.getElementById('inactiveUsersCount');
  if (totalUsersEl) totalUsersEl.textContent = `${users.length} user${users.length === 1 ? '' : 's'}`;
  if (adminUsersEl) {
    const adminCount = users.filter(u => {
      const role = roles.find(r => r.id === u.roleId);
      return role?.name?.toLowerCase() === 'admin';
    }).length;
    adminUsersEl.textContent = `${adminCount} admin${adminCount === 1 ? '' : 's'}`;
  }
  if (inactiveUsersEl) {
    const inactiveCount = users.filter(u => u.isActive === 0).length;
    inactiveUsersEl.textContent = `${inactiveCount} inactive`;
  }

  // Apply search filter
  const searchInput = document.getElementById('userSearchTerm');
  const searchTerm = searchInput ? searchInput.value.trim().toLowerCase() : '';
  const filteredUsers = searchTerm
    ? users.filter(user => {
        const role = roles.find(r => r.id === user.roleId);
        return [
          user.username,
          user.fullName,
          user.email,
          role?.name
        ].some(val => (val || '').toLowerCase().includes(searchTerm));
      })
    : users;

  const roleSelect = document.getElementById('newUserRole');
  if (roleSelect) {
    roleSelect.innerHTML = roles.map(role => `<option value="${role.id}">${esc(role.name)}</option>`).join('') || '<option value="">No role</option>';
  }

  const tbody = document.getElementById('usersTableBody');
  const emptyState = document.getElementById('usersEmptyState');

  if (tbody) {
    tbody.innerHTML = filteredUsers.map(user => {
      const role = roles.find(r => r.id === user.roleId);
      const isActive = user.isActive !== 0;
      const statusBadge = `<span class="status-badge"><span class="status-dot ${isActive ? 'status-active' : 'status-inactive'}"></span>${isActive ? 'Active' : 'Inactive'}</span>`;

      return `<tr>
        <td>${esc(user.username || '')}</td>
        <td>${esc(user.fullName || '')}</td>
        <td>${esc(user.email || '')}</td>
        <td>${esc(role?.name || 'Unknown')}</td>
        <td>${statusBadge}</td>
        <td style="display:flex; gap:6px; flex-wrap:wrap;">
          <button class="btn-small btn-secondary" onclick="editUser('${user.id}')">Edit</button>
          <button class="btn-small btn-warning" onclick="changePassword('${user.id}')">Password</button>
          <button class="btn-small btn-danger" onclick="deleteUser('${user.id}')">Delete</button>
        </td>
      </tr>`;
    }).join('');
  }

  if (emptyState) {
    emptyState.style.display = filteredUsers.length ? 'none' : 'block';
  }
}

async function createUser() {
  const username = document.getElementById('newUserUsername').value.trim();
  const password = document.getElementById('newUserPassword').value;
  const roleId = document.getElementById('newUserRole').value;
  const fullName = document.getElementById('newUserFullName').value.trim();
  const email = document.getElementById('newUserEmail').value.trim();

  if (!username || !password || !roleId || !fullName || !email) {
    showError('All user fields are required');
    return;
  }

  try {
    const response = await apiFetch(`${API_URL}/users`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, fullName, email, roleId })
    });

    const result = await response.json();
    if (response.ok && result.success) {
      await loadAllData();
      loadUsersSection();
      showMessage('User created successfully');

      document.getElementById('newUserUsername').value = '';
      document.getElementById('newUserPassword').value = '';
      document.getElementById('newUserFullName').value = '';
      document.getElementById('newUserEmail').value = '';
    } else {
      showError(result.message || 'Failed to create user');
    }
  } catch (error) {
    console.error('Error creating user:', error);
    showError(error.message || 'Error creating user');
  }
}

async function editUser(userId) {
  const user = allData.users.find(u => u.id === userId);
  if (!user) {
    showError('User not found');
    return;
  }

  document.getElementById('editUserId').value = userId;
  document.getElementById('editUserUsername').value = user.username || '';
  document.getElementById('editUserFullName').value = user.fullName || '';
  document.getElementById('editUserEmail').value = user.email || '';

  // Populate role dropdown
  const roleSelect = document.getElementById('editUserRole');
  roleSelect.innerHTML = allData.roles.map(role => 
    `<option value="${role.id}" ${role.id === user.roleId ? 'selected' : ''}>${esc(role.name)}</option>`
  ).join('');

  openModal('editUserModal');
}

async function updateUser() {
  const id = document.getElementById('editUserId').value;
  const username = document.getElementById('editUserUsername').value.trim();
  const fullName = document.getElementById('editUserFullName').value.trim();
  const email = document.getElementById('editUserEmail').value.trim();
  const roleId = document.getElementById('editUserRole').value;

  if (!username || !fullName || !email || !roleId) {
    showError('All fields are required');
    return;
  }

  try {
    const response = await apiFetch(`${API_URL}/users/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, fullName, email, roleId })
    });

    const result = await response.json();
    if (response.ok && result.success) {
      closeModal('editUserModal');
      await loadAllData();
      loadUsersSection();
      showMessage('User updated successfully');
    } else {
      showError(result.message || 'Failed to update user');
    }
  } catch (error) {
    console.error('Error updating user:', error);
    showError(error.message || 'Error updating user');
  }
}

async function deleteUser(id) {
  const user = allData.users.find(u => u.id === id);
  if (!confirm(`Are you sure you want to delete user "${user?.username}"? This action cannot be undone.`)) return;
  try {
    await apiFetch(`${API_URL}/users/${id}`, { method: 'DELETE' });
    closeModal('editUserModal');
    await loadAllData();
    showMessage('✓ User deleted');
  } catch (error) {
    showError(error.message || 'Error deleting user');
  }
}

function deleteUserWithConfirm() {
  deleteUser(document.getElementById('editUserId').value);
}

async function changePassword(userId) {
  const user = allData.users.find(u => u.id === userId);
  if (!user) {
    showError('User not found');
    return;
  }

  document.getElementById('changePasswordUserId').value = userId;
  document.getElementById('changedUserPassword').value = '';
  document.getElementById('confirmUserPassword').value = '';

  openModal('changePasswordModal');
}

async function updateUserPassword() {
  const userId = document.getElementById('changePasswordUserId').value;
  const newPassword = document.getElementById('changedUserPassword').value;
  const confirmPassword = document.getElementById('confirmUserPassword').value;

  if (!newPassword || !confirmPassword) {
    showError('Both password fields are required');
    return;
  }

  if (newPassword !== confirmPassword) {
    showError('Passwords do not match');
    return;
  }

  try {
    const response = await apiFetch(`${API_URL}/users/${userId}/change-password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ newPassword })
    });

    const result = await response.json();
    if (response.ok && result.success) {
      closeModal('changePasswordModal');
      showMessage('Password changed successfully');
    } else {
      showError(result.message || 'Failed to change password');
    }
  } catch (error) {
    console.error('Error changing password:', error);
    showError(error.message || 'Error changing password');
  }
}

async function saveSettings() {
  const { taxRate, gst, ...existingSettings } = allData.settings || {};
  const settings = {
    ...existingSettings,
    businessName: document.getElementById('businessName').value,
    businessEmail: document.getElementById('businessEmail').value,
    businessPhone: document.getElementById('businessPhone').value,
    businessAddress: document.getElementById('businessAddress').value,
    invoicePrefix: document.getElementById('invoicePrefix').value,
    logo: logoBase64,
    shopType: document.querySelector('input[name="shopType"]:checked')?.value || 'general',
    drugLicenseNo: document.getElementById('drugLicenseNo').value,
    currency: document.getElementById('currencySymbol').value,
    taxRate: parseFloat(document.getElementById('taxRate').value) || 0,
    taxName: document.getElementById('taxName').value || 'Tax',
    gstNumber: document.getElementById('gstNumber').value || '',
    gstMode: document.getElementById('gstMode').value,
    printSize: document.getElementById('printSize').value,
    dateFormat: document.getElementById('dateFormat').value,
    itemsPerPage: parseInt(document.getElementById('itemsPerPage').value),
    notifyLowStock: document.getElementById('notifyLowStock').checked,
    notifyOverdue: document.getElementById('notifyOverdue').checked
  };

  try {
    const result = await apiFetch(`${API_URL}/settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settings)
    }).then(r => r.json());
    allData.settings = { ...settings, ...result.settings };
    applyShopType(allData.settings.shopType);
    applyDefaultTaxToPOS();
    updatePOSCart();
    updateSidebarFromSettings();
    showMessage('✓ Settings saved');
  } catch (error) {
    showError(error.message || 'Error saving settings');
  }
}

function exportData() {
  const dataStr = JSON.stringify(allData, null, 2);
  const dataBlob = new Blob([dataStr], { type: 'application/json' });
  const url = URL.createObjectURL(dataBlob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `backup_${new Date().toISOString().split('T')[0]}.json`;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  showMessage('✓ Data exported successfully');
}

function showResetDatabaseModal() {
  if (!currentUser || currentUser.roleName !== 'admin') {
    showError('Only administrators can reset the database');
    return;
  }
  
  // Clear password field
  document.getElementById('resetAdminPassword').value = '';
  openModal('resetDatabaseModal');
}

async function confirmResetDatabase() {
  const adminPassword = document.getElementById('resetAdminPassword').value;
  
  if (!adminPassword) {
    showError('Please enter the admin password');
    return;
  }
  
  // Show confirmation
  if (!confirm('⚠️ FINAL WARNING: Are you absolutely sure? All data will be permanently deleted!\n\nThis action cannot be undone.')) {
    return;
  }
  
  try {
    const response = await apiFetch(`${API_URL}/reset-database`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({ adminPassword })
    });
    
    const result = await response.json();
    
    if (response.ok && result.success) {
      closeModal('resetDatabaseModal');
      showMessage('✓ Database has been reset successfully. Logging out...');
      
      // Show the default credentials
      setTimeout(() => {
        alert(`Database Reset Complete!\n\nDefault Admin Credentials:\nUsername: ${result.defaultUsername}\nPassword: ${result.defaultPassword}\n\nPlease log in again.`);
        // Logout without confirmation prompt
        logout(true);
      }, 1000);
    } else {
      showError(result.error || 'Failed to reset database');
    }
  } catch (error) {
    console.error('Error resetting database:', error);
    showError(error.message || 'Error resetting database');
  }
}

// Update loadSettingsPage to show/hide reset button based on user role

// ============ UTILITIES ============
function updateSidebarFromSettings() {
  const name = allData.settings.businessName || 'My Business';
  const logoText = name.substring(0, 2).toUpperCase();
  const logoUrl = allData.settings.logo || '';
  
  const logoBox = document.getElementById('sidebarLogoBox');
  const logoTextEl = document.getElementById('sidebarLogoText');
  
  if (logoBox) {
    if (logoUrl) {
      logoBox.innerHTML = `<img src="${esc(logoUrl)}" style="width: 100%; height: 100%; object-fit: contain;">`;
      logoBox.style.padding = '2px';
    } else {
      logoBox.textContent = logoText;
      logoBox.style.padding = '0';
    }
  }
  if (logoTextEl) logoTextEl.textContent = name;
}

function populateSelects() {
  // POS customer select
  const posCustSelect = document.getElementById('posCustomerSelect');
  if (posCustSelect) {
    const currentVal = posCustSelect.value;
    posCustSelect.innerHTML = '<option value="">Walk-in Customer</option>' + 
      allData.customers.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
    posCustSelect.value = currentVal;
  }

  // Stock product select
  const stockSelect = document.getElementById('stockProduct');
  if (stockSelect) {
    stockSelect.innerHTML = '<option value="">Select Product</option>';
    allData.products.forEach(p => {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = p.name;
      stockSelect.appendChild(opt);
    });
  }

  // Edit Stock product select
  const editStockSelect = document.getElementById('editStockProduct');
  if (editStockSelect) {
    editStockSelect.innerHTML = '<option value="">Select Product</option>';
    allData.products.forEach(p => {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = p.name;
      editStockSelect.appendChild(opt);
    });
  }

  // Payment invoice select
  const paySelect = document.getElementById('paymentInvoice');
  if (paySelect) {
    paySelect.innerHTML = '<option value="">Select Invoice</option>';
    allData.invoices.filter(inv => !isSettled(inv)).forEach(inv => {
      const opt = document.createElement('option');
      opt.value = inv.id;
      opt.textContent = `${inv.invoiceNo} - ${inv.customerName || 'Walk-in Customer'} (₹${inv.dueAmount.toFixed(2)} due)`;
      paySelect.appendChild(opt);
    });
  }

  // Expense vendor filter
  const expVendorFilter = document.getElementById('expenseVendorFilter');
  if (expVendorFilter) {
    const currentVal = expVendorFilter.value;
    expVendorFilter.innerHTML = '<option value="all">All Vendors</option>' + 
      allData.vendors.map(v => `<option value="${v.id}">${esc(v.name)}</option>`).join('');
    expVendorFilter.value = currentVal;
  }
}

// ============ EDIT PRODUCT ============
function editProduct(productId) {
  const product = allData.products.find(p => p.id === productId);
  if (!product) {
    showError('Product not found');
    return;
  }

  document.getElementById('editProductId').value = productId;
  document.getElementById('editProductName').value = product.name;
  document.getElementById('editProductCategory').value = product.category || '';
  document.getElementById('editProductUnit').value = product.unit || 'Pieces';
  document.getElementById('editProductPrice').value = product.price;
  document.getElementById('editProductCost').value = product.cost || '';
  document.getElementById('editProductStock').value = product.stock;
  document.getElementById('editProductMinStock').value = product.minStock;
  document.getElementById('editProductSKU').value = product.sku || '';
  
  fillExtraFields('editProduct', product);
  openModal('editProductModal');
}

async function updateProduct() {
  const id = document.getElementById('editProductId').value;
  const name = document.getElementById('editProductName').value.trim();
  if (!name) { showError('Product name required'); return; }

  const data = {
    name,
    category: document.getElementById('editProductCategory').value,
    unit: document.getElementById('editProductUnit').value,
    price: parseFloat(document.getElementById('editProductPrice').value) || 0,
    cost: parseFloat(document.getElementById('editProductCost').value) || 0,
    stock: parseFloat(document.getElementById('editProductStock').value) || 0,
    minStock: parseFloat(document.getElementById('editProductMinStock').value) || 10,
    sku: document.getElementById('editProductSKU').value,
    ...readExtraFields('editProduct')
  };

  try {
    await apiFetch(`${API_URL}/products/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('editProductModal');
    await loadAllData();
    showMessage('✓ Product updated');
  } catch (error) {
    showError(error.message || 'Error updating product');
    console.error(error);
  }
}

function deleteProductWithConfirm() {
  deleteProduct(document.getElementById('editProductId').value);
  closeModal('editProductModal');
}

// ============ EDIT CUSTOMER ============
function editCustomer(customerId) {
  const customer = allData.customers.find(c => c.id === customerId);
  if (!customer) {
    showError('Customer not found');
    return;
  }

  document.getElementById('editCustomerId').value = customerId;
  document.getElementById('editCustomerName').value = customer.name;
  document.getElementById('editCustomerEmail').value = customer.email || '';
  document.getElementById('editCustomerPhone').value = customer.phone || '';
  document.getElementById('editCustomerCity').value = customer.city || '';
  document.getElementById('editCustomerAddress').value = customer.address || '';
  document.getElementById('editCustomerGstin').value = customer.gstin || '';
  
  openModal('editCustomerModal');
}

async function updateCustomer() {
  const id = document.getElementById('editCustomerId').value;
  const name = document.getElementById('editCustomerName').value.trim();
  if (!name) { showError('Customer name required'); return; }

  const data = {
    name,
    email: document.getElementById('editCustomerEmail').value,
    phone: document.getElementById('editCustomerPhone').value,
    city: document.getElementById('editCustomerCity').value,
    address: document.getElementById('editCustomerAddress').value,
    gstin: document.getElementById('editCustomerGstin').value.trim().toUpperCase()
  };

  try {
    await apiFetch(`${API_URL}/customers/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('editCustomerModal');
    await loadAllData();
    showMessage('✓ Customer updated');
  } catch (error) {
    showError(error.message || 'Error updating customer');
    console.error(error);
  }
}

function deleteCustomerWithConfirm() {
  deleteCustomer(document.getElementById('editCustomerId').value);
  closeModal('editCustomerModal');
}

// ============ EDIT SUPPLIER ============
function editSupplier(supplierId) {
  const supplier = allData.suppliers.find(s => s.id === supplierId);
  if (!supplier) {
    showError('Supplier not found');
    return;
  }

  document.getElementById('editSupplierId').value = supplierId;
  document.getElementById('editSupplierName').value = supplier.name;
  document.getElementById('editSupplierContact').value = supplier.contactPerson || '';
  document.getElementById('editSupplierEmail').value = supplier.email || '';
  document.getElementById('editSupplierPhone').value = supplier.phone || '';
  document.getElementById('editSupplierCity').value = supplier.city || '';
  document.getElementById('editSupplierGstin').value = supplier.gstin || '';
  
  openModal('editSupplierModal');
}

async function updateSupplier() {
  const id = document.getElementById('editSupplierId').value;
  const name = document.getElementById('editSupplierName').value.trim();
  if (!name) { showError('Supplier name required'); return; }

  const data = {
    name,
    contactPerson: document.getElementById('editSupplierContact').value,
    email: document.getElementById('editSupplierEmail').value,
    phone: document.getElementById('editSupplierPhone').value,
    city: document.getElementById('editSupplierCity').value,
    gstin: document.getElementById('editSupplierGstin').value.trim().toUpperCase()
  };

  try {
    await apiFetch(`${API_URL}/suppliers/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('editSupplierModal');
    await loadAllData();
    showMessage('✓ Supplier updated');
  } catch (error) {
    showError(error.message || 'Error updating supplier');
    console.error(error);
  }
}

function deleteSupplierWithConfirm() {
  deleteSupplier(document.getElementById('editSupplierId').value);
  closeModal('editSupplierModal');
}

// ============ EDIT STOCK MOVEMENT ============
function editStockMovement(movementId) {
  const movement = allData.stockMovements.find(m => m.id === movementId);
  if (!movement) {
    showError('Movement not found');
    return;
  }

  document.getElementById('editStockId').value = movementId;
  document.getElementById('editStockProduct').value = movement.productId;
  document.getElementById('editStockType').value = movement.type;
  document.getElementById('editStockQuantity').value = movement.quantity;
  document.getElementById('editStockReason').value = movement.reason || '';
  
  openModal('editStockModal');
}

async function updateStockMovement() {
  const id = document.getElementById('editStockId').value;
  const productId = document.getElementById('editStockProduct').value;
  if (!productId) { showError('Select product'); return; }

  const qty = parseFloat(document.getElementById('editStockQuantity').value);
  if (isNaN(qty) || qty <= 0) { showError('Enter valid quantity'); return; }

  const data = {
    productId,
    type: document.getElementById('editStockType').value,
    quantity: qty,
    reason: document.getElementById('editStockReason').value
  };

  try {
    await apiFetch(`${API_URL}/stock-movements/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data)
    });
    closeModal('editStockModal');
    await loadAllData();
    showMessage('✓ Movement updated');
  } catch (error) {
    showError(error.message || 'Error updating movement');
    console.error(error);
  }
}

async function deleteStockMovement(id) {
  if (!confirm('Delete this movement?')) return;
  try {
    await apiFetch(`${API_URL}/stock-movements/${id}`, { method: 'DELETE' });
    await loadAllData();
    showMessage('✓ Movement deleted');
  } catch (error) {
    showError(error.message || 'Error deleting movement');
  }
}

function deleteStockMovementWithConfirm() {
  deleteStockMovement(document.getElementById('editStockId').value);
  closeModal('editStockModal');
}

// ============ INVOICE PREVIEW ============
function viewInvoice(invoiceId) {
  const invoice = allData.invoices.find(inv => inv.id === invoiceId);
  if (!invoice) {
    showError('Invoice not found');
    return;
  }
  
  // Prepare data for showInvoicePreview
  const previewData = {
    ...invoice,
    items: invoice.items || [],
    discountPercent: invoice.discountPercent || (invoice.subtotal > 0 ? (invoice.discount / invoice.subtotal) * 100 : 0),
    taxRate: invoice.taxRate || invoice.taxPercent || 0,
    taxAmount: invoice.taxAmount || 0,
    paymentMethod: invoice.paymentMethod || 'Paid'
  };
  
  showInvoicePreview(previewData);
}

function showInvoicePreview(saleData) {
  const content = document.getElementById('invoicePreviewContent');
  const currency = getCurrencySymbol();
  
  const items = saleData.items || posCart;
  const customer = allData.customers.find(c => c.id === saleData.customerId);
  const customerName = customer?.name || saleData.customerName || 'Walk-in Customer';
  
  let subtotal = 0;
  let itemsHtml = '';
  
  items.forEach(item => {
    const amount = item.price * item.quantity;
    subtotal += amount;
    itemsHtml += `
      <tr>
        <td style="padding: 8px;">${esc(item.description || item.name)}${batchLine(item)}${itemDetails(item)}${item.returnedQty > 0 ? `<div style="color: #c0392b;">Returned: ${esc(itemQty(item, item.returnedQty))}</div>` : ''}</td>
        <td style="padding: 8px; text-align: center;">${esc(itemQty(item))}</td>
        <td style="padding: 8px; text-align: right;">${esc(currency)}${itemRate(item).toFixed(2)}</td>
        <td style="padding: 8px; text-align: right;">${esc(currency)}${amount.toFixed(2)}</td>
      </tr>
    `;
  });
  
  const discountPercent = Number(saleData.discountPercent ?? (saleData.subtotal > 0 ? (saleData.discount / saleData.subtotal) * 100 : 0)) || 0;
  const discountAmount = saleData.discount !== undefined ? Number(saleData.discount) : subtotal * (discountPercent / 100);
  const discountClamped = Math.min(discountAmount, subtotal);
  const taxableAmount = Math.max(subtotal - discountClamped, 0);
  const taxRate = Number(saleData.taxRate ?? saleData.taxPercent ?? allData.settings?.taxRate ?? 0) || 0;
  // GST inside the prices is shown on its own below the total
  const taxAmount = saleData.taxInclusive ? 0
    : saleData.taxAmount !== undefined ? Number(saleData.taxAmount) : taxableAmount * (taxRate / 100);
  const total = saleData.total !== undefined ? Number(saleData.total) : taxableAmount + taxAmount;
  
  const paidAmount = saleData.paidAmount || 0;
  const returnedAmount = saleData.returnedAmount || 0;
  const balance = saleData.dueAmount !== undefined ? saleData.dueAmount : total - paidAmount;

  // Print the invoice's own date. Date-only invoices have no time to show.
  const invoiceDate = saleData.invoiceDate || new Date().toISOString();
  const today = parseDbDate(invoiceDate).toLocaleDateString('en-IN', {
    day: '2-digit', month: 'short', year: 'numeric',
    ...(invoiceDate.length > 10 ? { hour: '2-digit', minute: '2-digit' } : {})
  });
  const invoiceNo = saleData.invoiceNo || `${allData.settings.invoicePrefix || 'INV'}-${Date.now().toString().slice(-6)}`;
  
  content.innerHTML = `
    <div style="display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;">
      <div style="text-align: left;">
        <div style="font-size: 20px; font-weight: bold; color: #2c3e3a; text-transform: uppercase;">${esc(allData.settings.businessName || 'Your Business Name')}</div>
        <div style="font-size: 11px; color: #666; margin-top: 4px;">
          ${esc(allData.settings.businessAddress || 'Your Business Address')}<br>
          Ph: ${esc(allData.settings.businessPhone || 'Your Phone')} | ${esc(allData.settings.businessEmail || 'Your Email')}
          ${allData.settings.gstNumber ? `<br>GST No: ${esc(allData.settings.gstNumber)}` : ''}
          ${isMedical() && allData.settings.drugLicenseNo ? `<br>D.L. No: ${esc(allData.settings.drugLicenseNo)}` : ''}
        </div>
        <div style="margin-top: 10px; font-size: 14px; font-weight: bold; color: #3bb89e;">${saleData.taxInclusive ? 'TAX INVOICE' : 'INVOICE'}</div>
      </div>
      ${allData.settings.logo ? `
      <div style="text-align: right;">
        <img src="${esc(allData.settings.logo)}" style="max-width: 100px; max-height: 100px; object-fit: contain;">
      </div>
      ` : ''}
    </div>
    
    <div style="border-top: 1px solid #eee; border-bottom: 1px solid #eee; padding: 12px 0; margin: 15px 0; font-size: 11px; display: flex; justify-content: space-between; background: #fcfdfd;">
      <div>
        <div style="color: #888; text-transform: uppercase; font-size: 9px; margin-bottom: 2px;">Bill To</div>
        <div style="font-size: 13px; font-weight: bold; color: #333;">${esc(customerName)}</div>
        ${customer?.phone ? `<div>Ph: ${esc(customer.phone)}</div>` : ''}
        ${customer?.city ? `<div>City: ${esc(customer.city)}</div>` : ''}
        ${customer?.gstin ? `<div>GSTIN: ${esc(customer.gstin)}</div>` : ''}
        ${saleData.patientName ? `<div>Patient: ${esc(saleData.patientName)}</div>` : ''}
        ${saleData.doctorName ? `<div>Doctor: ${esc(saleData.doctorName)}</div>` : ''}
      </div>
      <div style="text-align: right;">
        <div>Invoice No: <strong>${esc(invoiceNo)}</strong></div>
        <div>Date: <strong>${today}</strong></div>
        <div>Due Date: <strong>${esc(saleData.dueDate || '-')}</strong></div>
      </div>
    </div>
    
    <table style="width: 100%; border-collapse: collapse; margin: 15px 0; font-size: 11px;">
      <thead>
        <tr style="background: #f5f7f6; border-bottom: 2px solid #3bb89e;">
          <th style="padding: 10px; text-align: left;">Item Description</th>
          <th style="padding: 10px; text-align: center;">Qty</th>
          <th style="padding: 10px; text-align: right;">Rate</th>
          <th style="padding: 10px; text-align: right;">Amount</th>
        </tr>
      </thead>
      <tbody>
        ${itemsHtml}
      </tbody>
    </table>
    
    <div style="display: flex; justify-content: flex-end; margin-top: 20px;">
      <div style="width: 250px; font-size: 11px;">
        <div style="display: flex; justify-content: space-between; margin-bottom: 5px;">
          <span>Subtotal:</span>
          <span>${esc(currency)}${subtotal.toFixed(2)}</span>
        </div>
        ${discountPercent > 0 ? `
        <div style="display: flex; justify-content: space-between; margin-bottom: 5px; color: #e74c3c;">
          <span>Discount (${Number(discountPercent).toFixed(2)}%):</span>
          <span>-${esc(currency)}${discountClamped.toFixed(2)}</span>
        </div>
        ` : ''}
        ${taxAmount > 0 ? `
        <div style="display: flex; justify-content: space-between; margin-bottom: 5px; color: #2d8c74;">
          <span>${esc(allData.settings?.taxName || 'Tax')} (${Number(taxRate).toFixed(2)}%):</span>
          <span>${esc(currency)}${taxAmount.toFixed(2)}</span>
        </div>
        ` : ''}
        <div style="display: flex; justify-content: space-between; border-top: 1px solid #eee; padding-top: 8px; font-weight: bold; font-size: 14px; color: #2c3e3a; margin-bottom: 10px;">
          <span>Total Amount:</span>
          <span>${esc(currency)}${total.toFixed(2)}</span>
        </div>
        
        ${returnedAmount > 0 ? `
        <div style="display: flex; justify-content: space-between; margin-bottom: 10px; color: #c0392b;">
          <span>Returned:</span>
          <span>-${esc(currency)}${returnedAmount.toFixed(2)}</span>
        </div>
        ` : ''}
        <div style="background: #f0faf7; padding: 10px; border-radius: 6px;">
          <div style="display: flex; justify-content: space-between; color: #27ae60; font-weight: 700; margin-bottom: 5px;">
            <span>Amount Paid:</span>
            <span>${esc(currency)}${paidAmount.toFixed(2)}</span>
          </div>
          ${balance > 0 ? `
          <div style="display: flex; justify-content: space-between; color: #e74c3c; font-weight: 800; border-top: 1px solid rgba(0,0,0,0.05); padding-top: 5px;">
            <span>Balance Due:</span>
            <span>${esc(currency)}${balance.toFixed(2)}</span>
          </div>
          ` : ''}
        </div>
      </div>
    </div>
    
    ${gstTable(saleData)}
    ${savedLine(items)}

    <div style="margin-top: 30px; font-size: 10px; color: #666; border-top: 1px solid #eee; padding-top: 15px;">
      <div style="font-weight: bold; margin-bottom: 5px; color: #333;">Notes & Terms:</div>
      <div style="line-height: 1.4;">${esc(saleData.notes || 'Thank you for choosing ' + (allData.settings.businessName || 'our business') + ',visit again!')}</div>
    </div>
    
    <div style="text-align: center; margin-top: 40px; padding-top: 15px; border-top: 1px dashed #ddd; font-size: 10px; color: #aaa;">
      <div style="font-weight: bold; color: #888;">This is a computer generated invoice.</div>
    </div>
  `;
  
  window.currentInvoiceData = { 
    ...saleData, 
    invoiceNo, 
    today, 
    subtotal, 
    discountAmount: discountClamped, 
    discountPercent,
    taxRate,
    taxAmount,
    total, 
    paidAmount, 
    balance 
  };
  
  // Hide Save button if it's an existing invoice (has an ID from the backend)
  const saveBtn = document.getElementById('saveInvoiceBtn');
  if (saveBtn) {
    saveBtn.style.display = saleData.id ? 'none' : 'block';
  }
  
  openModal('invoicePreviewModal');
}

function printInvoice() {
  if (['58', '80'].includes(allData.settings.printSize)) {
    printReceipt(window.currentInvoiceData, allData.settings.printSize);
    return;
  }
  const content = document.getElementById('invoicePreviewContent');
  const printWindow = window.open('', '', 'height=400,width=800');
  printWindow.document.write('<html><head><title>Invoice</title><style>');
  printWindow.document.write('body { font-family: Courier New; font-size: 12px; margin: 20px; }');
  printWindow.document.write('table { width: 100%; border-collapse: collapse; }');
  printWindow.document.write('th, td { padding: 8px; }');
  printWindow.document.write('th { border-bottom: 1px solid #333; }');
  printWindow.document.write('</style></head><body>');
  printWindow.document.write(content.innerHTML);
  printWindow.document.write('</body></html>');
  printWindow.document.close();
  printWindow.print();
}

async function saveInvoiceFromPreview() {
  if (!window.currentInvoiceData) {
    showError('Invoice data not found');
    return;
  }

  try {
    const invoiceData = {
      invoiceNo: window.currentInvoiceData.invoiceNo,
      customerId: window.currentInvoiceData.customerId || null,
      items: window.currentInvoiceData.items,
      subtotal: window.currentInvoiceData.subtotal,
      discountPercent: window.currentInvoiceData.discountPercent || 0,
      taxPercent: window.currentInvoiceData.taxRate || 0,
      total: window.currentInvoiceData.total,
      status: 'Completed',
      paymentMethod: 'Cash',
      notes: window.currentInvoiceData.notes || 'POS Sale'
    };

    await apiFetch(`${API_URL}/invoices`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(invoiceData)
    });

    closeModal('invoicePreviewModal');
    await loadAllData();
    showMessage('✓ Invoice saved successfully');
  } catch (error) {
    showError(error.message || 'Error saving invoice');
    console.error(error);
  }
}

const INACTIVITY_LIMIT_MS = 5 * 60 * 1000; // 5 minutes
let inactivityTimeoutId = null;

function resetInactivityTimer() {
  if (inactivityTimeoutId) {
    clearTimeout(inactivityTimeoutId);
  }
  inactivityTimeoutId = setTimeout(() => {
    showError('Auto logout: No activity for 5 minutes');
    logout(true);
  }, INACTIVITY_LIMIT_MS);
}

function startInactivityMonitoring() {
  const events = ['mousemove', 'keydown', 'click', 'touchstart'];
  events.forEach(event => {
    document.addEventListener(event, resetInactivityTimer);
  });
  resetInactivityTimer();
}

function stopInactivityMonitoring() {
  if (inactivityTimeoutId) {
    clearTimeout(inactivityTimeoutId);
    inactivityTimeoutId = null;
  }
  const events = ['mousemove', 'keydown', 'click', 'touchstart'];
  events.forEach(event => {
    document.removeEventListener(event, resetInactivityTimer);
  });
}

window.addEventListener('load', async () => {
  await init();
});

window.addEventListener('popstate', () => {
  switchPage(getCurrentRoutePage(), { updateUrl: false });
});

// Auto-sliding sidebar
const sidebar = document.getElementById('sidebar');
let timeoutId = null;

if (sidebar) {
  sidebar.addEventListener('mouseenter', () => {
      if (window.innerWidth > 768) {
          timeoutId = setTimeout(() => {
              sidebar.classList.remove('collapsed');
          }, 200);
      }
  });

  sidebar.addEventListener('mouseleave', () => {
      if (window.innerWidth > 768) {
          clearTimeout(timeoutId);
          timeoutId = setTimeout(() => {
              sidebar.classList.add('collapsed');
          }, 300);
      }
  });
}
