const state = {overview:null, overviewProducts:[], overviewPage:1,
  overviewMeta:{page:1,page_size:5,total:0,total_pages:1}, products:[], inventoryPage:1,
  inventoryMeta:{page:1,page_size:10,total:0,total_pages:1},
  alerts:[], runs:[], runsPage:1, runsMeta:{page:1,page_size:10,total:0,total_pages:1},
  suppliers:[], telegramSessions:[]};
const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date = (value) => value ? new Intl.DateTimeFormat('id-ID', {timeZone:'Asia/Jakarta', dateStyle:'medium', timeStyle:'short'}).format(new Date(value)) + ' WIB' : '—';
const num = (value) => new Intl.NumberFormat('id-ID').format(value ?? 0);
const money = (value) => value == null ? '—' : 'Rp' + num(value);
const badge = (label, kind) => `<span class="tag ${kind}">${esc(label)}</span>`;

async function api(path, options={}) {
  const response = await fetch(path, {cache:'no-store', headers:{'Content-Type':'application/json','X-StockHub-Request':'1'}, ...options});
  if (!response.ok) {
    let body={}; try {body=await response.json()} catch {}
    throw new Error(typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`);
  }
  return response.status===204 ? null : response.json();
}
function error(message='') { $('error').textContent=message; $('error').classList.toggle('hidden', !message); }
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
  $('overview-table').innerHTML=table(['Produk','Stok','Harga supplier','Harga jual/unit','Terakhir valid','Status','Review'],
    state.overviewProducts.map(p=>productRow(p)), 'Belum ada produk. Buka Settings untuk menambah sumber.');
  $('overview-pagination').innerHTML=paginationHtml(state.overviewMeta,'overview','produk');
}
function renderInventory() {
  $('inventory-table').innerHTML=table(['Produk','Stok','Harga supplier','Harga jual/unit','Terakhir valid','Status','Review',''],
    state.products.map(p=>productRow(p,true)),'Tidak ada produk yang cocok.');
  $('inventory-pagination').innerHTML=paginationHtml(state.inventoryMeta,'inventory','produk');
}
function renderRuns() {
  $('runs-table').innerHTML=table(['Supplier','Mulai','Selesai','Dibaca','Status','Kode'],state.runs.map(r=>`<tr><td><strong>${esc(r.supplier)}</strong></td><td>${date(r.started_at)}</td><td>${date(r.ended_at)}</td><td>${num(r.parsed_count)}</td><td>${badge(r.status,r.status==='SUCCESS'?'good':'warn')}</td><td>${esc(r.error_code||'—')}</td></tr>`),'Belum ada riwayat.');
  $('runs-pagination').innerHTML=paginationHtml(state.runsMeta,'runs','run');
}
function render() {
  const o=state.overview;
  $('mode-pill').textContent=o.mode==='development'?'● Mode pengembangan':'● Produksi';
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
async function refresh() {
  error();
  try {
    [state.overview,state.alerts,state.suppliers] = await Promise.all([
      api('/v1/admin/overview'),api('/v1/admin/alerts'),api('/v1/admin/suppliers'),
      loadOverviewProducts(false),loadInventory(false),loadRuns(false)]);
    render();
    updateOpenProductDetail();
    await refreshTelegram();
    lastRefreshAt=Date.now();
  } catch(e) {error('Gagal memuat data: '+e.message)}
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
function show(view) {
  document.querySelectorAll('.view').forEach(el=>el.classList.toggle('hidden',el.id!==view));
  document.querySelectorAll('.nav').forEach(el=>el.classList.toggle('active',el.dataset.view===view));
  $('page-title').textContent=({overview:'Overview',inventory:'Inventory',alerts:'Alerts',sync:'Sync history',telegram:'Telegram sessions',settings:'Settings'})[view];
  history.replaceState(null,'','#'+view);
}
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
$('refresh').addEventListener('click',refresh);
let searchTimer;
$('search').addEventListener('input',()=>{
  inventoryRequest++;
  state.inventoryPage=1;
  $('product-detail').classList.add('hidden');
  clearTimeout(searchTimer);
  searchTimer=setTimeout(()=>loadInventory().catch(e=>error('Gagal mencari produk: '+e.message)),300);
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-inventory-page], [data-overview-page], [data-runs-page]');
  if(!button||button.disabled)return;
  const view=button.hasAttribute('data-overview-page')?'overview':button.hasAttribute('data-runs-page')?'runs':'inventory';
  const config={overview:{pageKey:'overviewPage',load:loadOverviewProducts,render:renderOverviewProducts},
    inventory:{pageKey:'inventoryPage',load:loadInventory,render:renderInventory},
    runs:{pageKey:'runsPage',load:loadRuns,render:renderRuns}}[view];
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
      const label=prompt('Nama sesi baru:',current.label);
      if(label===null)return;
      await api(`/v1/admin/telegram/sessions/${id}`,{method:'PATCH',body:JSON.stringify({label:label.trim()})});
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
      if(!confirm('Cabut login Telegram dan hapus sesi ini?'))return;
      await api(`/v1/admin/telegram/sessions/${id}`,{method:'DELETE'});
    }
    await refreshTelegram();error('');
  } catch(e){error(e.message)}
});
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-detail]');if(!button)return;
  const product=state.products.find(p=>p.id===button.dataset.detail);if(!product)return;
  try {
    const history=await api(`/v1/admin/products/${product.id}/history`);
    $('product-detail').innerHTML=`<div class="panel-head"><div><h3>${esc(product.source_name)}</h3><p>Review katalog dan riwayat maksimal 100 snapshot</p></div><button class="link-button" id="close-detail">Tutup ×</button></div>
      <div class="product-description"><strong>Deskripsi supplier</strong><p id="detail-description">${esc(product.description||'Belum tersedia dari detail supplier.')}</p><small id="detail-description-date">Terakhir dibaca: ${date(product.description_verified_at)}</small></div>
      <form id="catalog-form" class="form"><div class="detail-grid"><label>Nama tampil<input class="input" name="display_name" required value="${esc(product.display_name)}"></label><label>Status review<select class="input" name="approval_status"><option ${product.approval_status==='PENDING'?'selected':''}>PENDING</option><option ${product.approval_status==='APPROVED'?'selected':''}>APPROVED</option><option ${product.approval_status==='BLOCKED'?'selected':''}>BLOCKED</option></select></label><label>Referensi izin<input class="input" name="approval_ref" value="${esc(product.approval_ref||'')}" placeholder="Dokumen izin distribusi"></label><div><small>Stok</small><strong id="detail-stock">${product.availability==='AVAILABLE'?num(product.last_stock):product.availability==='SOLD_OUT'?'Sold Out':'Belum terverifikasi'}</strong></div><div><small>Harga supplier</small><strong id="detail-cost">${money(product.last_cost_idr)}</strong></div><div><small>Harga jual otomatis per unit</small><strong id="detail-sale">${money(product.display_price_idr)}</strong><small>Markup tetap Rp10.000</small></div><label class="check"><input type="checkbox" name="enabled" ${product.enabled?'checked':''}> Tampilkan di bot buyer setelah review disetujui</label></div><button class="button" type="submit">Simpan review</button></form>
      <div class="history-title"><h3>Riwayat stok</h3></div>`+table(['Waktu','Stok','IDR','USD','Status'],history.map(h=>`<tr><td>${date(h.observed_at)}</td><td>${h.quantity==null?'—':num(h.quantity)}</td><td>${money(h.price_idr)}</td><td>${h.price_usd==null?'—':'$'+esc(h.price_usd)}</td><td>${badge(h.availability,h.availability==='AVAILABLE'?'good':h.availability==='SOLD_OUT'?'bad':'warn')}</td></tr>`),'Belum ada riwayat.');
    $('product-detail').dataset.productId=product.id;
    $('product-detail').classList.remove('hidden');$('product-detail').scrollIntoView({behavior:'smooth'});
    $('close-detail').addEventListener('click',()=>$('product-detail').classList.add('hidden'));
    $('catalog-form').addEventListener('submit',async e=>{
      e.preventDefault();const f=new FormData(e.target);
      const body={display_name:f.get('display_name'),approval_status:f.get('approval_status'),approval_ref:f.get('approval_ref')||null,enabled:f.has('enabled')};
      try {await api(`/v1/admin/catalog/${product.catalog_id}`,{method:'PATCH',body:JSON.stringify(body)});await refresh();$('product-detail').classList.add('hidden')}
      catch(err){error(err.message)}
    });
  } catch(e){error(e.message)}
});
show(['overview','inventory','alerts','sync','telegram','settings'].includes(location.hash.slice(1))?location.hash.slice(1):'overview');
refresh();
setInterval(()=>{if(state.telegramSessions.some(s=>s.status==='scanning'))refreshTelegram().catch(e=>error(e.message))},3000);
setInterval(()=>{if(!document.hidden)refresh()},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden && Date.now()-lastRefreshAt>=60000)refresh()});
