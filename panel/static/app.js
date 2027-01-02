const TITLES = {
  overview: ['ReimsBox', 'Visão em tempo real · Debian 13 + KVM + Vulkan'],
  vms: ['Máquinas Virtuais', 'Gerencie, ligue ou ajuste CPU, RAM e disco'],
  create: ['Criar Nova VM', 'Escolha o macOS (Sequoia ou Tahoe) e os recursos'],
  audio: ['Áudio & Equalizador', 'Perfis PipeWire, volume, latência, teste e EQ'],
  apps: ['Apps macOS', 'Complementos nativos para instalar ou atualizar dentro da VM'],
  system: ['Sistema', 'Atualizações, GPU Vulkan, segurança e energia'],
  terminal: ['Terminal', 'Console rápido do host Debian (sem sair do painel)'],
  logs: ['Diagnóstico & Logs', 'reims-ctl doctor, Vulkan, USB e console ao vivo']
};

let selectedOs = 'sequoia';
let vmFilter = 'all';
let autoRefresh = true;
let timerId = null;
let lastVms = [];
let editingVm = null;
let slidersInit = false;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
}

let _confirmRes = null;
function askConfirm(msg, danger = false, title = 'Confirmar ação') {
  document.getElementById('confirmTitle').textContent = title;
  document.getElementById('confirmMsg').textContent = msg;
  const okBtn = document.getElementById('confirmOkBtn');
  okBtn.className = danger ? 'btn danger' : 'btn primary';
  okBtn.textContent = danger ? 'Confirmar' : 'Continuar';
  document.getElementById('confirmBackdrop').classList.add('open');
  return new Promise(res => { _confirmRes = res; });
}
function resolveConfirm(val) {
  document.getElementById('confirmBackdrop').classList.remove('open');
  if (_confirmRes) { _confirmRes(Boolean(val)); _confirmRes = null; }
}

let _sudoRes = null;
async function askSudoPassword(title = 'Autenticação do sistema', msg = 'Digite sua senha sudo para continuar pelo painel.') {
  try {
    const r = await fetch('/api/system/sudo-status');
    if (r.ok) {
      const d = await r.json();
      if (!d.needs_password) return '';
    }
  } catch (e) { /* fallback: pede senha */ }
  const titleEl = document.getElementById('sudoTitle');
  const msgEl = document.getElementById('sudoMsg');
  const inp = document.getElementById('sudoPasswordInput');
  const bd = document.getElementById('sudoBackdrop');
  if (!bd || !inp) return '';
  if (titleEl) titleEl.textContent = title;
  if (msgEl) msgEl.textContent = msg;
  inp.value = '';
  bd.classList.add('open');
  setTimeout(() => inp.focus(), 60);
  return new Promise(res => { _sudoRes = res; });
}
function resolveSudoModal(val) {
  const bd = document.getElementById('sudoBackdrop');
  const inp = document.getElementById('sudoPasswordInput');
  if (bd) bd.classList.remove('open');
  if (inp) inp.value = '';
  if (_sudoRes) {
    _sudoRes(val === null ? null : String(val || ''));
    _sudoRes = null;
  }
}

async function withLoading(btn, fn) {
  if (btn && btn.classList) btn.classList.add('is-loading');
  try { return await fn(); }
  finally { if (btn && btn.classList) btn.classList.remove('is-loading'); }
}

function toast(msg, kind = 'ok', ms = 3600) {
  const wrap = document.getElementById('toastWrap');
  if (!wrap) return;
  const el = document.createElement('div');
  el.className = 'toast' + (kind === 'err' ? ' err' : (kind === 'warn' ? ' warn' : ''));
  const ico = kind === 'err' ? '✕' : (kind === 'warn' ? '!' : '✓');
  const col = kind === 'err' ? 'var(--coral)' : (kind === 'warn' ? 'var(--amber)' : 'var(--mint)');
  el.innerHTML = `<span style="color:${col};font-weight:800;line-height:1.3">${ico}</span><span style="flex:1;white-space:pre-line">${esc(msg)}</span>`;
  const dismiss = () => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 220);
  };
  el.onclick = dismiss;
  wrap.appendChild(el);
  setTimeout(dismiss, ms);
}

function switchTab(id) {
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === id));
  document.querySelectorAll('.section').forEach(s => s.classList.toggle('active', s.id === 'tab-' + id));
  const [t, sub] = TITLES[id] || TITLES.overview;
  document.getElementById('pageTitle').textContent = t;
  document.getElementById('pageSub').textContent = sub;
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function selectOs(os) {
  selectedOs = os;
  document.querySelectorAll('.os-opt').forEach(el => el.classList.toggle('selected', el.dataset.os === os));
}

function setFilter(f) {
  vmFilter = f;
  document.querySelectorAll('.seg-btn').forEach(b => b.classList.toggle('active', b.dataset.filter === f));
  renderAllVms();
}

function toggleAuto() {
  autoRefresh = !autoRefresh;
  document.getElementById('autoToggle').classList.toggle('on', autoRefresh);
  if (autoRefresh) {
    refresh();
    startTimer();
  } else if (timerId) {
    clearInterval(timerId);
    timerId = null;
  }
}

function startTimer() {
  if (timerId) clearInterval(timerId);
  timerId = setInterval(() => { if (autoRefresh && !document.hidden) refresh(); }, 3000);
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && autoRefresh) refresh();
});

function filteredVms() {
  if (vmFilter === 'running') return lastVms.filter(v => v.running);
  if (vmFilter === 'stopped') return lastVms.filter(v => !v.running);
  return lastVms;
}

function renderVmList(vms, targetId) {
  const box = document.getElementById(targetId);
  if (!vms.length) {
    box.innerHTML = `<div class="empty">Nenhuma VM neste filtro ainda.</div>`;
    return;
  }
  box.innerHTML = vms.map(vm => {
    const pillCls = vm.running ? 'status-pill ok' : 'status-pill';
    const label = vm.running ? 'Rodando' : 'Parada';
    const isBoot = vm.name === bootVmName;
    return `
      <div class="vm-card">
        <div class="vm-head">
          <div>
            <div class="vm-name">${esc(vm.name)} ${isBoot ? '<span class="mini-badge ok" style="margin-left:6px;vertical-align:middle">Boot</span>' : ''}</div>
            <div class="vm-sub">${esc(vm.os_label || 'macOS VM')}</div>
          </div>
          <span class="${pillCls}"><span class="dot"></span>${label}</span>
        </div>
        <div class="vm-specs">
          <div class="spec-box"><div class="spec-k">CPUs</div><div class="spec-v">${esc(vm.cpus ?? 'Auto')}</div></div>
          <div class="spec-box"><div class="spec-k">RAM</div><div class="spec-v">${esc(vm.memory || 'Auto')}</div></div>
          <div class="spec-box"><div class="spec-k">Disco</div><div class="spec-v">${esc(vm.disk_used || 'N/D')}</div></div>
        </div>
        <div class="vm-actions">
          <button class="btn mint sm" ${vm.running ? 'disabled' : ''} onclick="runVmAction('start','${esc(vm.name)}')">Iniciar</button>
          <button class="btn danger sm" ${!vm.running ? 'disabled' : ''} onclick="runVmAction('stop','${esc(vm.name)}')">Parar</button>
          <button class="btn sm icon-only" onclick="openEdit('${esc(vm.name)}')" aria-label="Editar">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z"/></svg>
          </button>
        </div>
        ${!isBoot ? `<button class="btn sm" style="width:100%" onclick="setBootVm('${esc(vm.name)}')">Definir como boot padrão</button>` : ''}
      </div>`;
  }).join('');
}

function renderAllVms() {
  const f = filteredVms();
  renderVmList(f, 'overviewVms');
  renderVmList(f, 'vmCards');
}

let hostTotalRamMib = 0;

function evaluateLocalRamSafety(ramGb) {
  const vmMib = Math.max(0, Math.round(Number(ramGb || 0) * 1024));
  if (!hostTotalRamMib || hostTotalRamMib <= 0) return { level: 'ok', message: '' };
  const remMib = hostTotalRamMib - vmMib;
  const safeMaxGb = Math.max(2, Math.floor((hostTotalRamMib - 3072) / 1024));
  const remGbStr = Math.max(0, remMib / 1024).toFixed(1);
  const totGbStr = (hostTotalRamMib / 1024).toFixed(1);
  if (remMib < 2048) {
    return {
      level: 'danger',
      message: `<strong>Risco alto de OOM Killer:</strong> ${ramGb} GB na VM deixa apenas ${remGbStr} GB de ${totGbStr} GB para o Debian + buffers Vulkan/udmabuf. Recomendado até <strong>${safeMaxGb} GB</strong>.`
    };
  }
  if (remMib < 3072) {
    return {
      level: 'warn',
      message: `<strong>Atenção de RAM:</strong> ${ramGb} GB na VM deixa ${remGbStr} GB livres no host (abaixo da reserva ideal de 3 GB). Recomendado até <strong>${safeMaxGb} GB</strong> (o zram ajuda em picos).`
    };
  }
  return { level: 'ok', message: '' };
}

function updateRamSafetyUi(target = 'both') {
  const pairs = [];
  if (target === 'create' || target === 'both') pairs.push(['ramGb', 'createRamWarn']);
  if (target === 'edit' || target === 'both') pairs.push(['editRam', 'editRamWarn']);
  for (const [inpId, boxId] of pairs) {
    const inp = document.getElementById(inpId);
    const box = document.getElementById(boxId);
    if (!inp || !box) continue;
    const res = evaluateLocalRamSafety(parseFloat(inp.value) || 0);
    if (res.level === 'ok') {
      box.style.display = 'none';
      box.innerHTML = '';
    } else {
      box.style.display = 'flex';
      box.style.borderColor = res.level === 'danger' ? 'rgba(255,69,58,.55)' : 'rgba(255,159,10,.48)';
      box.style.background = res.level === 'danger' ? 'rgba(255,69,58,.13)' : 'rgba(255,159,10,.12)';
      box.innerHTML = `<div>${res.message}</div>`;
    }
  }
}

function openEdit(name) {
  const vm = lastVms.find(v => v.name === name);
  if (!vm) return;
  editingVm = name;
  document.getElementById('editVmName').textContent = name;
  document.getElementById('editCpus').value = vm.cpus || 6;
  const m = String(vm.memory || '10').match(/\d+/);
  document.getElementById('editRam').value = m ? parseInt(m[0], 10) : 10;
  document.getElementById('editRes').value = vm.resolution || '1920x1080';
  document.getElementById('editBorderless').value = vm.borderless ? 'true' : 'false';
  updateRamSafetyUi('edit');
  document.getElementById('editBackdrop').classList.add('open');
  loadSnapshots(name);
}

async function loadSnapshots(vm) {
  const box = document.getElementById('snapList');
  box.innerHTML = '<div style="font-size:.78rem;color:var(--muted)">Carregando...</div>';
  const r = await fetch('/api/vm/snapshots?vm=' + encodeURIComponent(vm));
  const d = await r.json();
  const snaps = d.snapshots || [];
  if (!snaps.length) {
    box.innerHTML = '<div style="font-size:.78rem;color:var(--muted)">Nenhum snapshot ainda.</div>';
    return;
  }
  box.innerHTML = snaps.map(s => `
    <div class="snap-item">
      <span><strong>${esc(s.tag)}</strong> <span style="color:var(--muted)">${esc(s.size || '')}</span></span>
      <span class="btn-row" style="gap:5px">
        <button class="btn mint sm" style="min-height:28px;padding:0 9px;font-size:.74rem" onclick="snapAction('restore','${esc(s.tag)}')">Restaurar</button>
        <button class="btn danger sm" style="min-height:28px;padding:0 9px;font-size:.74rem" onclick="snapAction('delete','${esc(s.tag)}')">✕</button>
      </span>
    </div>`).join('');
}

async function snapAction(op, tagArg) {
  if (!editingVm) return;
  const tag = (tagArg || document.getElementById('snapName').value).trim();
  if (!tag) return toast('Informe um nome para o snapshot.', 'warn');
  if (op === 'restore' && !(await askConfirm(`Restaurar "${editingVm}" para o snapshot "${tag}"?`, true, 'Restaurar snapshot'))) return;
  if (op === 'delete' && !(await askConfirm(`Excluir o snapshot "${tag}"?`, true, 'Excluir snapshot'))) return;
  const r = await fetch('/api/vm/snapshot', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ vm: editingVm, op, tag })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro no snapshot', 'err');
  if (op === 'create') { document.getElementById('snapName').value = ''; toast(`Snapshot "${tag}" criado.`); }
  else if (op === 'restore') toast(`Snapshot "${tag}" restaurado.`);
  else toast(`Snapshot "${tag}" excluído.`, 'warn');
  loadSnapshots(editingVm);
}

async function setBootVm(name) {
  const r = await fetch('/api/autostart', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: true, boot_vm: name })
  });
  if (!r.ok) { const d = await r.json(); return toast(d.error || 'Erro', 'err'); }
  toast(`"${name}" definida como boot padrão.`);
  refresh();
}

async function loadWifi(rescan = false) {
  try {
    const r = await fetch('/api/wifi' + (rescan ? '?rescan=1' : ''));
    if (!r.ok) return;
    const d = await r.json();
    const st = document.getElementById('wifiStatusTxt');
    const sel = document.getElementById('wifiSelect');
    if (!d.available) {
      if (st) st.textContent = d.error || 'nmcli indisponível';
      if (sel) sel.innerHTML = '<option value="">NetworkManager não disponível</option>';
      return;
    }
    if (st) {
      if (d.error) st.textContent = d.error;
      else st.textContent = d.active_ssid ? `Conectado em: ${d.active_ssid}` : 'Nenhuma rede Wi-Fi conectada';
    }
    const nets = d.networks || [];
    if (sel) {
      sel.innerHTML = nets.map(n =>
        `<option value="${esc(n.ssid)}" ${n.active ? 'selected' : ''}>${esc(n.ssid)} (${n.signal}%${n.security ? ' · ' + esc(n.security) : ' · aberta'})</option>`
      ).join('') || `<option value="">${esc(d.error || 'Nenhuma rede encontrada')}</option>`;
    }
    if (rescan) {
      if (d.error && !nets.length) toast(d.error, 'warn', 6000);
      else toast(`${nets.length} rede(s) Wi-Fi encontrada(s).`);
    }
  } catch (e) { console.error(e); }
}

async function connectWifi() {
  const ssid = document.getElementById('wifiSelect').value;
  const password = document.getElementById('wifiPass').value;
  if (!ssid) return toast('Selecione uma rede Wi-Fi.', 'warn');
  const r = await fetch('/api/wifi/connect', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ssid, password })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao conectar no Wi-Fi', 'err');
  document.getElementById('wifiPass').value = '';
  toast(d.message || `Conectado em "${ssid}"!`);
  loadWifi(false);
}

let termHistory = [];
let termHistIdx = -1;
let termPromptBase = '$';

async function loadTerminalInfo() {
  const meta = document.getElementById('termPromptMeta');
  const pr = document.getElementById('termPrompt');
  const out = document.getElementById('termOutput');
  if (!meta || !pr) return;
  try {
    const r = await fetch('/api/terminal/info');
    if (!r.ok) return;
    const d = await r.json();
    const shortCwd = String(d.cwd || '~').replace(/^\/home\/[^/]+/, '~');
    termPromptBase = `${d.user}@${d.hostname}`;
    pr.textContent = `${shortCwd} $`;
    meta.textContent = `${termPromptBase} (${d.mdns_host || ''}) · ${d.cwd}`;
    if (Array.isArray(d.history)) {
      termHistory = d.history;
      termHistIdx = termHistory.length;
    }
    if (out && !out.innerHTML.trim()) {
      out.innerHTML = `<div class="term-entry"><div class="term-out" style="color:var(--muted)">ReimsBox Terminal pronto — ${esc(termPromptBase)}:${esc(shortCwd)}</div></div>`;
    }
  } catch (e) {
    /* ignore */
  }
}

function clearTerminal() {
  const out = document.getElementById('termOutput');
  if (out) out.innerHTML = '';
}

function runQuickTerm(cmd) {
  const inp = document.getElementById('termCmdInput');
  if (!inp) return;
  inp.value = cmd;
  execTerminal();
}

function onTermKey(ev) {
  const inp = document.getElementById('termCmdInput');
  if (!inp) return;
  if (ev.key === 'ArrowUp') {
    if (!termHistory.length) return;
    ev.preventDefault();
    termHistIdx = Math.max(0, termHistIdx - 1);
    inp.value = termHistory[termHistIdx] || '';
  } else if (ev.key === 'ArrowDown') {
    if (!termHistory.length) return;
    ev.preventDefault();
    termHistIdx = Math.min(termHistory.length, termHistIdx + 1);
    inp.value = termHistIdx < termHistory.length ? termHistory[termHistIdx] : '';
  }
}

async function execTerminal() {
  const inp = document.getElementById('termCmdInput');
  const out = document.getElementById('termOutput');
  const btn = document.getElementById('termRunBtn');
  const pill = document.getElementById('termStatusPill');
  const stTxt = document.getElementById('termStatusTxt');
  const pr = document.getElementById('termPrompt');
  const meta = document.getElementById('termPromptMeta');
  if (!inp || !out) return;
  const cmd = inp.value.trim();
  if (!cmd) return;
  inp.value = '';
  termHistory.push(cmd);
  if (termHistory.length > 50) termHistory.shift();
  termHistIdx = termHistory.length;

  if (btn) btn.disabled = true;
  if (pill && stTxt) { pill.className = 'status-pill warn'; stTxt.textContent = 'Executando...'; }

  try {
    const r = await fetch('/api/terminal/exec', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ cmd })
    });
    const d = await r.json();
    if (!r.ok) {
      toast(d.error || 'Erro ao executar comando', 'err');
      if (pill && stTxt) { pill.className = 'status-pill err'; stTxt.textContent = 'Erro'; }
      return;
    }
    if (d.clear) {
      out.innerHTML = '';
    } else {
      const shortCwd = String(d.cwd || '~').replace(/^\/home\/[^/]+/, '~');
      if (pr) pr.textContent = `${shortCwd} $`;
      if (meta) meta.textContent = `${termPromptBase} · ${d.cwd}`;
      const ok = d.exit_code === 0;
      const entry = document.createElement('div');
      entry.className = 'term-entry';
      entry.innerHTML = `<div class="term-cmd-line ${ok ? '' : 'err'}">${esc(shortCwd)} $ ${esc(cmd)}<span class="term-meta">exit ${d.exit_code} · ${d.duration_ms}ms</span></div>`
        + (d.output ? `<pre class="term-out">${esc(d.output)}</pre>` : '');
      out.appendChild(entry);
      out.scrollTop = out.scrollHeight;
    }
    if (pill && stTxt) {
      pill.className = d.exit_code === 0 ? 'status-pill ok' : 'status-pill err';
      stTxt.textContent = d.exit_code === 0 ? 'OK' : `Exit ${d.exit_code}`;
    }
  } catch (e) {
    toast('Falha de conexão com o host', 'err');
    if (pill && stTxt) { pill.className = 'status-pill err'; stTxt.textContent = 'Offline'; }
  } finally {
    if (btn) btn.disabled = false;
    inp.focus();
  }
}

async function loadSetupState() {
  const list = document.getElementById('setupStagesList');
  const sub = document.getElementById('setupStateSub');
  const pill = document.getElementById('setupStatePill');
  const badge = document.getElementById('setupStateBadge');
  const logEl = document.getElementById('setupLogTail');
  if (!list || !sub || !pill || !badge) return;
  try {
    const r = await fetch('/api/system/state');
    const d = await r.json();
    const st = String(d.status || 'manual');
    const map = {
      done: ['ok', 'Concluído'],
      failed: ['err', 'Com erro'],
      manual: ['', 'Manual / Pré-v1.2'],
    };
    const [cls, txt] = map[st] || (st.startsWith('running:') ? ['warn', 'Em andamento'] : ['', st]);
    pill.className = 'status-pill' + (cls ? ' ' + cls : '');
    badge.textContent = txt;
    sub.textContent = d.updated_at
      ? `Fase: ${d.phase || '-'} · Atualizado: ${String(d.updated_at).replace('T', ' ').slice(0, 19)}`
      : `Fase: ${d.phase || 'manual'} · Log: ${d.log_path || '-'}`;
    const stages = d.stages || [];
    list.innerHTML = stages.map(s => {
      const sCls = s.status === 'ok' ? 'ok' : (s.status === 'failed' ? 'err' : (s.status === 'warn' ? 'warn' : ''));
      const sTxt = s.status === 'ok' ? 'OK' : (s.status === 'failed' ? 'Falha' : (s.status === 'warn' ? 'Aviso' : 'Pendente'));
      const timeTxt = s.seconds != null ? ` · ${s.seconds}s` : '';
      return `
        <div class="snap-item">
          <span><strong>${esc(s.label)}</strong><span style="color:var(--muted);font-size:.75rem">${esc(timeTxt)}</span></span>
          <span class="mini-badge ${sCls}">${sTxt}</span>
        </div>`;
    }).join('');
    if (logEl) {
      if (d.log_tail && (st === 'failed' || stages.some(s => s.status === 'warn' || s.status === 'failed'))) {
        logEl.style.display = 'block';
        logEl.textContent = d.log_tail;
      } else {
        logEl.style.display = 'none';
      }
    }
  } catch (e) {
    sub.textContent = 'Não foi possível ler o estado do setup.';
  }
}

async function loadApps() {
  const box = document.getElementById('appsGrid');
  if (!box) return;
  try {
    const r = await fetch('/api/apps');
    const d = await r.json();
    const apps = d.apps || [];
    const targetVm = d.vm || 'mac';
    if (!apps.length) {
      box.innerHTML = '<div class="empty">Nenhum app disponível no momento.</div>';
      return;
    }
    box.innerHTML = apps.map(a => {
      const cmd = String(a.install_cmd || '');
      const isGuide = a.kind === 'guide';
      const badgeCls = isGuide
        ? (a.forward_enabled ? 'mini-badge ok' : 'mini-badge')
        : (a.available_for_host ? 'mini-badge ok' : 'mini-badge');
      const stepsHtml = Array.isArray(a.steps) && a.steps.length
        ? `<ol style="margin:0 0 10px 18px;padding:0;font-size:.77rem;color:var(--muted);line-height:1.45">${a.steps.map(s => `<li style="margin-bottom:3px">${esc(s)}</li>`).join('')}</ol>`
        : '';
      const addrHtml = a.connect_addr
        ? `<div class="btn-row" style="margin-bottom:8px;align-items:center"><span style="font-size:.75rem;color:var(--muted)">Endereço:</span><code style="font-size:.76rem">${esc(a.connect_addr)}</code><button class="btn sm" style="min-height:24px;padding:0 9px;font-size:.72rem" onclick="copyText(${JSON.stringify(String(a.connect_addr)).replace(/"/g, '&quot;')}, 'Endereço copiado!')">Copiar IP</button></div>`
        : '';
      const fwdBtnHtml = a.forward_preset
        ? `<button class="btn ${a.forward_enabled ? 'mint' : 'primary'} sm" onclick="withLoading(this, () => toggleAppForward('${esc(a.forward_preset)}', ${a.forward_enabled ? 'false' : 'true'}, '${esc(targetVm)}'))">${a.forward_enabled ? 'Porta ativa (Desativar)' : 'Liberar porta em 1 clique'}</button>`
        : '';
      const linkLabel = String(a.download_url || '').startsWith('http') ? 'Site oficial' : 'Baixar .sh';
      const linkExtra = String(a.download_url || '').startsWith('http') ? 'target="_blank" rel="noopener"' : '';
      return `
        <div class="vm-card">
          <div class="vm-head">
            <div>
              <div class="vm-name">${esc(a.name)} <span class="${badgeCls}" style="margin-left:6px;vertical-align:middle">${esc(a.badge || 'App')}</span></div>
              <div class="vm-sub">${isGuide ? esc(a.version) : 'v' + esc(a.version)} · ${esc(a.platform)}</div>
            </div>
          </div>
          <p style="margin:0 0 10px;font-size:.83rem;color:var(--text-2);line-height:1.45">${esc(a.desc)}</p>
          ${stepsHtml}
          ${addrHtml}
          <div style="background:var(--well);border:1px solid var(--border);border-radius:10px;padding:8px 10px;margin-bottom:10px;font-family:ui-monospace,monospace;font-size:.74rem;color:var(--text-2);overflow-x:auto;white-space:nowrap">${esc(cmd)}</div>
          <div class="btn-row" style="flex-wrap:wrap">
            ${fwdBtnHtml}
            <button class="btn ${a.forward_preset ? '' : 'primary'} sm" style="flex:1" onclick="copyText(${JSON.stringify(cmd).replace(/"/g, '&quot;')}, 'Comando copiado!')">Copiar comando</button>
            <a class="btn sm" href="${esc(a.download_url)}" ${linkExtra} style="text-decoration:none">${linkLabel}</a>
          </div>
        </div>`;
    }).join('');
  } catch (e) {
    box.innerHTML = '<div class="empty">Erro ao carregar lista de apps.</div>';
  }
}

async function toggleAppForward(preset, enabled, vm) {
  const r = await fetch('/api/vm/forwards', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ vm: vm || 'mac', preset, enabled })
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao alterar porta (desligue a VM primeiro)', 'err', 5500);
    return;
  }
  toast(d.message || 'Porta atualizada!', 'ok', 5000);
  loadApps();
  loadVmForwards();
}

async function copyText(text, okMsg = 'Copiado!') {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    toast(okMsg);
  } catch (e) {
    toast('Não foi possível copiar automaticamente.', 'warn');
  }
}

async function runHostRepair() {
  if (!(await askConfirm('Reaplicar tudo no host (sysctl, zram, áudio PipeWire, monitor, Wi-Fi/NetworkManager, GRUB e permissões)?', false, 'Reparar tudo'))) return;
  const sudoPassword = await askSudoPassword('Autorizar reparo', 'Digite sua senha sudo para reaplicar as configurações do host pelo painel.');
  if (sudoPassword === null) return;
  const payload = sudoPassword ? { sudo_password: sudoPassword } : {};
  const r = await fetch('/api/system/repair', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao iniciar reparo', 'err');
    return;
  }
  toast(d.message || 'Reparo iniciado!');
  switchTab('logs');
  refresh();
}

async function runApplyTuning() {
  if (!(await askConfirm('Aplicar otimizações seguras de kernel/zram/Vulkan no host agora?', false, 'Aplicar tuning'))) return;
  const sudoPassword = await askSudoPassword('Autorizar tuning', 'Digite sua senha sudo para aplicar os ajustes de kernel e zram.');
  if (sudoPassword === null) return;
  const payload = sudoPassword ? { sudo_password: sudoPassword } : {};
  const r = await fetch('/api/system/apply-tuning', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao aplicar tuning', 'err');
    return;
  }
  toast(d.message || 'Tuning iniciado!');
  switchTab('logs');
  refresh();
}

let lastDisplayData = null;
let selectedMonName = '';

function renderDisplayPreview(d) {
  const prev = document.getElementById('dispPreview');
  const tabs = document.getElementById('dispMonTabs');
  if (!prev || !tabs) return;
  const mons = Array.isArray(d.monitors) ? d.monitors : [];
  if (!mons.length) {
    prev.innerHTML = '<div style="display:grid;place-items:center;height:100%;font-size:.82rem;color:var(--muted)">Nenhum monitor detectado via DRM/Wayland.</div>';
    tabs.innerHTML = '';
    return;
  }
  if (!selectedMonName || !mons.some(m => m.name === selectedMonName)) {
    selectedMonName = d.primary || mons[0].name;
  }

  // Calcula bounding box proporcional usando dimensoes logicas (w/scale, h/scale)
  const boxes = mons.map(m => {
    const px = Number(m.preview_x ?? m.x ?? 0);
    const py = Number(m.preview_y ?? m.y ?? 0);
    const sc = Number(m.scale || 1) > 0 ? Number(m.scale || 1) : 1;
    const pw = Math.max(480, Math.round(Number(m.w || 1920) / sc));
    const ph = Math.max(360, Math.round(Number(m.h || 1080) / sc));
    return { m, px, py, pw, ph };
  });
  const minX = Math.min(...boxes.map(b => b.px));
  const minY = Math.min(...boxes.map(b => b.py));
  const maxX = Math.max(...boxes.map(b => b.px + b.pw));
  const maxY = Math.max(...boxes.map(b => b.py + b.ph));
  const spanW = Math.max(1, maxX - minX);
  const spanH = Math.max(1, maxY - minY);
  const boxW = prev.clientWidth || 560;
  const boxH = prev.clientHeight || 156;
  const pad = 16;
  const scale = Math.min((boxW - pad * 2) / spanW, (boxH - pad * 2) / spanH);
  const offX = (boxW - spanW * scale) / 2;
  const offY = (boxH - spanH * scale) / 2;

  prev.innerHTML = boxes.map(({ m, px, py, pw, ph }, idx) => {
    const isSel = m.name === selectedMonName;
    const isPrim = m.name === d.primary;
    const isOff = m.enabled_in_mode === false;
    const left = Math.round(offX + (px - minX) * scale + (d.mode === 'mirror' ? idx * 6 : 0));
    const top = Math.round(offY + (py - minY) * scale + (d.mode === 'mirror' ? idx * 6 : 0));
    const w = Math.max(76, Math.round(pw * scale - 4));
    const h = Math.max(48, Math.round(ph * scale - 4));
    const hz = m.current_hz || m.saved_hz || '';
    const hzStr = hz ? ` · ${hz} Hz` : '';
    const scStr = m.scale && Number(m.scale) !== 1 ? ` · ${m.scale}×` : '';
    return `<button type="button" class="disp-box ${isSel ? 'selected' : ''} ${isPrim ? 'primary' : ''} ${isOff ? 'off' : ''}" style="left:${left}px;top:${top}px;width:${w}px;height:${h}px" onclick="selectDisplayOutput('${esc(m.name)}')">
      <span class="disp-box-name">${esc(m.name)}</span>
      <span class="disp-box-meta">${esc(m.resolution)}${esc(hzStr)}${esc(scStr)}</span>
      ${isPrim ? '<span class="disp-box-tag">Principal</span>' : (isOff ? '<span class="disp-box-tag" style="color:var(--muted)">Desligado</span>' : '')}
    </button>`;
  }).join('');

  tabs.innerHTML = mons.map(m => {
    const isSel = m.name === selectedMonName;
    const primTag = m.name === d.primary ? ' ★' : '';
    return `<button type="button" class="btn sm ${isSel ? 'mint' : ''}" onclick="selectDisplayOutput('${esc(m.name)}')">${esc(m.name)}${primTag}</button>`;
  }).join('');
}

function selectDisplayOutput(name) {
  selectedMonName = name;
  if (!lastDisplayData) return;
  renderDisplayPreview(lastDisplayData);
  populateSelectedMonitorControls(lastDisplayData);
}

function populateSelectedMonitorControls(d) {
  const resSel = document.getElementById('dispResSelect');
  const hzSel = document.getElementById('dispHzSelect');
  const scSel = document.getElementById('dispScaleSelect');
  const primBtn = document.getElementById('dispPrimaryBtn');
  const focusBtn = document.getElementById('dispFocusBtn');
  const vrrChk = document.getElementById('dispVrrChk');
  if (!resSel || !hzSel || !scSel) return;
  const mons = Array.isArray(d.monitors) ? d.monitors : [];
  const mon = mons.find(m => m.name === selectedMonName) || mons[0];
  if (!mon) return;

  const resList = Array.isArray(mon.resolutions) && mon.resolutions.length ? mon.resolutions : [mon.resolution || '1920x1080'];
  const curRes = mon.resolution || resList[0];
  resSel.innerHTML = resList.map(r => `<option value="${esc(r)}" ${r === curRes ? 'selected' : ''}>${esc(r)}</option>`).join('');

  onDispResChange(mon);
  const sc = Number(mon.scale || 1);
  let matched = false;
  Array.from(scSel.options).forEach(opt => {
    if (Math.abs(Number(opt.value) - sc) < 0.05) { opt.selected = true; matched = true; }
  });
  if (!matched) scSel.value = '1';
  if (vrrChk) vrrChk.checked = Boolean(mon.vrr);

  if (primBtn) {
    primBtn.style.display = (mons.length >= 2 && mon.name !== d.primary) ? 'inline-flex' : 'none';
  }
  if (focusBtn) {
    focusBtn.style.display = d.sway_active ? 'inline-flex' : 'none';
  }
}

function onDispResChange(monOverride = null) {
  if (!lastDisplayData) return;
  const resSel = document.getElementById('dispResSelect');
  const hzSel = document.getElementById('dispHzSelect');
  if (!resSel || !hzSel) return;
  const mons = Array.isArray(lastDisplayData.monitors) ? lastDisplayData.monitors : [];
  const mon = monOverride || mons.find(m => m.name === selectedMonName) || mons[0];
  if (!mon) return;
  const chosenRes = resSel.value || mon.resolution || '1920x1080';
  const ratesByRes = mon.hz_by_res && mon.hz_by_res[chosenRes];
  const rates = (Array.isArray(ratesByRes) && ratesByRes.length)
    ? [...ratesByRes].sort((a, b) => Number(b) - Number(a))
    : (Array.isArray(mon.refresh_rates) ? mon.refresh_rates : []);
  if (rates.length) {
    const target = mon.saved_hz || mon.current_hz || rates[0];
    hzSel.innerHTML = rates.map(hz => {
      const selected = Math.abs(Number(hz) - Number(target)) < 0.5 ? 'selected' : '';
      return `<option value="${hz}" ${selected}>${hz} Hz</option>`;
    }).join('');
  } else {
    hzSel.innerHTML = '<option value="">Automático</option>';
  }
}

async function loadDisplay() {
  const st = document.getElementById('dispStatusTxt');
  const note = document.getElementById('dispNoteTxt');
  if (!st) return;
  try {
    const r = await fetch('/api/display');
    const d = await r.json();
    lastDisplayData = d;
    const mons = Array.isArray(d.monitors) ? d.monitors : [];
    const curHz = d.current_hz ? `${d.current_hz} Hz` : (d.saved_hz ? `${d.saved_hz} Hz (salvo)` : 'padrão');
    const monSummary = mons.length > 1
      ? `${mons.length} telas detectadas · principal: ${d.primary || mons[0].name}`
      : `${d.connector || 'Monitor'} · ${d.resolution || '1920x1080'} · ${curHz}`;
    st.textContent = monSummary;

    renderDisplayPreview(d);
    populateSelectedMonitorControls(d);

    const multiBox = document.getElementById('dispMultiBox');
    if (multiBox) {
      multiBox.style.display = mons.length >= 2 ? 'block' : 'none';
      const curLayout = d.layout || 'right';
      const curMode = d.mode || 'extend';
      document.querySelectorAll('#dispLayoutBtns button').forEach(b => {
        b.classList.toggle('mint', b.dataset.layout === curLayout);
      });
      document.querySelectorAll('#dispModeBtns button').forEach(b => {
        b.classList.toggle('mint', b.dataset.mode === curMode);
      });
      const layBox = document.getElementById('dispLayoutBox');
      if (layBox) layBox.style.opacity = curMode === 'extend' ? '1' : '.45';
    }
    if (note) {
      const hiddenMons = mons.filter(m => m.enabled_in_mode === false).map(m => m.name);
      const modeNames = { internal: 'Só interna', external: 'Só externa', mirror: 'Espelhar', extend: 'Estender' };
      const modeWarn = (mons.length >= 2 && hiddenMons.length)
        ? `Modo atual: ${modeNames[d.mode] || d.mode} (${hiddenMons.join(', ')} desligada — editar essa tela volta para Estender). `
        : '';
      const hotkeyTip = mons.length >= 2 ? ' Dica: Ctrl+Alt+Tab alterna entre as telas da VM se desconectar o monitor externo.' : '';
      if (d.sway_active) {
        note.textContent = modeWarn + 'Sessão Sway ativa (swaymsg IPC + VRR) — alterações são aplicadas imediatamente em cada monitor.' + hotkeyTip;
      } else if (d.wayland_active) {
        note.textContent = modeWarn + 'Sessão Wayland ativa (wlr-randr fallback) — alterações são aplicadas imediatamente em cada monitor.' + hotkeyTip;
      } else if (d.rates_source === 'edid') {
        note.textContent = modeWarn + 'Taxas lidas direto do EDID — as configurações salvas serão aplicadas automaticamente ao abrir o painel ou a VM.' + hotkeyTip;
      } else {
        note.textContent = modeWarn + 'As configurações salvas serão aplicadas automaticamente ao abrir o painel ou a VM.' + hotkeyTip;
      }
    }
  } catch (e) {
    st.textContent = 'Erro ao ler dados dos monitores.';
  }
}

async function postDisplay(payload, okFallback) {
  const r = await fetch('/api/display', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(payload)
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao aplicar configuração de tela', 'err', 6000);
    loadDisplay();
    return;
  }
  toast(d.message || okFallback);
  if (d.display) {
    lastDisplayData = d.display;
    renderDisplayPreview(d.display);
    populateSelectedMonitorControls(d.display);
  }
  loadDisplay();
}

async function saveDisplayLayout(layout) {
  await postDisplay({ layout }, 'Posição das telas atualizada!');
}

async function saveDisplayMode(mode) {
  await postDisplay({ mode }, 'Modo de exibição atualizado!');
}

async function setSelectedPrimary() {
  if (!selectedMonName) return;
  await postDisplay({ primary: selectedMonName }, `Tela principal definida: ${selectedMonName}`);
}

async function saveSelectedDisplay() {
  const resSel = document.getElementById('dispResSelect');
  const hzSel = document.getElementById('dispHzSelect');
  const scSel = document.getElementById('dispScaleSelect');
  const vrrChk = document.getElementById('dispVrrChk');
  const payload = {
    output: selectedMonName || undefined,
    resolution: resSel ? resSel.value : undefined,
    refresh_hz: hzSel && hzSel.value ? Number(hzSel.value) : null,
    scale: scSel && scSel.value ? Number(scSel.value) : 1.0,
    vrr: vrrChk ? Boolean(vrrChk.checked) : undefined,
  };
  await postDisplay(payload, 'Monitor atualizado!');
}

async function focusPrimaryDisplay() {
  const r = await fetch('/api/display/focus-primary', { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{}' });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao focar tela principal', 'err');
  toast(d.message || 'Tela principal focada!');
}

async function saveDisplayHz() {
  await saveSelectedDisplay();
}

let currentWirelessEnabled = false;
async function loadVmWireless() {
  const sel = document.getElementById('wlVmSelect');
  const tog = document.getElementById('wlToggle');
  const st = document.getElementById('wlStatusTxt');
  if (!sel || !tog || !st) return;
  if (!sel.options.length && Array.isArray(lastVms) && lastVms.length) {
    sel.innerHTML = lastVms.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
  }
  const vm = sel.value || (lastVms[0] && lastVms[0].name) || 'mac';
  if (!vm) return;
  try {
    const r = await fetch('/api/vm/wireless?vm=' + encodeURIComponent(vm));
    const d = await r.json();
    currentWirelessEnabled = Boolean(d.enabled);
    tog.classList.toggle('on', currentWirelessEnabled);
    st.textContent = currentWirelessEnabled
      ? `Ativo em '${vm}' (Wi-Fi/BT compartilhados)`
      : `Desativado em '${vm}' (Ethernet NAT padrão)`;
    const detBox = document.getElementById('wlDetailsBox');
    const btBadge = document.getElementById('wlBtBadge');
    const adTxt = document.getElementById('wlAirDropTxt');
    if (detBox && btBadge && adTxt) {
      if (d.bt_installed === true || d.bt_installed === false || d.airdrop_status) {
        detBox.style.display = 'block';
        if (d.bt_installed === true) {
          btBadge.className = 'mini-badge ok';
          btBadge.textContent = 'Instalado';
        } else if (d.bt_installed === false) {
          btBadge.className = 'mini-badge';
          btBadge.textContent = 'Não instalado';
        } else {
          btBadge.className = 'mini-badge';
          btBadge.textContent = 'Verificando';
        }
        adTxt.textContent = d.airdrop_status ? `AirDrop: ${d.airdrop_status}` : '';
      } else {
        detBox.style.display = 'none';
      }
    }
  } catch (e) {
    st.textContent = 'Não foi possível verificar Wireless.';
  }
}

async function toggleVmWireless() {
  const sel = document.getElementById('wlVmSelect');
  const vm = (sel && sel.value) || 'mac';
  const nextVal = !currentWirelessEnabled;
  const r = await fetch('/api/vm/wireless', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ vm, enabled: nextVal })
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao alterar Wireless', 'err');
    return;
  }
  toast(d.message || 'Wireless atualizado!');
  loadVmWireless();
}

async function installBtSharing() {
  if (!(await askConfirm('Instalar o serviço de compartilhamento Bluetooth/AirDrop via reims-ctl?', false, 'Instalar BT/AirDrop'))) return;
  const sel = document.getElementById('wlVmSelect');
  const vm = (sel && sel.value) || 'mac';
  const r = await fetch('/api/vm/wireless', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ vm, install_bt_service: true })
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao iniciar instalação', 'err');
    return;
  }
  toast(d.message || 'Instalação iniciada!');
  switchTab('logs');
  refresh();
}

async function loadVmForwards() {
  const sel = document.getElementById('fwdVmSelect');
  const list = document.getElementById('fwdPresetsList');
  const st = document.getElementById('fwdStatusTxt');
  if (!sel || !list) return;
  if (!sel.options.length && Array.isArray(lastVms) && lastVms.length) {
    sel.innerHTML = lastVms.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
  }
  const vm = sel.value || (lastVms[0] && lastVms[0].name) || 'mac';
  if (!vm) return;
  try {
    const r = await fetch('/api/vm/forwards?vm=' + encodeURIComponent(vm));
    if (!r.ok) return;
    const d = await r.json();
    if (st) st.textContent = `Host LAN: ${d.host_ip || '-'} · VM '${vm}'`;
    const presets = Array.isArray(d.presets) ? d.presets : [];
    list.innerHTML = presets.map(p => {
      const addr = String(p.connect_addr || '');
      const copyBtn = p.enabled
        ? `<div class="btn-row" style="margin-top:6px;align-items:center"><code style="font-size:.76rem">${esc(addr)}</code><button class="btn sm" style="min-height:24px;padding:0 9px;font-size:.72rem" onclick="copyText(${JSON.stringify(addr).replace(/"/g, '&quot;')}, 'Endereço copiado!')">Copiar</button></div>`
        : '';
      return `
        <div class="snap-item" style="align-items:center;gap:12px;padding:10px 12px">
          <div style="min-width:0;flex:1">
            <div style="font-weight:620;font-size:.84rem;color:var(--text)">${esc(p.label)}</div>
            <div style="font-size:.74rem;color:var(--muted);margin-top:1px">${esc(p.desc)}</div>
            ${copyBtn}
          </div>
          <div class="toggle-wrap ${p.enabled ? 'on' : ''}" onclick="toggleVmForward('${esc(p.id)}', ${p.enabled ? 'false' : 'true'})">
            <span class="switch"></span>
          </div>
        </div>`;
    }).join('') + ((d.custom_forwards && d.custom_forwards.length)
      ? `<div style="font-size:.73rem;color:var(--muted);padding:4px 2px">Regras extras preservadas: <code>${esc(d.custom_forwards.join(', '))}</code></div>`
      : '');
  } catch (e) {
    if (st) st.textContent = 'Não foi possível ler port-forwards.';
  }
}

async function toggleVmForward(preset, enabled) {
  const sel = document.getElementById('fwdVmSelect');
  const vm = (sel && sel.value) || 'mac';
  const r = await fetch('/api/vm/forwards', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ vm, preset, enabled })
  });
  const d = await r.json();
  if (!r.ok) {
    toast(d.error || 'Erro ao atualizar port-forward', 'err', 5500);
    return;
  }
  toast(d.message || 'Port-forward atualizado!', 'ok', 5500);
  loadVmForwards();
}

async function loadGpuIcds() {
  const r = await fetch('/api/gpu-icd');
  if (r.status === 401) return;
  const d = await r.json();
  const sel = document.getElementById('vkIcdSelect');
  const opts = [{ path: 'auto', label: 'Automático (padrão do sistema)' }].concat(d.icds || []);
  sel.innerHTML = opts.map(o =>
    `<option value="${esc(o.path)}" ${o.path === d.selected ? 'selected' : ''}>${esc(o.label)}</option>`
  ).join('');
}

async function saveGpuIcd() {
  const icd = document.getElementById('vkIcdSelect').value;
  const r = await fetch('/api/gpu-icd', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ icd })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao salvar GPU Vulkan', 'err');
  toast(d.message || 'GPU Vulkan salva!');
}

let _authMode = 'pin';
let _authSetupRequired = false;

async function loadAuthPromptInfo() {
  try {
    const r = await fetch('/api/auth/info');
    if (!r.ok) return;
    const d = await r.json();
    _authMode = d.mode || 'pin';
    _authSetupRequired = Boolean(d.setup_required);
    const titleEl = document.getElementById('lockTitleTxt');
    const userEl = document.getElementById('loginUser');
    const pinEl = document.getElementById('loginPin');
    const subEl = document.getElementById('lockSubTxt');
    const btnEl = document.getElementById('lockActionBtn');
    if (_authSetupRequired) {
      if (titleEl) titleEl.textContent = 'Proteger Acesso na LAN';
      if (subEl) subEl.textContent = 'Primeiro acesso pela rede local: crie um usuário + senha (6+ chars) ou deixe usuário vazio para PIN rápido (4+ chars).';
      if (userEl) {
        userEl.style.display = 'block';
        userEl.placeholder = 'Usuário (opcional — vazio = PIN)';
      }
      if (pinEl) {
        pinEl.placeholder = 'Nova senha (6+) ou PIN (4+)';
        pinEl.inputMode = 'text';
        pinEl.style.textAlign = 'left';
      }
      if (btnEl) btnEl.textContent = 'Salvar e Entrar';
      return;
    }
    if (titleEl) titleEl.textContent = 'ReimsBox Bloqueado';
    if (btnEl) btnEl.textContent = 'Entrar';
    if (d.mode === 'password') {
      if (userEl) {
        userEl.style.display = 'block';
        userEl.placeholder = 'Usuário';
        if (d.username && !userEl.value) userEl.value = d.username;
      }
      if (pinEl) {
        pinEl.placeholder = 'Senha';
        pinEl.inputMode = 'text';
        pinEl.style.textAlign = 'left';
      }
      if (subEl) subEl.textContent = 'Entre com usuário e senha';
    } else {
      if (userEl) userEl.style.display = 'none';
      if (pinEl) {
        pinEl.placeholder = 'PIN';
        pinEl.inputMode = 'numeric';
        pinEl.style.textAlign = 'center';
      }
      if (subEl) subEl.textContent = 'Digite seu PIN para acessar o painel';
    }
  } catch (e) { /* ignore */ }
}

async function doLogin() {
  const userEl = document.getElementById('loginUser');
  const pinEl = document.getElementById('loginPin');
  const errEl = document.getElementById('loginErrTxt');
  const username = userEl && userEl.style.display !== 'none' ? userEl.value.trim() : '';
  const secret = pinEl ? pinEl.value.trim() : '';
  const endpoint = _authSetupRequired ? '/api/auth/set' : '/api/auth/login';
  const r = await fetch(endpoint, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password: secret, pin: secret })
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    const msg = d.error || (r.status === 429 ? 'Muitas tentativas. Aguarde.' : 'Credenciais incorretas.');
    if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
    return toast(msg, 'err');
  }
  _authSetupRequired = false;
  if (errEl) errEl.style.display = 'none';
  if (pinEl) pinEl.value = '';
  document.getElementById('lockOverlay').classList.remove('open');
  toast('Bem-vindo ao ReimsBox!');
  refresh();
  loadGpuIcds();
  loadDisplay();
  loadSetupState();
  loadSecurityStatus();
  loadVmWireless();
  loadVmForwards();
  loadBackups();
}

async function doLogout() {
  await fetch('/api/auth/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  toast('Sessão encerrada.', 'warn');
  await loadAuthPromptInfo();
  document.getElementById('lockOverlay').classList.add('open');
}

async function logoutAllOtherSessions() {
  const r = await fetch('/api/auth/logout-all', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keep_current: true })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao encerrar sessões', 'err');
  toast(`${d.removed || 0} outra(s) sessão(ões) encerrada(s).`);
  loadSecurityStatus();
}

function toggleAuthModeUi() {
  const mode = document.getElementById('authModeSel').value;
  const userRow = document.getElementById('authUserRow');
  const inp = document.getElementById('newPinInput');
  if (mode === 'password') {
    userRow.style.display = 'block';
    inp.placeholder = 'Nova senha (mín. 6 chars)';
    inp.inputMode = 'text';
  } else {
    userRow.style.display = 'none';
    inp.placeholder = 'Novo PIN (mín. 4 chars)';
    inp.inputMode = 'numeric';
  }
}

async function setPin() {
  const mode = document.getElementById('authModeSel') ? document.getElementById('authModeSel').value : 'pin';
  const username = mode === 'password' ? (document.getElementById('authUserInput').value.trim()) : '';
  const secret = document.getElementById('newPinInput').value.trim();
  if (mode === 'password' && username.length < 2) return toast('Informe um nome de usuário válido.', 'warn');
  const minLen = mode === 'password' ? 6 : 4;
  if (secret.length < minLen) return toast(`Use pelo menos ${minLen} caracteres.`, 'warn');
  const r = await fetch('/api/auth/set', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password: secret, pin: secret })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao salvar credenciais', 'err');
  document.getElementById('newPinInput').value = '';
  toast(mode === 'password' ? 'Usuário e senha ativados!' : 'PIN ativado com sucesso!');
  loadSecurityStatus();
  refresh();
}

async function clearPin() {
  if (!(await askConfirm('Remover a autenticação do painel web?', true, 'Remover autenticação'))) return;
  const r = await fetch('/api/auth/set', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pin: '', password: '', username: '' })
  });
  if (r.ok) {
    toast('Autenticação removida.', 'warn');
    loadSecurityStatus();
    refresh();
  }
}

let _httpsState = { enabled: false, port: 8443, localOnly: true };

async function loadSecurityStatus() {
  try {
    const r = await fetch('/api/security/status');
    if (r.status === 401 || !r.ok) return;
    const d = await r.json();
    const auth = d.auth || {};
    _httpsState = {
      enabled: Boolean(d.https_enabled),
      port: Number(d.https_port || 8443),
      localOnly: d.http_local_only !== false,
    };

    const stTxt = document.getElementById('pinStatusTxt');
    if (stTxt) {
      if (auth.enabled) {
        const lbl = auth.mode === 'password' ? `Usuário "${auth.username}" + Senha ativos` : 'PIN ativado';
        stTxt.textContent = `${lbl} · ${auth.active_sessions || 0} sessão(ões) ativa(s)`;
      } else {
        stTxt.textContent = 'Sem autenticação configurada';
      }
    }
    const rmBtn = document.getElementById('removePinBtn');
    if (rmBtn) rmBtn.style.display = auth.enabled ? 'inline-flex' : 'none';
    const loBtn = document.getElementById('logoutBtn');
    if (loBtn) loBtn.style.display = auth.enabled ? 'inline-flex' : 'none';
    const loAll = document.getElementById('secLogoutAllBtn');
    if (loAll) loAll.style.display = (auth.enabled && (auth.active_sessions || 0) > 1) ? 'inline-flex' : 'none';

    const pill = document.getElementById('httpsStatusPill');
    const badge = document.getElementById('httpsStatusBadge');
    if (pill && badge) {
      if (d.https_running) {
        pill.className = 'status-pill ok';
        badge.textContent = `HTTPS :${d.https_port}`;
      } else if (d.https_enabled) {
        pill.className = 'status-pill err';
        badge.textContent = 'HTTPS Erro';
      } else {
        pill.className = 'status-pill';
        badge.textContent = `HTTP :${d.http_port || 8088}`;
      }
    }
    const tgl = document.getElementById('httpsToggle');
    if (tgl) tgl.classList.toggle('on', Boolean(d.https_enabled));
    const portInp = document.getElementById('httpsPortInput');
    if (portInp && document.activeElement !== portInp) portInp.value = String(d.https_port || 8443);
    const localChk = document.getElementById('httpLocalOnlyChk');
    if (localChk) localChk.checked = d.http_local_only !== false;
    const certBtn = document.getElementById('downloadCertBtn');
    if (certBtn) certBtn.style.display = d.cert_exists ? 'inline-flex' : 'none';
    const openLink = document.getElementById('httpsOpenLink');
    if (openLink) {
      if (d.https_running && d.lan_https_url) {
        openLink.href = d.lan_https_url;
        openLink.style.display = 'inline-flex';
      } else {
        openLink.style.display = 'none';
      }
    }
    const noteEl = document.getElementById('httpsNoteTxt');
    if (noteEl && d.https_error) {
      noteEl.innerHTML = `<span style="color:var(--coral)">${esc(d.https_error)}</span>`;
    } else if (noteEl && d.https_running) {
      noteEl.innerHTML = `Ativo em <code>${esc(d.lan_https_url)}</code>. Baixe o <code>.crt</code> uma vez para confiar no celular/Mac. A porta <code>8088</code> segue local/VM.`;
    }
  } catch (e) { console.error(e); }
}

async function toggleHttps() {
  const next = !_httpsState.enabled;
  if (next && !(await askConfirm('Ativar servidor HTTPS dedicado na porta configurada (mantendo 8088 só local/VM)?', false, 'Ativar HTTPS'))) return;
  await saveHttpsSettings(false, next);
}

async function saveHttpsSettings(regenerate = false, enabledOverride = undefined) {
  const enabled = enabledOverride !== undefined ? enabledOverride : _httpsState.enabled;
  const https_port = parseInt(document.getElementById('httpsPortInput').value, 10) || 8443;
  const http_local_only = Boolean(document.getElementById('httpLocalOnlyChk').checked);
  const r = await fetch('/api/security/https', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled, https_port, http_local_only, regenerate_cert: regenerate })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao configurar HTTPS', 'err');
  toast(d.message || 'Segurança atualizada!');
  loadSecurityStatus();
}

async function loadBackups() {
  const destSel = document.getElementById('bakDestSelect');
  const listEl = document.getElementById('bakList');
  const vmSel = document.getElementById('bakVmSelect');
  if (!destSel || !listEl) return;
  if (vmSel && lastVms.length && vmSel.options.length !== lastVms.length) {
    const prev = vmSel.value;
    vmSel.innerHTML = lastVms.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
    if (prev) vmSel.value = prev;
  }
  try {
    const r = await fetch('/api/vm/backups');
    if (r.status === 401 || !r.ok) return;
    const d = await r.json();
    const prevDest = destSel.value;
    const targets = d.targets || [];
    destSel.innerHTML = targets.map(t =>
      `<option value="${esc(t.path)}" ${t.writable ? '' : 'disabled'}>${esc(t.label)} · ${t.free_gb} GB livres</option>`
    ).join('');
    if (prevDest && targets.some(t => t.path === prevDest)) destSel.value = prevDest;

    const compSel = document.getElementById('bakCompSelect');
    if (compSel && d.tools && !d.tools.zstd && compSel.value === 'zstd') {
      compSel.value = 'gz';
    }

    const items = d.backups || [];
    if (!items.length) {
      listEl.innerHTML = '<div class="note" style="font-size:.8rem;color:var(--muted)">Nenhum backup portátil encontrado ainda.</div>';
      return;
    }
    listEl.innerHTML = items.map(b => {
      const dt = String(b.created_at || '').replace('T', ' ').slice(0, 16);
      const badge = b.verified ? '<span class="mini-badge ok">SHA-256</span>' : '<span class="mini-badge">sem hash</span>';
      return `<div class="snap-item" style="flex-wrap:wrap">
        <div style="min-width:160px;flex:1">
          <div style="font-weight:600;word-break:break-all">${esc(b.name)}</div>
          <div style="font-size:.72rem;color:var(--muted)">${esc(b.vm || '?')} · ${b.size_gb} GB · ${esc(b.compression)} · ${esc(dt)} ${badge}</div>
        </div>
        <div class="btn-row" style="gap:5px">
          <a class="btn sm" style="text-decoration:none" href="/api/vm/backup/download?path=${encodeURIComponent(b.path)}">Baixar</a>
          <button class="btn sm" onclick='restorePortableBackup(${JSON.stringify(b.path)}, ${JSON.stringify(b.vm || "")})'>Restaurar</button>
          <button class="btn danger sm" onclick='deletePortableBackup(${JSON.stringify(b.path)}, ${JSON.stringify(b.name)})'>✕</button>
        </div>
      </div>`;
    }).join('');
  } catch (e) {
    listEl.innerHTML = '<div class="note" style="font-size:.8rem;color:var(--coral)">Erro ao listar backups.</div>';
  }
}

async function createPortableBackup() {
  const vm = (document.getElementById('bakVmSelect').value || '').trim();
  const dest_dir = (document.getElementById('bakDestSelect').value || '').trim();
  const compression = document.getElementById('bakCompSelect').value;
  const include_opencore = Boolean(document.getElementById('bakIncludeOc').checked);
  if (!vm) return toast('Selecione uma VM.', 'warn');
  if (!(await askConfirm(`Gerar arquivo único de backup para '${vm}'?\nA VM precisa estar desligada.`, false, 'Backup portátil'))) return;
  const r = await fetch('/api/vm/backup', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ vm, dest_dir, compression, include_opencore })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao iniciar backup', 'err');
  toast(d.message || 'Backup iniciado!');
  switchTab('logs');
  refresh();
}

let _restoreCtx = null;

function restorePortableBackup(path, origVm) {
  _restoreCtx = { path, origVm: origVm || 'mac' };
  document.getElementById('restoreSubTxt').textContent = `Use outro nome para clonar sem sobrescrever '${_restoreCtx.origVm}'.`;
  document.getElementById('restoreVmName').value = _restoreCtx.origVm;
  document.getElementById('restoreOverwriteChk').checked = false;
  document.getElementById('restoreBackdrop').classList.add('open');
}

function closeRestoreModal() {
  _restoreCtx = null;
  document.getElementById('restoreBackdrop').classList.remove('open');
}

async function confirmRestorePortableBackup() {
  if (!_restoreCtx) return;
  const target = document.getElementById('restoreVmName').value.trim();
  let overwrite = Boolean(document.getElementById('restoreOverwriteChk').checked);
  if (!target) return toast('Informe o nome da VM de destino.', 'warn');
  const exists = lastVms.some(v => v.name === target);
  if (exists && !overwrite) {
    overwrite = await askConfirm(`A VM '${target}' já existe. Substituir preservando a atual em .bak-*?`, true, 'Restaurar sobre VM existente');
    if (!overwrite) return;
  }
  const { path } = _restoreCtx;
  closeRestoreModal();
  const r = await fetch('/api/vm/backup/restore', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, target_vm: target, overwrite })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao restaurar backup', 'err');
  toast(d.message || 'Restauração iniciada!');
  switchTab('logs');
  refresh();
}

async function deletePortableBackup(path, name) {
  if (!(await askConfirm(`Remover permanentemente o backup '${name}'?`, true, 'Remover backup'))) return;
  const r = await fetch('/api/vm/backup/delete', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao remover backup', 'err');
  toast(d.message || 'Backup removido.');
  loadBackups();
}

function closeEdit() {
  editingVm = null;
  document.getElementById('editBackdrop').classList.remove('open');
}

async function saveEdit() {
  if (!editingVm) return;
  const cpus = parseInt(document.getElementById('editCpus').value, 10);
  const ram_gb = parseInt(document.getElementById('editRam').value, 10);
  const resolution = document.getElementById('editRes').value.trim();
  const borderless = document.getElementById('editBorderless').value === 'true';
  const r = await fetch('/api/vm/update', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ vm: editingVm, cpus, ram_gb, resolution, borderless })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao salvar vm.toml', 'err');
  toast('Configurações da VM salvas!');
  closeEdit();
  refresh();
}

async function ejectInstaller() {
  if (!editingVm) return;
  const r = await fetch('/api/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'eject', vm: editingVm })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao ejetar instalador', 'err');
  toast('Ejetando instalador...');
  closeEdit();
  switchTab('logs');
  refresh();
}

async function resizeDisk() {
  if (!editingVm) return;
  const add_gb = parseInt(document.getElementById('resizeGb').value, 10);
  if (!add_gb || add_gb < 1) return toast('Informe um valor válido em GB.', 'warn');
  if (!(await askConfirm(`Expandir o disco da VM "${editingVm}" em +${add_gb} GB?`, false, 'Expandir disco'))) return;
  const r = await fetch('/api/vm/resize', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ vm: editingVm, add_gb })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao expandir disco', 'err');
  toast(d.message || 'Disco expandido!', 'ok', 5000);
  closeEdit();
  refresh();
}

let eqEnabled = false;
let audioMuted = false;
const EQ_PRESETS = {
  flat: [0, 0, 0, 0, 0],
  notebook: [5, 3, 1, 3, 4],
  bass: [7, 4, 0, 1, 2],
  voice: [-2, 1, 5, 4, 0],
  cinema: [6, 2, -1, 3, 5]
};

function renderSpark(id, vals, maxVal = 100) {
  const el = document.getElementById(id);
  if (!el || !vals || vals.length < 2) { if (el) el.setAttribute('points', ''); return; }
  const w = 320, h = 68, pad = 4;
  const step = w / Math.max(1, vals.length - 1);
  const pts = vals.map((v, i) => {
    const clamped = Math.max(0, Math.min(maxVal, v));
    const x = (i * step).toFixed(1);
    const y = (h - pad - ((clamped / maxVal) * (h - pad * 2))).toFixed(1);
    return `${x},${y}`;
  }).join(' ');
  el.setAttribute('points', pts);
}

async function setQuantum(q) {
  const r = await fetch('/api/audio/latency', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ quantum: q })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao ajustar latência', 'err');
  toast(d.message || `Latência quantum ${q} aplicada!`);
  loadAudio();
}

function fmtDb(v) {
  const n = parseInt(v, 10) || 0;
  return (n > 0 ? '+' : '') + n + ' dB';
}

function applyPreset(name) {
  const vals = EQ_PRESETS[name] || EQ_PRESETS.flat;
  vals.forEach((v, i) => {
    document.getElementById('eq' + i).value = v;
    document.getElementById('eqDb' + i).textContent = fmtDb(v);
  });
  eqEnabled = name !== 'flat';
  document.getElementById('eqToggle').classList.toggle('on', eqEnabled);
}

let micFxEnabled = false;
let micMuted = false;

function toggleEqUi() {
  eqEnabled = !eqEnabled;
  document.getElementById('eqToggle').classList.toggle('on', eqEnabled);
}

function toggleMicFxUi() {
  micFxEnabled = !micFxEnabled;
  document.getElementById('micFxToggle').classList.toggle('on', micFxEnabled);
}

function onMicEngineChange() {
  const eng = document.getElementById('micEngineSelect').value;
  document.getElementById('micWebrtcOpts').style.display = eng === 'webrtc' ? 'flex' : 'none';
  document.getElementById('micLadspaBox').style.display = eng === 'rnnoise' ? 'block' : 'none';
}

async function loadAudio() {
  try {
    const r = await fetch('/api/audio');
    const d = await r.json();
    const pill = document.getElementById('audioStatusPill');
    const txt = document.getElementById('audioStatusTxt');
    if (!d.available) {
      pill.className = 'status-pill err';
      txt.textContent = d.error || 'pactl indisponível';
    } else {
      audioMuted = Boolean(d.muted);
      pill.className = audioMuted ? 'status-pill warn' : 'status-pill ok';
      txt.textContent = audioMuted ? 'Mutado' : 'Ativo';
      document.getElementById('volRange').value = d.volume ?? 100;
      document.getElementById('volVal').textContent = (d.volume ?? 100) + '%';
    }
    const sSel = document.getElementById('sinkSelect');
    sSel.innerHTML = (d.sinks || []).map(s =>
      `<option value="${esc(s.name)}" ${s.default ? 'selected' : ''}>${esc(s.label)}</option>`
    ).join('') || '<option value="">Nenhuma saída</option>';

    const pSel = document.getElementById('profileSelect');
    pSel.innerHTML = (d.profiles || []).map(p =>
      `<option value="${esc(p.card)}||${esc(p.name)}" ${p.active ? 'selected' : ''}>${esc(p.label)}</option>`
    ).join('') || '<option value="">Nenhum perfil</option>';

    const micPill = document.getElementById('micStatusPill');
    const micTxt = document.getElementById('micStatusTxt');
    if (!d.available) {
      micPill.className = 'status-pill err';
      micTxt.textContent = 'Indisponível';
    } else if (!(d.sources || []).length) {
      micPill.className = 'status-pill warn';
      micTxt.textContent = 'Sem microfone';
    } else {
      micMuted = Boolean(d.mic_muted);
      micPill.className = micMuted ? 'status-pill warn' : 'status-pill ok';
      micTxt.textContent = micMuted ? 'Mutado' : 'Ativo';
      document.getElementById('micVolRange').value = d.mic_volume ?? 100;
      document.getElementById('micVolVal').textContent = (d.mic_volume ?? 100) + '%';
    }
    const srcSel = document.getElementById('sourceSelect');
    srcSel.innerHTML = (d.sources || []).map(s =>
      `<option value="${esc(s.name)}" ${s.default ? 'selected' : ''}>${esc(s.label)}</option>`
    ).join('') || '<option value="">Nenhum microfone</option>';

    const plugins = d.plugins || { ladspa: [], lv2: [], vst: [], vst3: [], rnnoise_path: '' };
    const ladspaSel = document.getElementById('micLadspaSelect');
    const ladspaList = plugins.ladspa || [];
    ladspaSel.innerHTML = ladspaList.map(p =>
      `<option value="${esc(p.path)}">${esc(p.name)}</option>`
    ).join('') || '<option value="">Nenhum plugin LADSPA encontrado</option>';

    if (d.mic) {
      micFxEnabled = Boolean(d.mic.enabled);
      document.getElementById('micFxToggle').classList.toggle('on', micFxEnabled);
      document.getElementById('micEngineSelect').value = d.mic.engine || 'webrtc';
      document.getElementById('micNoiseChk').checked = d.mic.noise !== false;
      document.getElementById('micAecChk').checked = Boolean(d.mic.aec);
      document.getElementById('micAgcChk').checked = Boolean(d.mic.agc);
      if (d.mic.ladspa_path) ladspaSel.value = d.mic.ladspa_path;
      else if (plugins.rnnoise_path) ladspaSel.value = plugins.rnnoise_path;
      onMicEngineChange();
    }

    const totalPlugins = (plugins.ladspa || []).length + (plugins.lv2 || []).length + (plugins.vst || []).length + (plugins.vst3 || []).length;
    document.getElementById('pluginTotalBadge').textContent = String(totalPlugins);
    const parts = [];
    if ((plugins.ladspa || []).length) parts.push(`<strong>LADSPA (${plugins.ladspa.length}):</strong> ${plugins.ladspa.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.ladspa.length > 6 ? ' ...' : ''}`);
    if ((plugins.lv2 || []).length) parts.push(`<strong>LV2 (${plugins.lv2.length}):</strong> ${plugins.lv2.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.lv2.length > 6 ? ' ...' : ''}`);
    if ((plugins.vst || []).length) parts.push(`<strong>VST (${plugins.vst.length}):</strong> ${plugins.vst.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.vst.length > 6 ? ' ...' : ''}`);
    if ((plugins.vst3 || []).length) parts.push(`<strong>VST3 (${plugins.vst3.length}):</strong> ${plugins.vst3.slice(0, 6).map(x => esc(x.name)).join(', ')}${plugins.vst3.length > 6 ? ' ...' : ''}`);
    document.getElementById('pluginSummary').innerHTML = parts.length
      ? parts.join('<br>')
      : 'Nenhum plugin LADSPA, LV2, VST ou VST3 encontrado nas pastas padrão (<code>/usr/lib/ladspa</code>, <code>~/.lv2</code>, <code>~/.vst</code>, <code>~/.vst3</code>).';

    if (d.eq) {
      eqEnabled = Boolean(d.eq.enabled);
      document.getElementById('eqToggle').classList.toggle('on', eqEnabled);
      (d.eq.gains || [0,0,0,0,0]).forEach((v, i) => {
        document.getElementById('eq' + i).value = v;
        document.getElementById('eqDb' + i).textContent = fmtDb(v);
      });
    }
    customPresets = d.custom_presets || {};
    renderPresets();
    const curQ = d.quantum || 256;
    document.querySelectorAll('#quantumBtns button').forEach(b => {
      b.classList.toggle('mint', parseInt(b.dataset.q, 10) === curQ);
    });
    const curVk = d.volume_keys_mode || 'macos';
    document.querySelectorAll('#volKeysBtns button').forEach(b => {
      b.classList.toggle('mint', b.dataset.vk === curVk);
    });
  } catch (e) {
    console.error(e);
  }
}

async function setVolumeKeysMode(mode) {
  const r = await fetch('/api/audio/volume-keys', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao alterar teclas de volume', 'err');
  toast(d.message || 'Teclas de volume atualizadas!');
  loadAudio();
}

async function setMicVolume() {
  const volume = parseInt(document.getElementById('micVolRange').value, 10) || 0;
  await fetch('/api/audio/mic/volume', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ volume })
  });
  loadAudio();
}

async function toggleMicMute() {
  await fetch('/api/audio/mic/volume', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ toggle_mute: true })
  });
  loadAudio();
}

async function applySource() {
  const source = document.getElementById('sourceSelect').value;
  if (!source) return;
  const r = await fetch('/api/audio/source', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source })
  });
  const d = await r.json();
  if (!r.ok) toast(d.error || 'Falha ao trocar microfone', 'err');
  else toast('Microfone padrão alterado.');
  loadAudio();
}

async function saveMicFx() {
  const payload = {
    enabled: micFxEnabled,
    engine: document.getElementById('micEngineSelect').value,
    noise: document.getElementById('micNoiseChk').checked,
    aec: document.getElementById('micAecChk').checked,
    agc: document.getElementById('micAgcChk').checked,
    ladspa_path: document.getElementById('micLadspaSelect').value,
  };
  const r = await fetch('/api/audio/mic/fx', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao aplicar filtro de microfone', 'err');
  toast(d.message || 'Filtro de microfone aplicado!');
  setTimeout(loadAudio, 1200);
}

async function setVolume() {
  const volume = parseInt(document.getElementById('volRange').value, 10) || 0;
  await fetch('/api/audio/volume', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ volume })
  });
  loadAudio();
}

async function toggleMute() {
  await fetch('/api/audio/volume', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ toggle_mute: true })
  });
  loadAudio();
}

async function testSound() {
  const r = await fetch('/api/audio/test', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({})
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao testar áudio', 'err');
  toast(d.message || 'Som de teste enviado!');
}

async function applySink() {
  const sink = document.getElementById('sinkSelect').value;
  if (!sink) return;
  const r = await fetch('/api/audio/sink', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sink })
  });
  const d = await r.json();
  if (!r.ok) toast(d.error || 'Falha ao trocar saída', 'err');
  else toast('Saída de áudio alterada.');
  loadAudio();
}

async function applyProfile() {
  const raw = document.getElementById('profileSelect').value;
  if (!raw || !raw.includes('||')) return;
  const [card, profile] = raw.split('||');
  const r = await fetch('/api/audio/profile', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ card, profile })
  });
  const d = await r.json();
  if (!r.ok) toast(d.error || 'Falha ao trocar perfil', 'err');
  else toast('Perfil de áudio aplicado.');
  loadAudio();
}

async function saveEq() {
  const gains = [0,1,2,3,4].map(i => parseInt(document.getElementById('eq' + i).value, 10) || 0);
  const r = await fetch('/api/audio/eq', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: eqEnabled, gains })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao aplicar EQ', 'err');
  toast(d.message || 'Equalização aplicada!');
  setTimeout(loadAudio, 1200);
}

let customPresets = {};
function renderPresets() {
  const row = document.getElementById('presetRow');
  const builtins = [
    ['flat', 'Flat'], ['notebook', 'Notebook'], ['bass', 'Graves'], ['voice', 'Voz'], ['cinema', 'Cinema']
  ].map(([k, lbl]) => `<button class="btn sm" onclick="applyPreset('${k}')">${lbl}</button>`);
  const customs = Object.entries(customPresets).map(([name, vals]) =>
    `<span class="preset-chip" onclick="applyCustomPreset('${esc(name)}')">${esc(name)}<span class="del-x" onclick="event.stopPropagation();deleteCustomPreset('${esc(name)}')">×</span></span>`
  );
  row.innerHTML = builtins.concat(customs).join('');
}

function applyCustomPreset(name) {
  const vals = customPresets[name];
  if (!vals) return;
  vals.forEach((v, i) => {
    document.getElementById('eq' + i).value = v;
    document.getElementById('eqDb' + i).textContent = fmtDb(v);
  });
  eqEnabled = true;
  document.getElementById('eqToggle').classList.toggle('on', true);
}

async function saveCustomPreset() {
  const name = document.getElementById('customPresetName').value.trim();
  if (!name) return toast('Informe um nome para o preset.', 'warn');
  const gains = [0,1,2,3,4].map(i => parseInt(document.getElementById('eq' + i).value, 10) || 0);
  const r = await fetch('/api/audio/eq/preset', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ op: 'save', name, gains })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao salvar preset', 'err');
  customPresets = d.presets || {};
  document.getElementById('customPresetName').value = '';
  renderPresets();
  toast(`Preset "${name}" salvo!`);
}

async function deleteCustomPreset(name) {
  const r = await fetch('/api/audio/eq/preset', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ op: 'delete', name })
  });
  const d = await r.json();
  if (r.ok) { customPresets = d.presets || {}; renderPresets(); }
}

function renderLaptopCard(bat, th, tele) {
  const hasBat = bat && bat.present;
  const wrapChip = document.getElementById('chipBatWrap');
  wrapChip.style.display = hasBat ? 'inline-flex' : 'none';
  if (hasBat) {
    document.getElementById('chipBat').textContent = `${bat.pct}%${bat.ac_online ? ' ⚡' : ''}`;
  }

  const card = document.getElementById('laptopCard');
  card.style.display = 'block';

  // Dedicated GPU telemetry (NVIDIA / AMD / Intel iGPU)
  const gpus = (tele && Array.isArray(tele.gpus)) ? tele.gpus : [];
  const gpu = gpus[0] || null;
  const gpuBox = document.getElementById('gpuTeleBox');
  if (gpuBox) {
    if (gpu) {
      gpuBox.style.display = 'block';
      document.getElementById('gpuTeleName').textContent = gpu.name || 'GPU';
      const utilTrack = document.getElementById('gpuUtilTrack');
      const utilFill = document.getElementById('gpuUtilFill');
      const utilTxt = document.getElementById('gpuTeleUtilTxt');
      if (gpu.util_pct !== null && gpu.util_pct !== undefined) {
        utilTxt.textContent = `${gpu.util_pct}%`;
        utilTrack.style.display = 'block';
        utilFill.style.width = Math.max(2, Math.min(100, gpu.util_pct)) + '%';
        utilFill.className = 'stripe-fill ' + (gpu.util_pct >= 85 ? 'coral' : (gpu.util_pct >= 55 ? '' : 'mint'));
      } else if (gpu.freq_ratio_pct !== null && gpu.freq_ratio_pct !== undefined) {
        utilTxt.textContent = `${gpu.clock_mhz || 0} MHz`;
        utilTrack.style.display = 'block';
        utilFill.style.width = Math.max(2, Math.min(100, gpu.freq_ratio_pct)) + '%';
        utilFill.className = 'stripe-fill mint';
      } else {
        utilTxt.textContent = gpu.vendor ? gpu.vendor.toUpperCase() : 'GPU';
        utilTrack.style.display = 'none';
      }

      const vramRow = document.getElementById('gpuVramRow');
      if (gpu.vram_total_mb) {
        vramRow.style.display = 'block';
        const usedGb = (gpu.vram_used_mb / 1024).toFixed(1);
        const totGb = (gpu.vram_total_mb / 1024).toFixed(1);
        document.getElementById('gpuVramTxt').textContent = `${usedGb} / ${totGb} GB (${gpu.vram_pct || 0}%)`;
        const vf = document.getElementById('gpuVramFill');
        vf.style.width = Math.max(2, Math.min(100, gpu.vram_pct || 0)) + '%';
        vf.className = 'stripe-fill ' + ((gpu.vram_pct || 0) >= 85 ? 'coral' : ((gpu.vram_pct || 0) >= 65 ? '' : 'mint'));
      } else {
        vramRow.style.display = 'none';
      }

      const chips = [];
      if (gpu.temp_c !== null && gpu.temp_c !== undefined) chips.push(`Temp ${gpu.temp_c}°C`);
      if (gpu.power_w !== null && gpu.power_w !== undefined) {
        chips.push(gpu.power_limit_w ? `${gpu.power_w} / ${gpu.power_limit_w} W` : `${gpu.power_w} W`);
      }
      if (gpu.clock_mhz) chips.push(gpu.max_clock_mhz ? `Core ${gpu.clock_mhz}/${gpu.max_clock_mhz} MHz` : `Core ${gpu.clock_mhz} MHz`);
      if (gpu.mem_clock_mhz) chips.push(`Mem ${gpu.mem_clock_mhz} MHz`);
      if (gpu.fan_pct !== null && gpu.fan_pct !== undefined) chips.push(`Fan ${gpu.fan_pct}%`);
      if (gpu.fan_rpm !== null && gpu.fan_rpm !== undefined) chips.push(`Fan ${gpu.fan_rpm} RPM`);
      document.getElementById('gpuMetricChips').innerHTML = chips.map(c => `<span class="hw-chip">${esc(c)}</span>`).join('');
    } else {
      gpuBox.style.display = 'none';
    }
  }

  // CPU clock/governor/EPP & Swap/ZRAM chips
  const cpuBox = document.getElementById('cpuSysBox');
  if (cpuBox) {
    const cChips = [];
    const cpu = tele && tele.cpu ? tele.cpu : null;
    if (cpu) {
      if (cpu.avg_mhz) cChips.push(`CPU ${cpu.avg_mhz} MHz`);
      if (cpu.governor) cChips.push(`Gov ${cpu.governor}`);
      if (cpu.epp) cChips.push(`EPP ${cpu.epp}`);
      if (cpu.boost !== null && cpu.boost !== undefined) cChips.push(cpu.boost ? 'Boost ON' : 'Boost OFF');
    }
    const sw = tele && tele.swap ? tele.swap : null;
    if (sw && sw.swap_total_gb > 0) {
      cChips.push(`Swap ${sw.swap_used_gb}/${sw.swap_total_gb} GB`);
    }
    if (sw && sw.zram_orig_mb !== null && sw.zram_compr_mb !== null && sw.zram_orig_mb > 0) {
      cChips.push(`zram ${sw.zram_compr_mb}→${sw.zram_orig_mb} MB`);
    }
    cpuBox.innerHTML = cChips.map(c => `<span class="hw-chip">${esc(c)}</span>`).join('');
  }

  const batPill = document.getElementById('batPill');
  const batSec = document.getElementById('batSection');
  if (batPill) batPill.style.display = hasBat ? 'inline-flex' : 'none';
  batSec.style.display = hasBat ? 'block' : 'none';
  if (hasBat) {
    document.getElementById('batPctTxt').textContent = `${bat.pct}%`;
    document.getElementById('batHealth').textContent = bat.health_pct ? `Saúde ${bat.health_pct}%` : '';
    const stTxt = document.getElementById('batStatusTxt');
    const stMap = {
      'Charging': 'Carregando',
      'Discharging': 'Na bateria',
      'Full': 'Completa',
      'Not charging': 'Tomada'
    };
    stTxt.textContent = stMap[bat.status] || bat.status || (bat.ac_online ? 'Tomada' : 'Bateria');
    batPill.className = bat.pct <= 20 && !bat.ac_online ? 'status-pill err' : (bat.ac_online ? 'status-pill ok' : 'status-pill warn');
    const stripe = document.getElementById('batStripe');
    stripe.style.width = bat.pct + '%';
    stripe.className = 'stripe-fill ' + (bat.pct <= 20 ? 'coral' : (bat.pct <= 45 ? '' : 'mint'));
    const pTxt = document.getElementById('batPowerTxt');
    if (pTxt) pTxt.textContent = bat.power_watts != null ? `${bat.ac_online ? 'Entrada' : 'Consumo'}: ${bat.power_watts} W` : '';
    const cyTxt = document.getElementById('batCyclesTxt');
    if (cyTxt) cyTxt.textContent = bat.cycles != null ? `${bat.cycles} ciclos` : '';
    const limBox = document.getElementById('batLimitBox');
    limBox.style.display = bat.charge_limit !== null ? 'block' : 'none';
    if (bat.charge_limit !== null) {
      document.getElementById('laptopSub').textContent = `Limite atual: ${bat.charge_limit}%`;
    }
  } else {
    document.getElementById('laptopSub').textContent = gpu ? 'GPU, ventoinhas e sensores do host' : 'Telemetria dedicada do host';
  }

  const fans = (tele && Array.isArray(tele.fans)) ? tele.fans : [];
  const rpmTxt = document.getElementById('fanRpmTxt');
  if (fans.length) {
    rpmTxt.textContent = `${fans.length} ventoinha${fans.length > 1 ? 's' : ''}`;
  } else {
    rpmTxt.textContent = (th && th.fan_rpm !== null) ? `${th.fan_rpm} RPM` : 'Auto (EC)';
  }
  const fansList = document.getElementById('fansList');
  if (fansList) {
    fansList.innerHTML = fans.map(f => `<span class="hw-chip">${esc(f.label)}: ${f.rpm} RPM</span>`).join('');
  }
  const sensors = (tele && Array.isArray(tele.sensors)) ? tele.sensors : [];
  const sensorsList = document.getElementById('sensorsList');
  if (sensorsList) {
    sensorsList.innerHTML = sensors.slice(0, 6).map(s => {
      const cls = s.temp_c >= 82 ? ' hot' : (s.temp_c >= 68 ? ' warm' : '');
      return `<span class="hw-chip${cls}">${esc(s.label)} ${s.temp_c}°C</span>`;
    }).join('');
  }
  const pBtns = document.getElementById('profileBtns');
  const note = document.getElementById('thermalNote');
  const noteTxt = document.getElementById('thermalNoteTxt');
  const lblMap = {
    'low-power': 'Silencioso',
    'quiet': 'Silencioso',
    'balanced': 'Balanceado',
    'balanced-performance': 'Bal. Perf.',
    'performance': 'Performance'
  };
  if (th && th.choices && th.choices.length) {
    pBtns.innerHTML = th.choices.map(ch =>
      `<button class="btn sm ${ch === th.profile ? 'mint' : ''}" onclick="setThermalProfile('${esc(ch)}')">${esc(lblMap[ch] || ch)}</button>`
    ).join('');
    note.style.display = 'none';
  } else {
    pBtns.innerHTML = '';
    note.style.display = hasBat ? 'flex' : 'none';
    if (hasBat) {
      noteTxt.innerHTML = 'A BIOS deste equipamento não expõe controle direto da ventoinha via <code>platform_profile</code>. Rode <code>scripts/enable-laptop-controls.sh</code> para verificar/liberar.';
    }
  }
}

async function setThermalProfile(profile) {
  const r = await fetch('/api/power/profile', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profile })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao mudar perfil térmico', 'err');
  toast(`Perfil térmico: ${profile}`);
  refresh();
}

async function setBatLimit(limit) {
  const r = await fetch('/api/battery/limit', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ limit })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao definir limite de carga', 'err');
  toast(`Limite de carga definido para ${limit}%.`);
  refresh();
}

let autostartEnabled = false;
let autoCliEnabled = false;
let bootVmName = 'mac';
async function toggleAutostart() {
  const target = !autostartEnabled;
  const r = await fetch('/api/autostart', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: target })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao alterar autostart', 'err');
  toast(target ? 'Autostart ativado.' : 'Autostart desativado.', target ? 'ok' : 'warn');
  refresh();
}

async function toggleAutoCli() {
  const target = !autoCliEnabled;
  const r = await fetch('/api/auto-cli', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: target })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao alterar auto-CLI', 'err');
  toast(target ? 'Auto-CLI ativada.' : 'Auto-CLI desativada.', target ? 'ok' : 'warn');
  refresh();
}

async function hostPower(mode) {
  const label = mode === 'poweroff' ? 'DESLIGAR' : 'REINICIAR';
  if (!(await askConfirm(`Tem certeza que deseja ${label} o host Debian?`, true, 'Energia do host'))) return;
  const r = await fetch('/api/host/power', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha no comando de energia', 'err');
  toast(d.message || 'Comando enviado.', 'warn', 5000);
}

const IS_KIOSK = new URLSearchParams(location.search).get('kiosk') === '1';
if (IS_KIOSK) {
  const kb = document.getElementById('kioskExitBtn');
  if (kb) kb.style.display = 'inline-flex';
}

async function setBootMode(mode) {
  const r = await fetch('/api/boot-mode', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Erro ao salvar modo de boot', 'err');
  toast(`Modo de boot alterado para: ${mode}`);
  refresh();
}

async function runVmAction(action, vm) {
  if (action === 'start' && IS_KIOSK) {
    toast(`Abrindo "${vm}" em tela cheia...`);
    setTimeout(() => { window.location.href = `reimsbox://launch-vm/${encodeURIComponent(vm)}`; }, 150);
    return;
  }
  const r = await fetch('/api/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, vm })
  });
  const d = await r.json();
  if (!r.ok) toast(d.error || 'Falha', 'err');
  else toast(action === 'start' ? `Iniciando "${vm}"...` : `Parando "${vm}"...`);
  refresh();
}

async function runAction(action) {
  const r = await fetch('/api/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action })
  });
  const d = await r.json();
  if (!r.ok) toast(d.error || 'Falha', 'err');
  else toast(`Executando ${action}...`);
  refresh();
}

async function createVm() {
  const vm = document.getElementById('vmName').value.trim() || 'mac';
  const cpus = parseInt(document.getElementById('cpus').value, 10) || 6;
  const ram_gb = parseInt(document.getElementById('ramGb').value, 10) || 10;
  const disk_gb = parseInt(document.getElementById('diskGb').value, 10) || 80;
  const r = await fetch('/api/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'create', vm, macos: selectedOs, cpus, ram_gb, disk_gb })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao criar VM', 'err');
  toast(`Criando VM "${vm}" (${selectedOs})...`);
  switchTab('logs');
  refresh();
}

async function refresh() {
  try {
    const r = await fetch('/api/status');
    if (r.status === 401) {
      await loadAuthPromptInfo();
      document.getElementById('lockOverlay').classList.add('open');
      return;
    }
    document.getElementById('lockOverlay').classList.remove('open');
    const d = await r.json();

    lastVms = d.vms || [];
    bootVmName = d.boot_vm || 'mac';
    const wlSel = document.getElementById('wlVmSelect');
    if (wlSel && !wlSel.options.length && lastVms.length) {
      wlSel.innerHTML = lastVms.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
    }
    const fwdSel = document.getElementById('fwdVmSelect');
    if (fwdSel && !fwdSel.options.length && lastVms.length) {
      fwdSel.innerHTML = lastVms.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
    }
    const bakSel = document.getElementById('bakVmSelect');
    if (bakSel && !bakSel.options.length && lastVms.length) {
      bakSel.innerHTML = lastVms.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join('');
    }
    const pinOn = Boolean(d.pin_enabled);
    const authInfo = d.auth || {};
    const stTxtEl = document.getElementById('pinStatusTxt');
    if (stTxtEl) {
      stTxtEl.textContent = pinOn
        ? (authInfo.mode === 'password' ? `Usuário "${authInfo.username}" + Senha ativos` : 'PIN ativado (protegido)')
        : 'Sem autenticação configurada';
    }
    document.getElementById('removePinBtn').style.display = pinOn ? 'inline-flex' : 'none';
    const loBtn = document.getElementById('logoutBtn');
    if (loBtn) loBtn.style.display = pinOn ? 'inline-flex' : 'none';
    if (d.temps && d.temps.summary) {
      document.getElementById('chipTemp').textContent = d.temps.summary;
    }
    if (d.health) {
      document.getElementById('healthRow').innerHTML = d.health.map(h =>
        `<span class="status-pill ${h.ok ? 'ok' : 'err'}" style="padding:4px 10px;font-size:.73rem"><span class="dot"></span>${esc(h.label)}</span>`
      ).join('');
    }
    if (d.history) {
      renderSpark('sparkCpu', d.history.cpu, 100);
      renderSpark('sparkRam', d.history.ram, 100);
      renderSpark('sparkTemp', d.history.temp, 105);
    }
    renderLaptopCard(d.battery, d.thermal, d.telemetry);
    const runningCnt = lastVms.filter(v => v.running).length;
    const stoppedCnt = lastVms.length - runningCnt;

    document.getElementById('cntAll').textContent = lastVms.length;
    document.getElementById('cntRun').textContent = runningCnt;
    document.getElementById('cntStop').textContent = stoppedCnt;
    document.getElementById('chipActive').textContent = `${runningCnt}/${lastVms.length}`;
    document.getElementById('chipRam').textContent = `${d.ram.pct}%`;
    document.getElementById('chipDisk').textContent = `${d.disk.pct}%`;
    document.getElementById('chipKernel').textContent = String(d.kernel).split('-')[0];
    document.getElementById('chipEngine').textContent = d.reims_available ? 'reims-ctl' : 'ausente';
    document.getElementById('chipEngineDot').style.background = d.reims_available ? 'var(--mint)' : 'var(--coral)';
    document.getElementById('sideDot').className = d.reims_available ? 'engine-dot ok' : 'engine-dot err';
    const sLbl = document.getElementById('sideStatusLbl');
    if (sLbl) sLbl.textContent = d.reims_available ? 'reims-ctl pronto' : 'reims-ctl ausente';

    const modelStr = d.host_model ? `${d.host_model} · ` : '';
    const mdnsStr = d.mdns_host ? ` (${d.mdns_host})` : '';
    document.getElementById('heroHost').textContent = `${d.hostname}${mdnsStr}`;
    document.getElementById('heroGpu').textContent = `${modelStr}${d.gpu_name || 'GPU N/D'} · ${d.cpu_count} threads`;
    autostartEnabled = Boolean(d.autostart);
    autoCliEnabled = Boolean(d.auto_cli);
    document.getElementById('autostartToggle').classList.toggle('on', autostartEnabled);
    document.getElementById('autoCliToggle').classList.toggle('on', autoCliEnabled);
    const curBm = d.boot_mode || 'cli';
    document.querySelectorAll('#bootModeBtns button').forEach(b => {
      b.classList.toggle('mint', b.dataset.bm === curBm);
    });
    if (d.recommendation) {
      document.getElementById('hwTip').innerHTML =
        `<strong>Recomendado para este hardware:</strong> ${esc(d.recommendation.cpus)} CPUs · ${esc(d.recommendation.ram_gb)} GB RAM · ${esc(d.recommendation.os_note)}`;
    }

    // RAM striped bar
    if (d.ram && d.ram.total_mib) {
      hostTotalRamMib = Number(d.ram.total_mib);
    } else if (d.ram && d.ram.total_gb) {
      hostTotalRamMib = Math.round(Number(d.ram.total_gb) * 1024);
    }
    document.getElementById('ramMeta').textContent = `${d.ram.used_gb} / ${d.ram.total_gb} GB`;
    document.getElementById('ramPctText').textContent = `${d.ram.pct}%`;
    document.getElementById('ramFreeText').textContent = `${d.ram.free_gb} GB livres`;
    document.getElementById('loadText').textContent = `Load: ${d.load_avg}`;
    const stripe = document.getElementById('ramStripe');
    stripe.style.width = d.ram.pct + '%';
    stripe.className = 'stripe-fill' + (d.ram.pct >= 85 ? ' coral' : (d.ram.pct < 55 ? ' mint' : ''));

    // CPU arc gauge (based on 1-min load / cpu_count)
    const load1 = parseFloat(String(d.load_avg).split('/')[0]) || 0;
    const cpuPct = Math.min(100, Math.round((load1 / Math.max(1, d.cpu_count)) * 100));
    const tcVal = document.getElementById('teleCpuVal');
    if (tcVal) {
      tcVal.textContent = `${cpuPct}%`;
      document.getElementById('teleCpuSub').textContent = `${d.cpu_count} threads · load ${load1.toFixed(2)}`;
      document.getElementById('teleRamVal').textContent = `${d.ram.pct}%`;
      document.getElementById('teleRamSub').textContent = `${d.ram.used_gb}/${d.ram.total_gb} GB`;
      document.getElementById('teleDiskVal').textContent = `${d.disk.pct}%`;
      document.getElementById('teleDiskSub').textContent = `${d.disk.free_gb} GB livres`;
      const tSum = (d.temps && d.temps.summary) ? d.temps.summary : 'N/D';
      document.getElementById('teleTempVal').textContent = tSum;
      const tSub = d.temps && d.temps.gpu_c != null ? `GPU ${d.temps.gpu_c}°C` : (d.temps && d.temps.cpu_c != null ? `CPU ${d.temps.cpu_c}°C` : 'Sensores');
      document.getElementById('teleTempSub').textContent = tSub;
    }
    document.getElementById('cpuArc').style.strokeDashoffset = String(235 - (235 * cpuPct / 100));
    const angle = -112 + (224 * cpuPct / 100);
    document.getElementById('cpuNeedle').setAttribute('transform', `rotate(${angle} 80 86)`);
    document.getElementById('cpuGaugeVal').textContent = `${cpuPct}%`;
    const cpuBadge = document.getElementById('cpuBadge');
    if (cpuPct >= 80) { cpuBadge.className = 'mini-badge err'; cpuBadge.textContent = 'Alto'; }
    else if (cpuPct >= 50) { cpuBadge.className = 'mini-badge'; cpuBadge.textContent = 'Médio'; }
    else { cpuBadge.className = 'mini-badge ok'; cpuBadge.textContent = 'OK'; }

    // Liquid disk gauge
    document.getElementById('liquidFill').style.height = Math.max(10, Math.min(92, d.disk.pct)) + '%';
    document.getElementById('diskFreeNum').textContent = `${d.disk.free_gb} GB`;
    document.getElementById('diskTotalSub').textContent = `de ${d.disk.total_gb} GB`;
    const dBadge = document.getElementById('diskBadge');
    dBadge.textContent = `${d.disk.pct}%`;
    dBadge.className = d.disk.pct >= 85 ? 'mini-badge err' : (d.disk.pct < 60 ? 'mini-badge ok' : 'mini-badge');
    const lowBox = document.getElementById('lowDiskAlert');
    if (d.disk.free_gb > 0 && d.disk.free_gb < 20) {
      lowBox.style.display = 'flex';
      document.getElementById('lowDiskTxt').innerHTML = `<strong>Pouco espaço em disco:</strong> apenas ${d.disk.free_gb} GB livres. Considere remover snapshots antigos.`;
    } else {
      lowBox.style.display = 'none';
    }

    if (!slidersInit && d.cpu_count) {
      slidersInit = true;
      const cEl = document.getElementById('cpus');
      const rEl = document.getElementById('ramGb');
      cEl.max = Math.max(2, d.cpu_count);
      const recC = Math.min(6, Math.max(2, Math.floor(d.cpu_count / 2)));
      cEl.value = recC;
      document.getElementById('cpusVal').textContent = recC + ' CPUs';

      rEl.max = Math.max(4, Math.floor(d.ram.total_gb));
      const recR = Math.min(12, Math.max(4, Math.floor(d.ram.total_gb * 0.65)));
      rEl.value = recR;
      document.getElementById('ramVal').textContent = recR + ' GB';
      updateRamSafetyUi('create');
    }

    renderAllVms();
    const obCard = document.getElementById('onboardingCard');
    if (obCard) obCard.style.display = lastVms.length === 0 ? 'block' : 'none';
    document.getElementById('vmRaw').textContent = d.vm_list || 'Nenhuma VM listada.';
    document.getElementById('logOut').textContent = d.log || 'Nenhum log ainda.';

    const pill = document.getElementById('taskBadge');
    const txt = document.getElementById('taskText');
    if (d.task.running) {
      pill.className = 'status-pill warn';
      txt.textContent = d.task.name;
    } else if (d.task.exit_code === 0) {
      pill.className = 'status-pill ok';
      txt.textContent = `OK: ${d.task.name}`;
    } else if (d.task.exit_code !== null) {
      pill.className = 'status-pill err';
      txt.textContent = `Erro (${d.task.exit_code})`;
    } else {
      pill.className = 'status-pill';
      txt.textContent = 'Ocioso';
    }
  } catch (e) {
    console.error(e);
  }
}

let updateNotified = false;
let lastRollbackInfo = null;
async function checkUpdate(force = false) {
  try {
    const r = await fetch('/api/system/update-check' + (force ? '?force=1' : ''));
    if (!r.ok) return;
    const d = await r.json();
    const verEl = document.getElementById('sysVersionTxt');
    const updBadge = document.getElementById('updBadge');
    const rbBtn = document.getElementById('rollbackBtn');
    lastRollbackInfo = d.rollback || null;
    if (rbBtn) {
      if (lastRollbackInfo && lastRollbackInfo.available) {
        rbBtn.style.display = 'inline-flex';
        rbBtn.textContent = `Voltar (${lastRollbackInfo.short || 'anterior'})`;
        rbBtn.title = lastRollbackInfo.subject ? `Reverter para ${lastRollbackInfo.short}: ${lastRollbackInfo.subject}` : 'Reverter última atualização';
      } else {
        rbBtn.style.display = 'none';
      }
    }
    if (verEl) {
      verEl.textContent = d.is_git
        ? `Commit ${d.current}` + (d.available ? ` · ${d.behind} atualização(ões) disponível(is)` : ' · Atualizado')
        : 'Instalação manual (clone via Git para atualizar pelo painel)';
    }
    if (updBadge) updBadge.style.display = d.available ? 'inline-flex' : 'none';
    if (d.available && (!updateNotified || force)) {
      updateNotified = true;
      toast(`Atualização disponível (${d.behind} commit${d.behind > 1 ? 's' : ''}): ${d.latest_msg || 'nova versão'}`, 'warn', 6500);
    } else if (force && d.is_git && !d.available) {
      toast('ReimsBox já está na última versão!');
    }
  } catch (e) { console.error(e); }
}

async function runReimsRollback() {
  const shortSha = (lastRollbackInfo && lastRollbackInfo.short) || 'anterior';
  const subj = (lastRollbackInfo && lastRollbackInfo.subject) ? `\n(${lastRollbackInfo.subject})` : '';
  if (!(await askConfirm(`Voltar o ReimsBox para a versão ${shortSha}?${subj}`, true, 'Voltar versão anterior'))) return;
  const r = await fetch('/api/system/rollback', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao iniciar rollback', 'err');
  toast(d.message || 'Voltando versão...', 'warn', 6000);
  setTimeout(() => location.reload(), 5500);
}

async function runReimsUpdate(withReims = false) {
  if (withReims && !(await askConfirm('Atualizar o ReimsBox e também o motor reims-ctl (modo automático)?', false, 'Atualizar reims-ctl'))) return;
  const r = await fetch('/api/system/update', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ with_reims: withReims })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao iniciar atualização', 'err');
  toast(d.message || 'Atualizando ReimsBox...', 'warn', 6000);
  setTimeout(() => location.reload(), 5500);
}

async function loadReimsEngine(checkRemote = false, force = false) {
  const verEl = document.getElementById('reimsEngineVerTxt');
  const remEl = document.getElementById('reimsEngineRemoteTxt');
  if (!verEl || !remEl) return;
  try {
    const qs = force ? '?force=1' : (checkRemote ? '?check=1' : '');
    const r = await fetch('/api/system/reims-engine' + qs);
    if (!r.ok) return;
    const d = await r.json();
    const modeLbl = {
      prebuilt: `Pré-compilado (${d.channel || 'stable'})`,
      source: `Compilado no host${d.source_commit ? ' · ' + d.source_commit : ''}`,
      external: 'Binário no PATH',
      missing: 'Não instalado',
    };
    verEl.textContent = `${modeLbl[d.active_mode] || d.active_mode} · ${d.version || 'N/D'}`;
    const rem = d.remote || {};
    const parts = [];
    if (rem.stable) parts.push(`Estável: <strong>${esc(rem.stable)}</strong>`);
    if (rem.nightly) parts.push(`Nightly: <strong>${esc(rem.nightly)}</strong>`);
    if (rem.master) parts.push(`Master: <strong>${esc(rem.master)}</strong>`);
    if (parts.length) {
      remEl.innerHTML = parts.join(' · ');
    } else if (checkRemote || force) {
      remEl.textContent = 'Não foi possível consultar o GitHub agora (verifique a rede).';
    }
    if (force && parts.length) toast('Versões do reims-vgpu atualizadas!');
  } catch (e) {
    verEl.textContent = 'Erro ao ler estado do reims-ctl.';
  }
}

async function updateReimsEngine(mode) {
  const msgs = {
    stable: 'Baixar/atualizar o binário pré-compilado estável (weekly) do reims-ctl?',
    nightly: 'Baixar/atualizar o binário pré-compilado nightly do reims-ctl (inclui correções mais recentes)?',
    source: 'Clonar/atualizar ~/.local/src/reims-vgpu (master) e compilar reims-ctl + QEMU direto no host? Pode levar vários minutos e usar bastante CPU/RAM.',
  };
  if (!(await askConfirm(msgs[mode] || msgs.stable, false, 'Atualizar reims-ctl'))) return;
  const r = await fetch('/api/system/reims-engine/update', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode })
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao iniciar atualização do reims-ctl', 'err');
  toast(d.message || 'Atualização do reims-ctl iniciada!');
  switchTab('logs');
  refresh();
}

refresh();
loadGpuIcds();
loadDisplay();
loadSetupState();
loadVmWireless();
let _autoMacTriggered = false;
let _autoMacInfo = null;

async function loadAutoMacosOnboarding() {
  const card = document.getElementById('autoMacosCard');
  if (!card) return;
  try {
    const r = await fetch('/api/onboarding/macos');
    if (r.status === 401 || !r.ok) return;
    const d = await r.json();
    _autoMacInfo = d;
    if (!d.present || d.status === 'dismissed') {
      card.style.display = 'none';
      return;
    }
    card.style.display = 'block';
    const osLabel = d.macos === 'tahoe' ? 'macOS Tahoe (26)' : 'macOS Sequoia (15)';
    document.getElementById('autoMacTitle').textContent = `Auto-macOS: ${osLabel}`;
    document.getElementById('autoMacSub').textContent =
      `VM '${d.vm_name}' · ${d.cpus} CPUs · ${d.ram_gb} GB RAM · ${d.disk_gb} GB disco`;
    const badge = document.getElementById('autoMacBadge');
    const pill = document.getElementById('autoMacPill');
    const startBtn = document.getElementById('autoMacStartBtn');
    const launchBtn = document.getElementById('autoMacLaunchBtn');
    const ejectBtn = document.getElementById('autoMacEjectBtn');
    const chk = document.getElementById('autoMacChecklist');

    if (d.vm_exists) {
      badge.textContent = d.status === 'launched' ? 'No Recovery' : 'Pronta p/ instalar';
      pill.className = 'status-pill ok';
      startBtn.style.display = 'none';
      launchBtn.style.display = 'inline-flex';
      ejectBtn.style.display = 'inline-flex';
      chk.style.display = 'block';
    } else if (d.status === 'creating') {
      badge.textContent = 'Baixando / Criando...';
      pill.className = 'status-pill warn';
      startBtn.style.display = 'none';
      launchBtn.style.display = 'none';
      ejectBtn.style.display = 'none';
      chk.style.display = 'none';
    } else {
      badge.textContent = d.reims_available ? 'Pendente' : 'Aguardando reims-ctl';
      pill.className = 'status-pill warn';
      startBtn.style.display = d.reims_available ? 'inline-flex' : 'none';
      launchBtn.style.display = 'none';
      ejectBtn.style.display = 'none';
      chk.style.display = 'none';
      if (d.auto_create && d.reims_available && !_autoMacTriggered) {
        _autoMacTriggered = true;
        await startAutoMacos(true);
      }
    }
  } catch (e) { /* ignore */ }
}

async function startAutoMacos(auto = false) {
  const r = await fetch('/api/onboarding/macos/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await r.json();
  if (!r.ok) {
    if (!auto) toast(d.error || 'Falha ao iniciar criação da VM', 'err');
    return;
  }
  toast(d.message || 'Criando VM macOS automaticamente...', 'ok', 5500);
  if (!auto) switchTab('logs');
  loadAutoMacosOnboarding();
  refresh();
}

async function launchAutoMacos() {
  const r = await fetch('/api/onboarding/macos/launch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao iniciar VM', 'err');
  toast(d.message || 'Abrindo macOS Recovery!');
  loadAutoMacosOnboarding();
}

async function ejectAutoMacos() {
  if (!_autoMacInfo || !_autoMacInfo.vm_name) return;
  const r = await fetch('/api/action', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'eject', vm: _autoMacInfo.vm_name }),
  });
  const d = await r.json();
  if (!r.ok) return toast(d.error || 'Falha ao ejetar instalador', 'err');
  toast('Instalador ejetado! Reinicie a VM se necessário.');
}

async function dismissAutoMacos() {
  await fetch('/api/onboarding/macos/dismiss', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  document.getElementById('autoMacosCard').style.display = 'none';
}

loadVmForwards();
loadSecurityStatus();
loadBackups();
loadAutoMacosOnboarding();
checkUpdate(false);
loadReimsEngine(false);
startTimer();
