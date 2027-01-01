const state = {overview:null, overviewProducts:[], overviewPage:1,
  overviewMeta:{page:1,page_size:5,total:0,total_pages:1}, products:[], inventoryPage:1,
  inventoryMeta:{page:1,page_size:10,total:0,total_pages:1},
  alerts:[], runs:[], runsPage:1, runsMeta:{page:1,page_size:10,total:0,total_pages:1},
  requests:[], requestsPage:1, requestsMeta:{page:1,page_size:10,total:0,total_pages:1},
  stockHistory:[], historyProductId:null, historyPage:1,
  historyMeta:{page:1,page_size:5,total:0,total_pages:1},
  qris:{configured:false}, selectedRequestId:null, selectedRequest:null, transactionNotice:'',
  suppliers:[], telegramSessions:[]};
const $ = (id) => document.getElementById(id);
const deliveryDrafts = new Map();
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date = (value) => value ? new Intl.DateTimeFormat('id-ID', {timeZone:'Asia/Jakarta', dateStyle:'medium', timeStyle:'short'}).format(new Date(value)) + ' WIB' : '—';
const fullDate = (value) => value ? new Intl.DateTimeFormat('id-ID', {timeZone:'Asia/Jakarta', day:'numeric', month:'long', year:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'}).format(new Date(value)) + ' WIB' : '—';
const num = (value) => new Intl.NumberFormat('id-ID').format(value ?? 0);
const money = (value) => value == null ? '—' : 'Rp' + num(value);
const badge = (label, kind) => `<span class="tag ${kind}">${esc(label)}</span>`;

async function api(path, options={}) {
  const response = await fetch(path, {cache:'no-store', headers:{'Content-Type':'application/json','X-StockHub-Request':'1'}, ...options});
  if (!response.ok) {
    let body={}; try {body=await response.json()} catch {}
    const failure=new Error(typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`);
    failure.status=response.status;
    throw failure;
  }
  return response.status===204 ? null : response.json();
}
function error(message='') { $('error').textContent=message; $('error').classList.toggle('hidden', !message); }
function askAction({badge='Konfirmasi',title,message,confirmLabel='Lanjutkan',tone='primary',fieldLabel='',fieldValue='',multiline=false,maxLength=500,minLength=1}) {
  return new Promise(resolve=>{
    const dialog=$('action-dialog');
    const field=fieldLabel?(multiline?$('action-dialog-textarea'):$('action-dialog-input')):null;
    dialog.dataset.tone=tone;
    dialog.returnValue='';
    $('action-dialog-badge').textContent=badge;
    $('action-dialog-title').textContent=title;
    $('action-dialog-message').textContent=message;
    $('action-dialog-confirm').textContent=confirmLabel;
    $('action-dialog-field').classList.toggle('hidden',!field);
    $('action-dialog-input').classList.toggle('hidden',field!==$('action-dialog-input'));
    $('action-dialog-textarea').classList.toggle('hidden',field!==$('action-dialog-textarea'));
    const validation=$('action-dialog-validation');
    validation.classList.add('hidden');
    if(field){
      $('action-dialog-field-label').textContent=fieldLabel;
      field.value=fieldValue;
      field.required=true;
      field.minLength=minLength;
      field.maxLength=maxLength;
      field.oninput=()=>validation.classList.add('hidden');
    }
    const close=()=>dialog.close('cancel');
    $('action-dialog-close').onclick=close;
    $('action-dialog-cancel').onclick=close;
    $('action-dialog-confirm').onclick=()=>{
      if(field){
        field.value=field.value.trim();
        if(field.value.length<minLength||field.value.length>maxLength){
          validation.textContent=`Isi ${minLength}–${maxLength} karakter.`;
          validation.classList.remove('hidden');
          field.focus();
          return;
        }
      }
      dialog.close('confirm');
    };
    dialog.addEventListener('close',()=>resolve(dialog.returnValue==='confirm'?{value:field?.value||''}:null),{once:true});
    dialog.showModal();
    (field||$('action-dialog-cancel')).focus();
  });
}
function table(headers, rows, empty) {
  if (!rows.length) return `<div class="empty-line">${esc(empty)}</div>`;
  return `<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
}
function stockTag(product) {
  if (product.freshness !== 'FRESH') return badge('Stale / unknown','warn');
  return product.availability === 'AVAILABLE' ? badge('Available','good') : product.availability === 'SOLD_OUT' ? badge('Sold out','bad') : badge('Unknown','warn');
}
function productRow(product, detail=false) {
  const description=product.description ? product.description.replace(/\s+/g,' ').slice(0,100) : 'Deskripsi belum terbaca';
  return `<tr><td><strong>${esc(product.source_name)}</strong><small>${esc(product.supplier)}</small><small>${esc(description)}</small></td><td>${product.last_stock == null ? '—' : num(product.last_stock)}</td><td>${money(product.last_cost_idr)}</td><td>${money(product.display_price_idr)}</td><td>${date(product.last_verified_at)}</td><td>${stockTag(product)}</td><td>${badge(product.approval_status, product.approval_status==='APPROVED'?'good':'neutral')}</td>${detail?`<td><button class="link-button" data-detail="${esc(product.id)}">Detail →</button></td>`:''}</tr>`;
}
function paginationHtml(meta, attribute, noun) {
  const {page,page_size,total,total_pages}=meta;
  const first=total ? (page-1)*page_size+1 : 0;
  const last=Math.min(page*page_size,total);
  const pages=[...new Set([1,page-1,page,page+1,total_pages])].filter(n=>n>=1&&n<=total_pages).sort((a,b)=>a-b);
  let lastPage=0;
  const pageButtons=pages.map(n=>{
    const gap=n-lastPage>1 ? '<span class="page-gap" aria-hidden="true">…</span>' : '';
    lastPage=n;
    return gap+`<button type="button" class="page-button ${n===page?'active':''}" data-${attribute}-page="${n}" aria-label="Halaman ${n}" ${n===page?'aria-current="page"':''}>${n}</button>`;
  }).join('');
  return `<span class="page-summary" role="status" aria-live="polite">Menampilkan ${first}–${last} dari ${total} ${esc(noun)}</span>`+
    (total_pages>1?`<div class="page-controls"><button type="button" class="page-button" data-${attribute}-page="${page-1}" aria-label="Halaman sebelumnya" ${page===1?'disabled':''}>‹</button>${pageButtons}<button type="button" class="page-button" data-${attribute}-page="${page+1}" aria-label="Halaman berikutnya" ${page===total_pages?'disabled':''}>›</button></div>`:'');
}
function renderOverviewProducts() {
  $('overview-table').innerHTML=table(['Produk','Stok tersedia','Harga supplier','Harga jual/unit','Terakhir valid','Status','Review'],
    state.overviewProducts.map(p=>productRow(p)), 'Belum ada produk. Buka Settings untuk menambah sumber.');
  $('overview-pagination').innerHTML=paginationHtml(state.overviewMeta,'overview','produk');
}
function renderInventory() {
  $('inventory-table').innerHTML=table(['Produk','Stok tersedia','Harga supplier','Harga jual/unit','Terakhir valid','Status','Review',''],
    state.products.map(p=>productRow(p,true)),'Tidak ada produk yang cocok.');
  $('inventory-pagination').innerHTML=paginationHtml(state.inventoryMeta,'inventory','produk');
}
function renderRuns() {
  $('runs-table').innerHTML=table(['Supplier','Mulai','Selesai','Dibaca','Status','Kode'],state.runs.map(r=>`<tr><td><strong>${esc(r.supplier)}</strong></td><td>${date(r.started_at)}</td><td>${date(r.ended_at)}</td><td>${num(r.parsed_count)}</td><td>${badge(r.status,r.status==='SUCCESS'?'good':'warn')}</td><td>${esc(r.error_code||'—')}</td></tr>`),'Belum ada riwayat.');
  $('runs-pagination').innerHTML=paginationHtml(state.runsMeta,'runs','run');
}
function renderStockHistory() {
  if(!$('stock-history-table'))return;
  $('stock-history-table').innerHTML=table(['Waktu','Stok supplier','IDR','USD','Status'],
    state.stockHistory.map(h=>`<tr><td>${date(h.observed_at)}</td><td>${h.quantity==null?'—':num(h.quantity)}</td><td>${money(h.price_idr)}</td><td>${h.price_usd==null?'—':'$'+esc(h.price_usd)}</td><td>${badge(h.availability,h.availability==='AVAILABLE'?'good':h.availability==='SOLD_OUT'?'bad':'warn')}</td></tr>`),
    'Belum ada riwayat.');
  $('history-pagination').innerHTML=paginationHtml(state.historyMeta,'history','snapshot');
}
function requestStatus(r) {
  if(r.fulfilled_at)return badge('Detail terkirim','good');
  const labels={QUOTED:'Menunggu QRIS',WAITING_PAYMENT:'Menunggu bayar',PAYMENT_REVIEW:'Menunggu proses',REJECTED:'Bukti ditolak',PAID:'Menunggu detail',CANCELLED:'Dibatalkan'};
  return badge(labels[r.status]||r.status,r.status==='REJECTED'?'bad':r.status==='PAYMENT_REVIEW'||r.status==='PAID'?'warn':'neutral');
}
function requestProof(r) {
  if(!r.proof_received_at)return '<p class="request-muted">Bukti pembayaran belum dikirim.</p>';
  if(!r.proof_media_type)return '<p class="request-muted">Bukti lama ada di Telegram admin. Pembeli dapat mengirim ulang agar tampil di sini.</p>';
  const url=`/v1/admin/purchase-requests/${esc(r.id)}/proof`;
  if(r.proof_media_type==='application/pdf')return `<a class="request-proof-open" href="${url}" target="_blank" rel="noopener">Buka PDF bukti ↗</a>`;
  return `<a class="request-proof-open" href="${url}" target="_blank" rel="noopener"><span class="request-proof-frame"><img src="${url}" alt="Bukti transfer #${esc(r.id.slice(0,8))}" loading="lazy"></span><span>Buka gambar ukuran penuh ↗</span></a>`;
}
function requestAction(r) {
  const cancel=`<div class="request-actions"><button class="button secondary" type="button" data-cancel-request="${esc(r.id)}">Batalkan pesanan & kembalikan stok</button></div>`;
  if(r.status==='REJECTED')return `<p class="request-muted">Ditolak ${date(r.rejected_at)}.<br>Alasan: ${esc(r.rejection_reason||'Bukti tidak sesuai')}. Menunggu pembeli mengirim ulang.</p>${cancel}`;
  if(r.status!=='PAYMENT_REVIEW'&&r.status!=='PAID')return r.status==='CANCELLED'?'<p class="request-muted">Pesanan dibatalkan.</p>':`<p class="request-muted">Menunggu bukti pembayaran.</p>${cancel}`;
  const events=r.delivery_events||[];
  const sent=events.length?`<div class="delivery-history"><strong>Log pengiriman</strong>${events.map(event=>`<details class="delivery-event"><summary>Versi ${event.revision||'lama'} · terkirim ke buyer ${esc(event.recipient_telegram_id)} pada ${fullDate(event.sent_at)} · pesan Telegram #${esc(event.telegram_message_id||'—')}</summary>${event.message?`<pre>${esc(event.message)}</pre>`:'<p class="request-muted">Isi pengiriman lama tidak tersimpan; tanggal dan ID pesan tetap tercatat.</p>'}</details>`).join('')}</div>`
    :r.fulfilled_at?`<p class="request-muted">Terkirim ke buyer ${esc(r.telegram_user_id)} pada ${fullDate(r.fulfilled_at)}. Isi pengiriman lama tidak tersimpan.</p>`:'';
  const current=r.fulfilled_at?`<div class="delivery-current"><strong>Kredensial terakhir yang dikirim</strong>${r.latest_credentials!=null?`<pre>${esc(r.latest_credentials)}</pre>`:'<p class="request-muted">Belum tersedia untuk pengiriman sebelum fitur riwayat ini aktif.</p>'}</div>`:'';
  const draft=deliveryDrafts.has(r.id)?deliveryDrafts.get(r.id):(r.latest_credentials||'');
  return `${current}${sent}<form data-fulfill="${esc(r.id)}" class="request-fulfill-form">
    <label>${r.fulfilled_at?'Edit kredensial dan kirim koreksi':'Deskripsi dan kredensial untuk '+num(r.quantity)+' unit'}<textarea class="input" name="credentials" rows="7" maxlength="3000" required autocomplete="off" spellcheck="false" placeholder="Tulis panduan penggunaan dan seluruh detail akses untuk setiap unit">${esc(draft)}</textarea></label>
    <div class="request-actions"><button class="button" type="submit">${r.fulfilled_at?'Kirim koreksi ke pembeli':r.status==='PAYMENT_REVIEW'?'ACC & kirim ke pembeli':'Kirim kredensial'}</button>${r.status==='PAYMENT_REVIEW'&&!r.fulfilled_at?`<button class="button reject-button" type="button" data-reject="${esc(r.id)}">Tolak bukti</button>`:''}</div>
    <small>${r.fulfilled_at?'Koreksi akan dikirim sebagai pesan baru dan versi sebelumnya tetap ada di log.':'ACC hanya setelah dana '+money(r.total_idr)+' masuk.'} Isi kolom dikirim ke buyer ${esc(r.telegram_user_id)}.</small>
  </form>`;
}
function renderTransactions() {
  $('qris-status').innerHTML=state.qris.configured?
    `<div class="qr-box"><img src="/v1/admin/qris/image?updated=${encodeURIComponent(state.qris.uploaded_at)}" alt="QRIS pembayaran aktif"></div><p>QRIS aktif sejak ${date(state.qris.uploaded_at)}.</p>`:
    'QRIS belum diunggah. Tombol bayar belum tampil untuk pembeli.';
  $('transaction-notice').textContent=state.transactionNotice;
  $('transaction-notice').classList.toggle('hidden',!state.transactionNotice);
  $('requests-table').innerHTML=state.requests.length?`<div class="transaction-list">${state.requests.map(r=>`
    <article class="transaction-row"><h4>${esc(r.product_name)}</h4><div class="transaction-row-actions">${requestStatus(r)}<button class="button secondary" type="button" data-transaction-detail="${esc(r.id)}">Lihat detail</button></div></article>`).join('')}</div>`:'<div class="empty-line">Belum ada transaksi.</div>';
  $('requests-pagination').innerHTML=paginationHtml(state.requestsMeta,'requests','transaksi');
}
function renderTransactionDetail() {
  const r=state.selectedRequest;
  if(!r){$('transaction-detail-content').innerHTML='<div class="empty-line">Memuat detail transaksi...</div>';return}
  $('transaction-detail-content').innerHTML=`<article class="request-card transaction-detail-card">
    <div class="request-card-head"><div><small>${date(r.created_at)} · #${esc(r.id.slice(0,8))}</small><h4>${esc(r.product_name)}</h4></div>${requestStatus(r)}</div>
    <div class="request-facts"><div><span>Buyer ID</span><strong>${esc(r.telegram_user_id)}</strong></div><div><span>Jumlah</span><strong>${num(r.quantity)} unit</strong></div><div><span>Harga/unit</span><strong>${money(r.unit_price_idr)}</strong></div><div><span>Total</span><strong>${money(r.total_idr)}</strong></div></div>
    <div class="request-description"><strong>Deskripsi produk yang dibeli</strong><p>${esc(r.product_description||'Deskripsi belum tersedia')}</p></div>
    <div class="request-workflow"><section class="request-proof"><h5>Bukti pembayaran</h5><small>${date(r.proof_received_at)}</small>${requestProof(r)}</section><section class="request-review"><h5>Verifikasi & pengiriman</h5>${requestAction(r)}</section></div><p class="request-feedback hidden" role="alert"></p>
  </article>`;
}
function render() {
  const o=state.overview;
  $('mode-pill').textContent='● System Online Secure';
  $('checkout-status').textContent='Online Secure';
  $('mode-pill').classList.remove('offline');
  $('system-status').classList.remove('offline');
  $('metric-stock').textContent=num(o.known_fresh_stock);
  $('metric-available').textContent=num(o.available_variants);
  $('metric-soldout').textContent=num(o.sold_out_variants);
  $('metric-stale').textContent=num(o.stale_or_unknown);
  $('sync-summary').innerHTML=o.last_run?`<div class="value-line"><div><strong>${esc(o.last_run.status)}</strong><small>${date(o.last_run.started_at)}</small></div>${badge(o.last_run.status, o.last_run.status==='SUCCESS'?'good':'warn')}</div>`:'Belum ada pembacaan stok dari supplier.';
  $('alert-summary').innerHTML=state.alerts.length?`<div class="value-line"><div><strong>${esc(state.alerts[0].source_name)}</strong><small>${date(state.alerts[0].created_at)}</small></div>${badge(`0 → ${state.alerts[0].new_qty}`,'good')}</div>`:'Belum ada alert restock.';
  renderOverviewProducts();
  renderInventory();
  $('alerts-table').innerHTML=table(['Produk','Supplier','Perubahan','Waktu','Status'],state.alerts.map(a=>`<tr><td><strong>${esc(a.source_name)}</strong></td><td>${esc(a.supplier)}</td><td>${badge(`${a.old_qty} → ${a.new_qty}`,'good')}</td><td>${date(a.created_at)}</td><td>${badge(a.delivery_state,'neutral')}</td></tr>`),'Belum ada restock terverifikasi.');
  renderRuns();
  renderTransactions();
  if(state.selectedRequestId)renderTransactionDetail();
  $('supplier-select').innerHTML='<option value="">Pilih supplier</option>'+state.suppliers.filter(s=>s.permission_confirmed).map(s=>`<option value="${esc(s.id)}">${esc(s.display_name)}</option>`).join('');
  $('supplier-list').innerHTML=table(['Supplier','Peer ID','Izin','Sumber','Aksi'],state.suppliers.map(s=>`<tr><td><strong>${esc(s.display_name)}</strong></td><td>${esc(s.telegram_peer_id)}</td><td>${badge(s.permission_confirmed?'Dikonfirmasi':'Belum',s.permission_confirmed?'good':'warn')}</td><td>${badge(s.enabled?'Aktif':'Nonaktif',s.enabled?'good':'neutral')}</td><td>${s.permission_confirmed?`<button class="link-button" data-supplier-toggle="${esc(s.id)}">${s.enabled?'Nonaktifkan':'Aktifkan'}</button>`:'—'}</td></tr>`),'Belum ada supplier.');
  renderTelegram();
}
function renderTelegram() {
  const items=state.telegramSessions;
  const pending=items.find(s=>s.status!=='connected');
  $('telegram-pair-hint').textContent=pending ? `Status: ${pending.status}` : 'Belum ada QR aktif.';
  let content='<div class="empty-line">Buat QR untuk menghubungkan akun.</div>';
  if (pending) {
    const id=esc(pending.id);
    if (pending.status==='scanning') content=`<div class="qr-box"><img src="${pending.qr_image}" alt="QR login Telegram sementara"></div><p class="telegram-help">Scan QR ini dengan Telegram pada ponsel Anda. QR diperbarui otomatis bila kedaluwarsa.</p>`;
    if (pending.status==='password_required') content=`<form id="telegram-password-form" class="form" data-id="${id}"><label>Password verifikasi dua langkah Telegram<input class="input" name="password" type="password" autocomplete="off" required></label><button class="button" type="submit">Verifikasi 2FA</button></form>`;
    if (pending.status==='awaiting_confirmation') content=`<p class="telegram-help">Akun terdeteksi: @${esc(pending.username||'(tanpa username)')} · ID ${esc(pending.owner_id)}. Cocokkan ID akun sebelum menyimpan sesi.</p><form id="telegram-confirm-form" class="form" data-id="${id}"><label>Ketik ulang ID akun<input class="input" name="owner_id" inputmode="numeric" required pattern="[0-9]+"></label><button class="button" type="submit">Konfirmasi dan simpan</button></form>`;
    if (['expired','failed','owner_mismatch','cancelled'].includes(pending.status)) content=`<p class="telegram-help">Pairing berhenti. Batalkan lalu buat QR baru.</p>`;
    content+=`<button class="button secondary telegram-cancel" data-telegram-cancel="${id}">Batalkan pairing</button>`;
  }
  $('telegram-pair').innerHTML=content;
  const saved=items.filter(s=>s.status==='connected');
  $('telegram-list').innerHTML=table(['Sesi','Akun','Status','Dibuat','Aksi'],saved.map(s=>`<tr><td><strong>${esc(s.label)}</strong><small>ID ${esc(s.id)}</small></td><td>@${esc(s.username||'(tanpa username)')}<small>${esc(s.owner_id)}</small></td><td>${badge(s.active?'Aktif':'Nonaktif',s.active?'good':'neutral')}</td><td>${date(s.created_at)}</td><td><div class="session-actions"><button class="link-button" data-telegram-rename="${esc(s.id)}">Ubah nama</button><button class="link-button" data-telegram-active="${esc(s.id)}" data-value="${s.active?'false':'true'}">${s.active?'Nonaktifkan':'Jadikan aktif'}</button>${s.active?`<button class="link-button" data-telegram-check="${esc(s.id)}">Uji read-only</button>`:''}<button class="link-button danger-link" data-telegram-delete="${esc(s.id)}">Hapus</button></div></td></tr>`),'Belum ada sesi tersimpan.');
}
async function refreshTelegram() {
  state.telegramSessions=await api('/v1/admin/telegram/sessions');
  renderTelegram();
}
let inventoryRequest=0;
let overviewRequest=0;
let runsRequest=0;
let requestsRequest=0;
let historyRequest=0;
let detailRequest=0;
let transactionDetailRequest=0;
async function loadOverviewProducts(renderAfter=true) {
  const requestId=++overviewRequest;
  const result=await api(`/v1/admin/products?page=${state.overviewPage}&page_size=5`);
  if(requestId!==overviewRequest)return;
  state.overviewProducts=result.items;
  state.overviewPage=result.page;
  state.overviewMeta=result;
  if(renderAfter)renderOverviewProducts();
}
async function loadInventory(renderAfter=true) {
  const requestId=++inventoryRequest;
  const query=$('search').value.trim();
  const result=await api(`/v1/admin/products?page=${state.inventoryPage}&page_size=10&q=${encodeURIComponent(query)}`);
  if(requestId!==inventoryRequest)return;
  state.products=result.items;
  state.inventoryPage=result.page;
  state.inventoryMeta=result;
  if(renderAfter){renderInventory();updateOpenProductDetail()}
}
async function loadRuns(renderAfter=true) {
  const requestId=++runsRequest;
  const result=await api(`/v1/admin/sync/runs?page=${state.runsPage}&page_size=10`);
  if(requestId!==runsRequest)return;
  state.runs=result.items;
  state.runsPage=result.page;
  state.runsMeta=result;
  if(renderAfter)renderRuns();
}
async function loadRequests(renderAfter=true) {
  const requestId=++requestsRequest;
  const result=await api(`/v1/admin/purchase-requests?page=${state.requestsPage}&page_size=10`);
  if(requestId!==requestsRequest)return;
  state.requests=result.items;state.requestsPage=result.page;state.requestsMeta=result;
  if(renderAfter)renderTransactions();
}
async function loadTransactionDetail(id) {
  const requestId=++transactionDetailRequest;
  let result;
  try {result=await api(`/v1/admin/purchase-requests/${encodeURIComponent(id)}`)}
  catch(e){
    if(e.status===404&&requestId===transactionDetailRequest&&state.selectedRequestId===id){
      returnToTransactions('Pesanan kedaluwarsa sudah dihapus dari riwayat.');
      return;
    }
    throw e;
  }
  if(requestId!==transactionDetailRequest||state.selectedRequestId!==id)return;
  state.selectedRequest=result;
  renderTransactionDetail();
}
async function loadStockHistory(renderAfter=true) {
  const requestId=++historyRequest;
  const productId=state.historyProductId;
  if(!productId)return;
  const result=await api(`/v1/admin/products/${productId}/history?page=${state.historyPage}&page_size=5`);
  if(requestId!==historyRequest||productId!==state.historyProductId)return;
  state.stockHistory=result.items;
  state.historyPage=result.page;
  state.historyMeta=result;
  if(renderAfter)renderStockHistory();
}
async function refresh() {
  error();
  try {
    [state.overview,state.alerts,state.suppliers,state.qris] = await Promise.all([
      api('/v1/admin/overview'),api('/v1/admin/alerts'),api('/v1/admin/suppliers'),api('/v1/admin/qris'),
      loadOverviewProducts(false),loadInventory(false),loadRuns(false),
      loadRequests(false)]);
    render();
    updateOpenProductDetail();
    if(state.selectedRequestId)await loadTransactionDetail(state.selectedRequestId);
    await refreshTelegram();
    lastRefreshAt=Date.now();
  } catch(e) {
    error('Gagal memuat data: '+e.message);
    $('mode-pill').textContent='● System Offline';
    $('checkout-status').textContent='Offline';
    $('mode-pill').classList.add('offline');
    $('system-status').classList.add('offline');
  }
}
let lastRefreshAt=0;
function updateOpenProductDetail() {
  const panel=$('product-detail');
  if(panel.classList.contains('hidden') || !panel.dataset.productId)return;
  const product=state.products.find(item=>item.id===panel.dataset.productId);
  if(!product)return;
  $('detail-stock').textContent=product.availability==='AVAILABLE' ? num(product.last_stock) : product.availability==='SOLD_OUT' ? 'Sold Out' : 'Belum terverifikasi';
  $('detail-cost').textContent=money(product.last_cost_idr);
  $('detail-sale').textContent=money(product.display_price_idr);
  $('detail-description').textContent=product.description||'Belum tersedia dari detail supplier.';
  $('detail-description-date').textContent='Terakhir dibaca: '+date(product.description_verified_at);
}
function show(view, path=`#${view}`, push=false, writeHistory=true) {
  if(view!=='transaction-detail'){
    state.selectedRequestId=null;
    state.selectedRequest=null;
    transactionDetailRequest++;
  }
  document.querySelectorAll('.view').forEach(el=>el.classList.toggle('hidden',el.id!==view));
  document.querySelectorAll('.nav').forEach(el=>el.classList.toggle('active',el.dataset.view===(view==='transaction-detail'?'transactions':view)));
  $('page-title').textContent=({overview:'Overview',inventory:'Inventory',alerts:'Alerts',sync:'Sync history',transactions:'Riwayat transaksi','transaction-detail':'Detail transaksi',telegram:'Telegram sessions',settings:'Settings'})[view];
  if(writeHistory)history[push?'pushState':'replaceState'](null,'',path);
}
function openTransactionDetail(id, push=true, writeHistory=true) {
  state.transactionNotice='';
  state.selectedRequestId=id;
  state.selectedRequest=state.requests.find(r=>r.id===id)||null;
  renderTransactionDetail();
  show('transaction-detail',`#transaction-detail/${id}`,push,writeHistory);
  window.scrollTo(0,0);
  loadTransactionDetail(id).catch(e=>{
    if(state.selectedRequestId===id){
      $('transaction-detail-content').innerHTML=`<div class="error" role="alert">Gagal memuat detail transaksi: ${esc(e.message)}</div>`;
    }
  });
}
function returnToTransactions(notice='') {
  if(notice)state.transactionNotice=notice;
  show('transactions');
  renderTransactions();
  window.scrollTo(0,0);
}
function routeFromHash() {
  const match=location.hash.match(/^#transaction-detail\/([0-9a-fA-F-]{36})$/);
  if(match){openTransactionDetail(match[1],false,false);return}
  const view=location.hash.slice(1);
  show(['overview','inventory','alerts','sync','transactions','telegram','settings'].includes(view)?view:'overview',location.hash,false,false);
}
window.addEventListener('popstate',routeFromHash);
const sidebarToggle=$('sidebar-toggle');
function setSidebarVisible(visible, persist=true) {
  $('sidebar').classList.toggle('collapsed',!visible);
  sidebarToggle.setAttribute('aria-expanded',String(visible));
  sidebarToggle.setAttribute('aria-label',visible?'Ciutkan sidebar':'Perluas sidebar');
  sidebarToggle.title=visible?'Ciutkan sidebar':'Perluas sidebar';
  if(persist) try {localStorage.setItem('stockhub:sidebar-visible',String(visible))} catch {}
}
let savedSidebar=null;
try {savedSidebar=localStorage.getItem('stockhub:sidebar-visible')} catch {}
setSidebarVisible(savedSidebar!=='false',false);
sidebarToggle.addEventListener('click',()=>setSidebarVisible($('sidebar').classList.contains('collapsed')));
document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>{
  show(button.dataset.view);
  if(matchMedia('(max-width:760px)').matches){setSidebarVisible(false);sidebarToggle.focus()}
}));
document.querySelectorAll('[data-go]').forEach(button=>button.addEventListener('click',()=>show(button.dataset.go)));
document.addEventListener('click',event=>{
  const detail=event.target.closest('[data-transaction-detail]');
  if(detail){openTransactionDetail(detail.dataset.transactionDetail);return}
  if(event.target.closest('[data-transaction-back]'))returnToTransactions();
});
$('refresh').addEventListener('click',refresh);
$('qris-upload-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const file=$('qris-file').files[0];
  if(!file)return;
  if(!['image/png','image/jpeg'].includes(file.type)||file.size>1000000){error('Pilih PNG/JPG maksimal 1 MB.');return}
  const bytes=new Uint8Array(await file.arrayBuffer());
  let binary='';
  for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.slice(i,i+32768));
  try {
    state.qris=await api('/v1/admin/qris',{method:'POST',body:JSON.stringify({media_type:file.type,image_base64:btoa(binary)})});
    event.target.reset();renderTransactions();error('');
  } catch(e){error(e.message)}
});
document.addEventListener('input',event=>{
  if(event.target.matches('form[data-fulfill] textarea')){
    const form=event.target.closest('form');
    deliveryDrafts.set(form.dataset.fulfill,event.target.value);
  }
});
async function finishTransaction(id, updates, notice) {
  state.requests=state.requests.map(r=>r.id===id?{...r,...updates}:r);
  try {await loadRequests(false);error('')}
  catch(e){error('Transaksi berhasil diproses, tetapi daftar gagal diperbarui: '+e.message)}
  returnToTransactions(notice);
}
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-cancel-request]');
  if(!button)return;
  const item=state.selectedRequest?.id===button.dataset.cancelRequest?state.selectedRequest:null;
  if(!item)return;
  const decision=await askAction({badge:'Stok pesanan',title:'Batalkan pesanan?',
    message:`Pastikan pembeli ${item.telegram_user_id} belum membayar. Pesanan #${item.id.slice(0,8)} dibatalkan dan sisa stok yang dipesan dikembalikan.`,
    confirmLabel:'Ya, batalkan pesanan',tone:'danger'});
  if(!decision)return;
  button.disabled=true;
  try{
    await api(`/v1/admin/purchase-requests/${item.id}/cancel`,{method:'POST'});
    await Promise.all([loadTransactionDetail(item.id),loadRequests(false),loadInventory(false),loadOverviewProducts(false)]);
    const feedback=$('transaction-detail-content').querySelector('.request-feedback');
    feedback.textContent='Pesanan dibatalkan dan stok tersedia diperbarui.';
    feedback.classList.remove('hidden');
  }catch(e){
    const feedback=button.closest('.request-card').querySelector('.request-feedback');
    feedback.textContent=e.message;feedback.classList.remove('hidden');button.disabled=false;
  }
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-reject]');
  if(!button)return;
  const item=state.selectedRequest?.id===button.dataset.reject?state.selectedRequest:null;
  if(!item)return;
  const decision=await askAction({badge:'Verifikasi pembayaran',title:'Tolak bukti transfer?',
    message:`Pesanan #${item.id.slice(0,8)} senilai ${money(item.total_idr)} akan ditolak. Alasan berikut dikirim ke pembeli ${item.telegram_user_id}.`,
    confirmLabel:'Tolak & beri tahu pembeli',tone:'danger',fieldLabel:'Alasan penolakan',
    fieldValue:'Bukti pembayaran tidak sesuai. Mohon kirim ulang bukti transfer yang benar.',multiline:true,maxLength:500});
  if(!decision)return;
  const reason=decision.value;
  button.disabled=true;
  try{
    await api(`/v1/admin/purchase-requests/${item.id}/reject`,{method:'POST',body:JSON.stringify({reason})});
    deliveryDrafts.delete(item.id);
    await finishTransaction(item.id,{status:'REJECTED',rejection_reason:reason,rejected_at:new Date().toISOString()},
      `Bukti untuk ${item.product_name} ditolak. Pembeli telah diberi tahu.`);
  }catch(e){
    const feedback=button.closest('.request-card').querySelector('.request-feedback');
    feedback.textContent=e.message;feedback.classList.remove('hidden');button.disabled=false;
  }
});
document.addEventListener('submit',async event=>{
  const form=event.target.closest('[data-fulfill]');
  if(!form)return;
  event.preventDefault();
  const item=state.selectedRequest?.id===form.dataset.fulfill?state.selectedRequest:null;
  if(!item)return;
  const data=new FormData(form);
  const credentials=data.get('credentials').trim();
  if(!credentials){error('Isi detail atau kredensial produk terlebih dahulu.');return}
  const correction=Boolean(item.fulfilled_at);
  const decision=await askAction({badge:correction?'Koreksi pengiriman':'Verifikasi pembayaran',title:correction?'Kirim koreksi ke pembeli?':'ACC & kirim ke pembeli?',
    message:correction?`Kredensial versi baru akan dikirim ke buyer ${item.telegram_user_id}. Versi sebelumnya tetap ada di log.`:`Pastikan dana ${money(item.total_idr)} sudah masuk. Deskripsi dan kredensial untuk ${item.quantity} unit ${item.product_name} akan dikirim ke pembeli ${item.telegram_user_id}.`,
    confirmLabel:correction?'Ya, kirim koreksi':'Ya, ACC & kirim'});
  if(!decision)return;
  const button=form.querySelector('button[type="submit"]');
  button.disabled=true;
  try {
    await api(`/v1/admin/purchase-requests/${item.id}/${correction?'correct-delivery':'approve-and-deliver'}`,{method:'POST',body:JSON.stringify({credentials})});
  } catch(e){
    const feedback=form.closest('.request-card').querySelector('.request-feedback');
    feedback.textContent=e.message;feedback.classList.remove('hidden');button.disabled=false;
    return;
  }
  deliveryDrafts.delete(item.id);
  try {
    await Promise.all([loadTransactionDetail(item.id),loadRequests(false)]);
    const feedback=$('transaction-detail-content').querySelector('.request-feedback');
    feedback.textContent=correction?'Koreksi terkirim dan dicatat dalam log.':'Pembayaran di-ACC; kredensial terkirim dan dicatat dalam log.';
    feedback.classList.remove('hidden');
  }catch(e){error('Pesan terkirim, tetapi detail gagal diperbarui. Segarkan halaman; jangan kirim ulang. '+e.message)}
});
let searchTimer;
$('search').addEventListener('input',()=>{
  inventoryRequest++;
  state.inventoryPage=1;
  $('product-detail').classList.add('hidden');
  clearTimeout(searchTimer);
  searchTimer=setTimeout(()=>loadInventory().catch(e=>error('Gagal mencari produk: '+e.message)),300);
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-inventory-page], [data-overview-page], [data-runs-page], [data-requests-page], [data-history-page]');
  if(!button||button.disabled)return;
  const view=['overview','runs','requests','history'].find(name=>button.hasAttribute(`data-${name}-page`))||'inventory';
  const config={overview:{pageKey:'overviewPage',load:loadOverviewProducts,render:renderOverviewProducts},
    inventory:{pageKey:'inventoryPage',load:loadInventory,render:renderInventory},
    runs:{pageKey:'runsPage',load:loadRuns,render:renderRuns},
    requests:{pageKey:'requestsPage',load:loadRequests,render:renderTransactions},
    history:{pageKey:'historyPage',load:loadStockHistory,render:renderStockHistory}}[view];
  const page=Number(button.getAttribute(`data-${view}-page`));
  if(!Number.isSafeInteger(page)||page<1||page===state[config.pageKey])return;
  const previousPage=state[config.pageKey];
  state[config.pageKey]=page;
  if(view==='inventory')$('product-detail').classList.add('hidden');
  try {
    await config.load();
    $(`${view}-pagination`).querySelector('[aria-current="page"]')?.focus();
  } catch(e) {
    state[config.pageKey]=previousPage;
    config.render();
    error('Gagal memuat halaman: '+e.message);
  }
});
$('supplier-form').addEventListener('submit',async event=>{
  event.preventDefault();const f=new FormData(event.target);
  try {await api('/v1/admin/suppliers',{method:'POST',body:JSON.stringify({display_name:f.get('display_name'),telegram_peer_id:Number(f.get('telegram_peer_id')),permission_confirmed:f.has('permission_confirmed')})});event.target.reset();await refresh();error('');}
  catch(e){error(e.message)}
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-supplier-toggle]');
  if(!button)return;
  const supplier=state.suppliers.find(item=>item.id===button.dataset.supplierToggle);
  if(!supplier)return;
  button.disabled=true;
  try {await api(`/v1/admin/suppliers/${supplier.id}`,{method:'PATCH',body:JSON.stringify({permission_confirmed:supplier.permission_confirmed,enabled:!supplier.enabled})});await refresh();error('')}
  catch(e){error(e.message);button.disabled=false}
});
$('import-form').addEventListener('submit',async event=>{
  event.preventDefault();const f=new FormData(event.target);
  try {await api('/v1/admin/import',{method:'POST',body:JSON.stringify({supplier_id:f.get('supplier_id'),observations:[{source_key:f.get('source_key'),source_name:f.get('source_name'),detail_text:f.get('detail_text')}]})});event.target.reset();await refresh();show('inventory')}
  catch(e){error(e.message)}
});
$('telegram-create-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.target;
  try {await api('/v1/admin/telegram/sessions',{method:'POST',body:JSON.stringify({label:new FormData(form).get('label')})});form.reset();await refreshTelegram();error('');}
  catch(e){error(e.message)}
});
document.addEventListener('submit',async event=>{
  const form=event.target;
  if (!['telegram-password-form','telegram-confirm-form'].includes(form.id)) return;
  event.preventDefault();
  const id=form.dataset.id;
  const data=new FormData(form);
  try {
    if(form.id==='telegram-password-form') await api(`/v1/admin/telegram/sessions/${id}/password`,{method:'POST',body:JSON.stringify({password:data.get('password')})});
    else await api(`/v1/admin/telegram/sessions/${id}/confirm`,{method:'POST',body:JSON.stringify({owner_id:Number(data.get('owner_id'))})});
    await refreshTelegram();error('');
  } catch(e){error(e.message)}
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-telegram-cancel],[data-telegram-rename],[data-telegram-active],[data-telegram-delete],[data-telegram-check]');
  if(!button)return;
  const id=button.dataset.telegramCancel||button.dataset.telegramRename||button.dataset.telegramActive||button.dataset.telegramDelete||button.dataset.telegramCheck;
  try {
    if(button.dataset.telegramCancel) await api(`/v1/admin/telegram/sessions/${id}`,{method:'DELETE'});
    else if(button.dataset.telegramRename) {
      const current=state.telegramSessions.find(s=>s.id===id);
      const decision=await askAction({badge:'Telegram sessions',title:'Ubah nama sesi',message:'Nama ini tampil di daftar sesi Telegram.',
        confirmLabel:'Simpan nama',fieldLabel:'Nama sesi baru',fieldValue:current.label,maxLength:80,minLength:2});
      if(!decision)return;
      await api(`/v1/admin/telegram/sessions/${id}`,{method:'PATCH',body:JSON.stringify({label:decision.value})});
    } else if(button.dataset.telegramActive) await api(`/v1/admin/telegram/sessions/${id}`,{method:'PATCH',body:JSON.stringify({active:button.dataset.value==='true'})});
    else if(button.dataset.telegramCheck) {
      const input=$('telegram-supplier-username');
      if(!input.value.trim()||!input.checkValidity()){input.reportValidity();input.focus();return}
      const report=await api(`/v1/admin/telegram/sessions/${id}/supplier-check`,{method:'POST',body:JSON.stringify({username:input.value.trim()})});
      const target=$('telegram-check-result');
      const previews=(report.observation_previews||[]).map(item=>`${esc((item.name_candidates||[]).join(' / ')||'Nama belum terbaca')}: stok ${esc(item.quantity??'?')}, harga Rp${esc(item.price_idr??'?')}, status ${esc(item.availability)}`).join('<br>');
      target.innerHTML=`<strong>Bot terverifikasi:</strong> @${esc(report.verified_username||'(tanpa username)')} · ID ${esc(report.verified_peer_id)}<br><strong>Tombol terlihat:</strong> ${esc((report.observed_button_labels||[]).join(', ')||'tidak ada')}<br><strong>Menu katalog:</strong> ${esc(report.catalog_labels_seen.join(', ')||'tidak terlihat')}<br><strong>Kandidat detail GPT:</strong> ${esc(report.gpt_detail_candidates.join(', ')||'tidak terlihat')}<br><strong>Preview metadata:</strong> ${previews||'belum ada detail terbaca'}<br><small>${esc(report.incoming_messages||0)} pesan dari supplier · ${esc(report.outgoing_messages||0)} pesan dari akun Anda · ${esc(report.buttons_clicked)} tombol diklik · ${esc(report.messages_sent)} pesan dikirim</small>`;
      target.classList.remove('hidden');
      error('');
      return;
    } else if(button.dataset.telegramDelete) {
      if(!await askAction({badge:'Telegram sessions',title:'Hapus sesi Telegram?',
        message:'Login Telegram untuk sesi ini akan dicabut dan sesi dihapus.',confirmLabel:'Ya, hapus sesi',tone:'danger'}))return;
      await api(`/v1/admin/telegram/sessions/${id}`,{method:'DELETE'});
    }
    await refreshTelegram();error('');
  } catch(e){error(e.message)}
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-detail]');if(!button)return;
  const product=state.products.find(p=>p.id===button.dataset.detail);if(!product)return;
  const requestId=++detailRequest;
  state.historyProductId=product.id;
  state.historyPage=1;
  try {
    await loadStockHistory(false);
    if(requestId!==detailRequest)return;
    $('product-detail').innerHTML=`<div class="panel-head"><div><h3>${esc(product.source_name)}</h3><p>Review katalog dan riwayat stok per halaman</p></div><button class="link-button" id="close-detail">Tutup ×</button></div>
      <div class="product-description"><strong>Deskripsi supplier</strong><p id="detail-description">${esc(product.description||'Belum tersedia dari detail supplier.')}</p><small id="detail-description-date">Terakhir dibaca: ${date(product.description_verified_at)}</small></div>
      <form id="catalog-form" class="form"><div class="detail-grid"><label>Nama tampil<input class="input" name="display_name" required value="${esc(product.display_name)}"></label><label>Status review<select class="input" name="approval_status"><option ${product.approval_status==='PENDING'?'selected':''}>PENDING</option><option ${product.approval_status==='APPROVED'?'selected':''}>APPROVED</option><option ${product.approval_status==='BLOCKED'?'selected':''}>BLOCKED</option></select></label><label>Referensi izin<input class="input" name="approval_ref" value="${esc(product.approval_ref||'')}" placeholder="Dokumen izin distribusi"></label><div><small>Stok</small><strong id="detail-stock">${product.availability==='AVAILABLE'?num(product.last_stock):product.availability==='SOLD_OUT'?'Sold Out':'Belum terverifikasi'}</strong></div><div><small>Harga supplier</small><strong id="detail-cost">${money(product.last_cost_idr)}</strong></div><div><small>Harga jual otomatis per unit</small><strong id="detail-sale">${money(product.display_price_idr)}</strong><small>Markup tetap Rp10.000</small></div><label class="check"><input type="checkbox" name="enabled" ${product.enabled?'checked':''}> Tampilkan di bot buyer setelah review disetujui</label></div><button class="button" type="submit">Simpan review</button></form>
      <div class="history-title"><h3>Riwayat stok</h3></div><div id="stock-history-table"></div><nav id="history-pagination" class="pagination" aria-label="Halaman riwayat stok"></nav>`;
    $('product-detail').dataset.productId=product.id;
    $('product-detail').classList.remove('hidden');$('product-detail').scrollIntoView({behavior:'smooth'});
    renderStockHistory();
    $('close-detail').addEventListener('click',()=>{detailRequest++;historyRequest++;$('product-detail').classList.add('hidden')});
    $('catalog-form').addEventListener('submit',async e=>{
      e.preventDefault();const f=new FormData(e.target);
      const body={display_name:f.get('display_name'),approval_status:f.get('approval_status'),approval_ref:f.get('approval_ref')||null,enabled:f.has('enabled')};
      try {await api(`/v1/admin/catalog/${product.catalog_id}`,{method:'PATCH',body:JSON.stringify(body)});await refresh();$('product-detail').classList.add('hidden')}
      catch(err){error(err.message)}
    });
  } catch(e){error(e.message)}
});
routeFromHash();
refresh();
setInterval(()=>{if(state.telegramSessions.some(s=>s.status==='scanning'))refreshTelegram().catch(e=>error(e.message))},3000);
setInterval(()=>{if(!document.hidden && !document.activeElement.matches('form[data-fulfill] textarea'))refresh()},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden && Date.now()-lastRefreshAt>=60000)refresh()});
