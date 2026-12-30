let curStep = 1;
let maxUnlockedStep = 1;
let sysInfo = null;
let disks = [];
let selectedMode = 'free_space';
let selectedDiskPath = '';
let selectedGapStart = null;
let selectedMacos = 'sequoia';
let progTimer = null;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

function hideSplash() {
  const sp = document.getElementById('splashScreen');
  if (sp) sp.classList.add('hidden');
}

function setFontScale(scale) {
  document.documentElement.style.setProperty('--scale', String(scale));
}

function toggleContrast() {
  const on = document.body.classList.toggle('high-contrast');
  document.getElementById('contrastBtn').setAttribute('aria-pressed', on ? 'true' : 'false');
}

function showErr(msg) {
  const el = document.getElementById('errBox');
  if (!msg) { el.style.display = 'none'; el.textContent = ''; return; }
  el.textContent = msg;
  el.style.display = 'block';
}

function openPoweroffModal() {
  document.getElementById('powerModal').classList.add('open');
}

function closePoweroffModal() {
  document.getElementById('powerModal').classList.remove('open');
}

async function doPoweroff() {
  closePoweroffModal();
  const r = await fetch('/api/poweroff', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await r.json();
  showErr(d.message || 'Desligando...');
}

function validateStep(step) {
  if (step === 1) {
    const isOnline = Boolean(sysInfo && sysInfo.online);
    const offlineOk = Boolean(document.getElementById('offlineOkChk')?.checked);
    const isDryRun = Boolean(sysInfo && sysInfo.dry_run);
    if (!isOnline && !offlineOk && !isDryRun) {
      return 'Conecte a uma rede Wi-Fi/cabo ou marque "Continuar sem internet agora (modo offline)".';
    }
    return '';
  }
  if (step === 2) {
    if (!disks.length) {
      if (sysInfo && sysInfo.dry_run) return '';
      return 'Nenhum disco disponível foi detectado.';
    }
    const disk = disks.find(d => d.path === selectedDiskPath);
    if (!disk) return 'Selecione um disco para instalar.';
    if (selectedMode === 'free_space') {
      if (!disk.can_free_space || selectedGapStart === null) {
        return 'Este disco não tem espaço não alocado (>= 30 GB). Escolha outro disco ou modo.';
      }
    } else if (selectedMode === 'whole_disk') {
      if (!disk.is_empty) {
        const chk = Boolean(document.getElementById('wipeChk')?.checked);
        const typed = (document.getElementById('wipeNameInp')?.value || '').trim();
        if (!chk) return 'Marque a confirmação de apagamento do disco.';
        if (typed !== disk.name) return `Digite exatamente "${disk.name}" para confirmar.`;
      }
    } else if (selectedMode === 'manual') {
      const rootPart = document.getElementById('manRoot')?.value || '';
      if (!rootPart) return 'Selecione a partição raiz (/) no modo manual.';
    }
    return '';
  }
  if (step === 3) {
    const full = document.getElementById('accFullname').value.trim();
    const user = document.getElementById('accUser').value.trim();
    const p1 = document.getElementById('accPass').value;
    const p2 = document.getElementById('accPass2').value;
    const host = document.getElementById('accHost').value.trim();
    if (!full) return 'Informe o nome completo.';
    if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(user)) return 'Usuário inválido (use letras minúsculas, números, _ ou -).';
    if (p1.length < 4) return 'A senha precisa ter pelo menos 4 caracteres.';
    if (p1 !== p2) return 'As senhas não conferem.';
    if (!/^[a-zA-Z0-9][a-zA-Z0-9-]{0,62}$/.test(host)) return 'Nome do computador (hostname) inválido.';
    return '';
  }
  if (step === 4) {
    if (!['sequoia', 'tahoe', 'later'].includes(selectedMacos)) {
      return 'Escolha uma opção de macOS para continuar.';
    }
    return '';
  }
  return '';
}

function updateStepControls() {
  document.querySelectorAll('.step-pill').forEach(b => {
    const sn = Number(b.dataset.step);
    b.classList.toggle('active', sn === curStep);
    b.classList.toggle('done', sn < curStep);
    b.disabled = sn > maxUnlockedStep;
  });
  document.getElementById('prevBtn').style.visibility = curStep === 1 ? 'hidden' : 'visible';
  document.getElementById('nextBtn').style.display = curStep < 5 ? 'inline-flex' : 'none';
  document.getElementById('installBtn').style.display = curStep === 5 ? 'inline-flex' : 'none';
}

function goStep(n) {
  if (n < 1 || n > 5) return;
  if (n > maxUnlockedStep) {
    showErr('Conclua a etapa atual e clique em "Continuar" para avançar.');
    return;
  }
  showErr('');
  curStep = n;
  document.querySelectorAll('.pane').forEach(p => p.classList.toggle('active', p.id === `step-${n}`));
  updateStepControls();
  if (n === 2 && !disks.length) loadDisks();
  if (n === 5) loadPlanPreview();
}

function nextStep() {
  const err = validateStep(curStep);
  if (err) {
    showErr(err);
    return;
  }
  if (curStep + 1 > maxUnlockedStep) maxUnlockedStep = curStep + 1;
  goStep(curStep + 1);
}

async function loadSystem() {
  const r = await fetch('/api/system');
  if (!r.ok) return;
  sysInfo = await r.json();
  const badges = [
    `<span class="badge ${sysInfo.is_uefi ? 'ok' : 'warn'}">${sysInfo.is_uefi ? 'UEFI' : 'BIOS Legacy'}</span>`,
    `<span class="badge">${sysInfo.cpu_count} threads · ${sysInfo.ram_gb} GB RAM</span>`,
    `<span class="badge">${esc(sysInfo.gpu)}</span>`,
    `<span class="badge ${sysInfo.online ? 'ok' : 'warn'}">${sysInfo.online ? 'Internet OK' : 'Sem internet'}</span>`,
  ];
  if (sysInfo.offline_bundle) badges.push('<span class="badge ok">reims-vgpu offline incluído</span>');
  document.getElementById('hwBadges').innerHTML = badges.join('');
  document.getElementById('netStatusTxt').textContent = sysInfo.online
    ? 'Conectado — pronto para baixar macOS automaticamente após instalar.'
    : 'Sem internet agora. Conecte um Wi-Fi ou marque o modo offline abaixo.';
  document.getElementById('offlineOptWrap').style.display = sysInfo.online ? 'none' : 'flex';
  document.getElementById('dryRunNote').style.display = sysInfo.dry_run ? 'block' : 'none';
  document.getElementById('gpartedBtn').style.display = sysInfo.gparted_available ? 'inline-flex' : 'none';

  const rec = sysInfo.recommendation || {};
  selectMacos(rec.macos || 'sequoia');
  document.getElementById('macRecReason').textContent = rec.reason || '';
  const cEl = document.getElementById('vmCpus');
  cEl.max = String(rec.max_cpus || 16); cEl.value = String(rec.cpus || 4);
  document.getElementById('vmCpusVal').textContent = cEl.value;
  const rEl = document.getElementById('vmRam');
  rEl.max = String(rec.max_ram_gb || 32); rEl.value = String(rec.ram_gb || 8);
  document.getElementById('vmRamVal').textContent = rEl.value;
  const dEl = document.getElementById('vmDisk');
  dEl.max = String(rec.max_disk_gb || 250); dEl.value = String(rec.disk_gb || 64);
  document.getElementById('vmDiskVal').textContent = dEl.value;
  updateStepControls();
}

async function loadWifi() {
  document.getElementById('wifiBox').style.display = 'block';
  const sel = document.getElementById('wifiSel');
  const errEl = document.getElementById('wifiErrTxt');
  errEl.style.display = 'none';
  sel.innerHTML = '<option>Procurando redes...</option>';
  const r = await fetch('/api/wifi');
  const d = await r.json();
  const nets = d.networks || [];
  if (!nets.length) {
    sel.innerHTML = `<option value="">${esc(d.error || 'Nenhuma rede Wi-Fi encontrada')}</option>`;
    if (d.error) {
      errEl.textContent = d.error;
      errEl.style.display = 'block';
    }
    return;
  }
  sel.innerHTML = nets.map(n =>
    `<option value="${esc(n.ssid)}">${esc(n.ssid)} (${n.signal}%${n.active ? ' · conectada' : ''})</option>`
  ).join('');
}

async function connectWifi() {
  const ssid = document.getElementById('wifiSel').value;
  const password = document.getElementById('wifiPass').value;
  if (!ssid) return showErr('Selecione uma rede Wi-Fi.');
  const r = await fetch('/api/wifi', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ssid, password })
  });
  const d = await r.json();
  if (!r.ok) return showErr(d.error || 'Falha ao conectar Wi-Fi.');
  document.getElementById('wifiPass').value = '';
  showErr('');
  await loadSystem();
}

function selectMode(mode) {
  selectedMode = mode;
  document.querySelectorAll('.mode-card[data-mode]').forEach(c => c.classList.toggle('selected', c.dataset.mode === mode));
  document.getElementById('manualBox').style.display = mode === 'manual' ? 'block' : 'none';
  renderDisks();
  updateWipeGate();
}

function selectDisk(path, gapStart = null) {
  selectedDiskPath = path;
  selectedGapStart = gapStart;
  renderDisks();
  updateWipeGate();
}

function updateWipeGate() {
  const disk = disks.find(d => d.path === selectedDiskPath);
  const needWipe = selectedMode === 'whole_disk' && disk && !disk.is_empty;
  document.getElementById('wipeConfirmBox').style.display = needWipe ? 'block' : 'none';
  if (needWipe) document.getElementById('wipeDiskExpected').textContent = disk.name;
}

async function loadDisks() {
  const r = await fetch('/api/disks');
  const d = await r.json();
  disks = d.disks || [];
  if (!selectedDiskPath && disks.length) {
    const bestFree = disks.find(x => x.can_free_space);
    const bestEmpty = disks.find(x => x.is_empty);
    const pick = selectedMode === 'free_space' ? (bestFree || disks[0]) : (bestEmpty || disks[0]);
    selectedDiskPath = pick.path;
    if (pick.eligible_free_gaps && pick.eligible_free_gaps.length) {
      selectedGapStart = pick.eligible_free_gaps[0].start_bytes;
    }
  }
  const rootSel = document.getElementById('manRoot');
  const efiSel = document.getElementById('manEfi');
  const allParts = disks.flatMap(dk => (dk.partitions || []).map(p => ({ ...p, diskModel: dk.model })));
  rootSel.innerHTML = allParts.map(p => `<option value="${esc(p.path)}">${esc(p.path)} · ${p.size_gb} GB (${esc(p.fstype || 'raw')})</option>`).join('');
  efiSel.innerHTML = '<option value="">(nenhuma)</option>' + allParts.filter(p => p.is_efi || p.fstype === 'vfat').map(p =>
    `<option value="${esc(p.path)}" ${p.is_efi ? 'selected' : ''}>${esc(p.path)} · ${p.size_gb} GB (${esc(p.label || 'EFI')})</option>`
  ).join('');
  renderDisks();
  updateWipeGate();
}

function renderDisks() {
  const box = document.getElementById('diskList');
  if (!disks.length) {
    box.innerHTML = '<div class="well">Nenhum disco &ge; 8 GB detectado nesta sessão.</div>';
    return;
  }
  box.innerHTML = disks.map(dk => {
    const tags = [];
    if (dk.is_empty) tags.push('<span class="tag mint">Vazio · Recomendado</span>');
    if (dk.has_windows) tags.push('<span class="tag">Windows detectado</span>');
    if (dk.can_free_space) {
      const biggest = dk.eligible_free_gaps[0].size_gb;
      tags.push(`<span class="tag mint">${biggest} GB livre</span>`);
    }
    if (dk.removable) tags.push('<span class="tag amber">USB / Removível</span>');

    const total = Math.max(1, dk.size_bytes);
    const segs = [];
    (dk.partitions || []).forEach(p => {
      const pct = Math.max(2, (p.size_bytes / total) * 100);
      segs.push(`<div class="seg ${esc(p.kind)}" style="width:${pct.toFixed(1)}%" title="${esc(p.path)} (${p.size_gb} GB)">${pct > 10 ? esc(p.size_gb + 'G') : ''}</div>`);
    });
    (dk.free_gaps || []).forEach(g => {
      const pct = Math.max(2, (g.size_bytes / total) * 100);
      segs.push(`<div class="seg free" style="width:${pct.toFixed(1)}%" title="Espaço livre (${g.size_gb} GB)">${pct > 10 ? esc(g.size_gb + 'G livre') : ''}</div>`);
    });
    if (!segs.length) segs.push('<div class="seg free" style="width:100%">Disco vazio</div>');

    const gapButtons = (selectedMode === 'free_space' && (dk.eligible_free_gaps || []).length > 1)
      ? `<div class="row" style="margin-top:8px">${dk.eligible_free_gaps.map(g =>
          `<button type="button" class="pill-btn" onclick="event.stopPropagation(); selectDisk('${esc(dk.path)}', ${g.start_bytes})">Usar bloco de ${g.size_gb} GB</button>`
        ).join('')}</div>`
      : '';

    return `<div class="disk-card ${dk.path === selectedDiskPath ? 'selected' : ''}" role="button" tabindex="0" onclick="selectDisk('${esc(dk.path)}', ${dk.eligible_free_gaps?.[0]?.start_bytes ?? 'null'})" onkeydown="if(event.key==='Enter') this.click()">
      <div class="row-between">
        <strong>${esc(dk.model)} <span class="muted">(${esc(dk.path)} · ${dk.size_gb} GB)</span></strong>
        <div class="row">${tags.join('')}</div>
      </div>
      <div class="disk-bar">${segs.join('')}</div>
      <div class="seg-labels">${(dk.partitions || []).map(p => `<span>${esc(p.name)}: ${p.size_gb} GB ${esc(p.fstype || '')}</span>`).join('') || '<span>Nenhuma partição existente</span>'}</div>
      ${gapButtons}
    </div>`;
  }).join('');
}

async function openGparted() {
  const r = await fetch('/api/open-gparted', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await r.json();
  if (!r.ok) showErr(d.error || 'Falha ao abrir GParted.');
}

function selectMacos(os) {
  selectedMacos = os;
  document.querySelectorAll('#osGrid .mode-card').forEach(c => c.classList.toggle('selected', c.dataset.os === os));
  document.getElementById('macSpecBox').style.display = os === 'later' ? 'none' : 'block';
}

function collectPayload() {
  return {
    mode: selectedMode,
    disk_path: selectedDiskPath,
    gap_start_bytes: selectedGapStart,
    confirm_wipe: Boolean(document.getElementById('wipeChk')?.checked),
    confirm_disk_name: (document.getElementById('wipeNameInp')?.value || '').trim(),
    root_part: document.getElementById('manRoot')?.value || '',
    efi_part: document.getElementById('manEfi')?.value || '',
    format_root: Boolean(document.getElementById('manFmtRoot')?.checked),
    format_efi: Boolean(document.getElementById('manFmtEfi')?.checked),
    account: {
      fullname: document.getElementById('accFullname').value.trim(),
      username: document.getElementById('accUser').value.trim(),
      password: document.getElementById('accPass').value,
      password_confirm: document.getElementById('accPass2').value,
      hostname: document.getElementById('accHost').value.trim(),
      keymap: document.getElementById('accKeymap').value,
    },
    macos_choice: {
      macos: selectedMacos,
      vm_name: document.getElementById('vmName').value.trim() || 'mac',
      cpus: Number(document.getElementById('vmCpus').value || 4),
      ram_gb: Number(document.getElementById('vmRam').value || 8),
      disk_gb: Number(document.getElementById('vmDisk').value || 64),
      auto_create: Boolean(document.getElementById('macAutoChk').checked),
    },
  };
}

async function loadPlanPreview() {
  const box = document.getElementById('planBox');
  const instBtn = document.getElementById('installBtn');
  const r = await fetch('/api/plan', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(collectPayload()),
  });
  const d = await r.json();
  if (!r.ok) {
    box.innerHTML = '';
    instBtn.disabled = true;
    return showErr(d.error || 'Revise as etapas anteriores.');
  }
  showErr('');
  instBtn.disabled = false;
  const warnHtml = (d.warnings || []).map(w => {
    const isDanger = /^(ATEN[ÇC][ÃA]O|PERIGO)\s*:/i.test(String(w || '').trim());
    const cls = isDanger ? 'err-box' : 'warn-box';
    return `<div class="${cls}" style="margin:8px 0">${esc(w)}</div>`;
  }).join('');
  box.innerHTML = `<strong>Ações que serão executadas:</strong><ul>${(d.actions || []).map(a => `<li style="margin:6px 0">${esc(a)}</li>`).join('')}</ul>${warnHtml}`;
}

async function startInstall() {
  const r = await fetch('/api/install', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(collectPayload()),
  });
  const d = await r.json();
  if (!r.ok) return showErr(d.error || 'Falha ao iniciar instalação.');
  showErr('');
  document.getElementById('installBtn').disabled = true;
  document.getElementById('prevBtn').disabled = true;
  document.getElementById('poweroffBtn').disabled = true;
  document.getElementById('progBox').style.display = 'block';
  pollProgress();
}

async function pollProgress() {
  if (progTimer) clearTimeout(progTimer);
  const r = await fetch('/api/progress');
  const d = await r.json();
  document.getElementById('progStage').textContent = d.stage || d.status;
  document.getElementById('progPct').textContent = `${d.pct || 0}%`;
  document.getElementById('progFill').style.width = `${d.pct || 0}%`;
  document.getElementById('progBar').setAttribute('aria-valuenow', String(d.pct || 0));
  document.getElementById('progLog').textContent = (d.logs || []).join('\n');
  if (d.status === 'done') {
    document.getElementById('rebootBtn').style.display = 'inline-flex';
  } else if (d.status === 'failed') {
    showErr(d.error || 'Instalação falhou.');
    document.getElementById('prevBtn').disabled = false;
    document.getElementById('installBtn').disabled = false;
    document.getElementById('poweroffBtn').disabled = false;
  } else {
    progTimer = setTimeout(pollProgress, 600);
  }
}

async function doReboot() {
  const r = await fetch('/api/reboot', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  const d = await r.json();
  showErr(d.message || '');
}

document.addEventListener('keydown', () => hideSplash(), { once: true });
setTimeout(hideSplash, 3200);
loadSystem();
goStep(1);
