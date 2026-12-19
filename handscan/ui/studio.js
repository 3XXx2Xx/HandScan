'use strict';

const $ = id => document.getElementById(id);
const editor = $('text'), controls = $('controls'), fields = controls.elements;
const viewport = $('viewport'), sheet = $('sheet'), page = $('page');
const ranges = controls.querySelectorAll('input[type=range]');
let api, options, busy = false, openMenu, toastTimeout;
let count = 0, index = 0, original = false, zoom = null;
let seed = 2026, reuseSeed = false, rendered = null, sample = '', sampleState;
let originalStyle;
let notebook = true, layouts = {};

function toast(message) {
  clearTimeout(toastTimeout);
  $('toast').textContent = message;
  $('toast').hidden = false;
  toastTimeout = setTimeout(() => $('toast').hidden = true, 3400);
}
function showProgress(message) {
  $('notice').hidden = !message;
  $('notice').textContent = message;
}
function ask(title, description, action) {
  const dialog = $('confirm');
  $('question').textContent = title;
  $('description').textContent = description;
  $('accept').textContent = action;
  dialog.returnValue = '';
  dialog.showModal();
  return new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue === 'ok');
  });
}
async function errorDialog(error) {
  const message = error.message || String(error);
  if ($('engines').open) { $('report').textContent = message; return; }
  const settings = /引擎设置/.test(message);
  if (await ask('操作未完成', message, settings ? '引擎设置' : '知道了') && settings) openSettings();
}
async function run(message, task) {
  if (busy) return;
  busy = true;
  document.body.classList.add('busy');
  $('controls').inert = true;
  editor.readOnly = true;
  showProgress(message);
  update();
  try { await task(); }
  catch (error) { errorDialog(error); }
  finally {
    busy = false;
    document.body.classList.remove('busy');
    $('controls').inert = false;
    editor.readOnly = false;
    update();
  }
}

// Existing presets use null for controls that an engine does not implement.
function style() {
  const cfg = {};
  for (const name of Object.keys(options.defaults)) {
    const value = fields[name].value;
    cfg[name] = typeof options.defaults[name] === 'number' ? Number(value) : value;
  }
  if (cfg.引擎 === '轨迹手写') cfg.字体 = null;
  if (cfg.引擎 === '字体手写') {
    cfg.公式排版 = null;
    cfg.作图方式 = '自动';
    cfg.错字涂改 = '关闭';
  }
  return cfg;
}
function layoutKey(cfg) {
  // Scanner-only changes can reuse the same originals.
  return JSON.stringify([editor.value, cfg.引擎, cfg.字体, cfg.字号, cfg.行距, cfg.笔迹变化,
    cfg.纸张 === options.notebook, cfg.公式排版, cfg.作图方式, cfg.错字涂改,
    cfg.错字涂改 === '关闭' ? 0 : cfg.每千字次数]);
}
function preset() {
  const cfg = style();
  return {...cfg, 随机种子: seed, 页数: count && rendered === layoutKey(cfg) ? count : 1};
}
function remember() {
  const cfg = preset();
  if (cfg.字号 <= cfg.行距) api.remember({...cfg, 示例: sample}).catch(errorDialog);
}
function setStyle(cfg) {
  const merged = {...options.defaults, 错字涂改: '关闭', ...cfg};
  for (const name of Object.keys(options.defaults)) {
    fields[name].value = merged[name] ?? options.defaults[name];
  }
  notebook = merged.纸张 === options.notebook;
  update();
}
function changePaper() {
  const next = fields.纸张.value === options.notebook;
  if (next !== notebook) {
    layouts[notebook] = [fields.字号.value, fields.行距.value];
    notebook = next;
    [fields.字号.value, fields.行距.value] = layouts[notebook];
  }
}
function update() {
  const cfg = style();
  const fontOnly = cfg.引擎 === '字体手写';
  fields.字体.disabled = cfg.引擎 === '轨迹手写';
  fields.错字涂改.disabled = fields.公式排版.disabled = fields.作图方式.disabled = fontOnly;
  fields.每千字次数.disabled = cfg.错字涂改 === '关闭';
  fields.文档偏斜.disabled = fields.位置偏移.disabled = !cfg.扫描强度;
  for (const slider of ranges) {
    const fraction = (slider.value - slider.min) / (slider.max - slider.min);
    slider.style.setProperty('--fill', fraction * 100 + '%');
    slider.previousElementSibling.value = slider.value + slider.dataset.unit;
  }
  const text = editor.value.trim(), invalid = cfg.字号 > cfg.行距;
  const stale = count && rendered !== layoutKey(cfg);
  $('count').textContent = text.length.toLocaleString('zh-CN') + ' 字符';
  $('generate').disabled = busy || !text || invalid;
  $('export').disabled = busy || !count || stale;
  $('export').title = !count || stale ? '生成手写稿后可导出' : '导出全部页面';
  $('prev').disabled = busy || !index;
  $('next').disabled = busy || index + 1 >= count;
  $('number').textContent = (count ? index + 1 : 0) + ' / ' + count;
  $('original').disabled = busy || !count;
  $('scan').disabled = busy;
  for (const b of document.querySelectorAll('nav [data-menu], #settings, #reset, #trySample')) b.disabled = busy;
  $('blankTitle').textContent = text ? '文案已就绪' : '还没有手写稿';
  $('blankHint').textContent = text ? '按 Ctrl + Enter 生成手写稿' : '输入文案，或从示例库开始';
  $('trySample').hidden = !!text || !options.samples.length;
  if (!busy) showProgress(invalid ? '字号不能大于行距' : stale ? '上次预览 · 请重新生成' : '');
  undoState();
}

// Coalesce slider drags; never let a delayed scan replace a newer page.
let requested = 0, scanning = false, previewTimer;
function refresh(delay = 0) {
  ++requested;
  clearTimeout(previewTimer);
  $('scan').setAttribute('aria-pressed', !original);
  $('original').setAttribute('aria-pressed', original);
  $('blank').hidden = !!count;
  if (!count) {
    page.hidden = true;
    return;
  }
  previewTimer = setTimeout(renderPreview, delay);
}
async function renderPreview() {
  if (scanning || !count) return;
  scanning = true;
  const revision = requested;
  try {
    const cfg = preset();
    // A stale page must keep the line positions of the layout that produced it.
    for (const key of ['字号', '行距', '笔迹变化', '引擎']) cfg[key] = originalStyle[key];
    const src = await api.preview(index, cfg, original);
    if (revision === requested) {
      page.src = src;
      page.hidden = false;
    }
  } catch (error) { if (revision === requested) errorDialog(error); }
  finally {
    scanning = false;
    if (revision !== requested) { clearTimeout(previewTimer); renderPreview(); }
  }
}
function fitScale() {
  return Math.max(.05, Math.min((viewport.clientWidth - 28) / 1440, (viewport.clientHeight - 28) / 1920));
}
function resizePaper() {
  const scale = zoom ?? fitScale();
  sheet.style.width = Math.floor(1440 * scale) + 'px';
  $('zoom').textContent = Math.round(scale * 100) + '%';
  $('minus').disabled = scale <= .1;
  $('plus').disabled = scale >= 2;
  viewport.classList.toggle('pannable', scale > fitScale() + .001);
}
function setZoom(value) {
  const x = (viewport.scrollLeft + viewport.clientWidth / 2) / viewport.scrollWidth;
  const y = (viewport.scrollTop + viewport.clientHeight / 2) / viewport.scrollHeight;
  zoom = value === null ? null : Math.max(.1, Math.min(2, value));
  resizePaper();
  viewport.scrollLeft = viewport.scrollWidth * x - viewport.clientWidth / 2;
  viewport.scrollTop = viewport.scrollHeight * y - viewport.clientHeight / 2;
}
function turn(delta) {
  index += delta;
  viewport.scrollTop = 0;
  update();
  refresh();
}
function previewTools() {
  new ResizeObserver(resizePaper).observe(viewport);
  $('prev').onclick = () => turn(-1);
  $('next').onclick = () => turn(1);
  $('scan').onclick = () => { original = false; refresh(); };
  $('original').onclick = () => { original = true; refresh(); };
  $('fit').onclick = () => setZoom(null);
  $('zoom').onclick = () => setZoom(1);
  $('minus').onclick = () => setZoom((zoom ?? fitScale()) / 1.25);
  $('plus').onclick = () => setZoom((zoom ?? fitScale()) * 1.25);
  viewport.ondblclick = e => { if (e.target === page) setZoom(zoom ? null : 1); };
  viewport.onwheel = e => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    setZoom((zoom ?? fitScale()) * (e.deltaY < 0 ? 1.12 : 1 / 1.12));
  };
  viewport.onpointerdown = e => {
    if (e.button || !viewport.classList.contains('pannable') || e.target.closest('button')) return;
    viewport.setPointerCapture(e.pointerId);
    viewport.classList.add('panning');
    const x = e.clientX + viewport.scrollLeft, y = e.clientY + viewport.scrollTop;
    viewport.onpointermove = event => viewport.scrollTo(x - event.clientX, y - event.clientY);
  };
  viewport.onlostpointercapture = () => { viewport.onpointermove = null; viewport.classList.remove('panning'); };
}

function undoState() {
  $('undo').disabled = busy || !document.queryCommandEnabled('undo');
  $('redo').disabled = busy || !document.queryCommandEnabled('redo');
}
function replaceText(text, initial) {
  if (initial) editor.value = text;
  else {
    // Inserting into the selection keeps the previous text in native undo history.
    editor.readOnly = false;
    editor.focus();
    editor.select();
    if (!document.execCommand('insertText', false, text)) editor.value = text;
    editor.readOnly = busy;
  }
  editor.setSelectionRange(0, 0);
  editor.scrollTop = 0;
}
async function loadSample(name, initial = false) {
  if (editor.value.trim() && sampleState !== JSON.stringify([editor.value, preset()])) {
    if (!await ask('载入「' + name + '」？', '将替换文案、设置与预览。Ctrl + Z 只能撤销文案。', '载入')) return;
  }
  const data = await api.load_sample(name);
  replaceText(data.text, initial);
  sample = name;
  seed = data.config.随机种子;
  count = data.count;
  reuseSeed = !count;
  index = 0;
  original = false;
  setStyle(data.config);
  originalStyle = style();
  rendered = count ? layoutKey(originalStyle) : null;
  sampleState = JSON.stringify([editor.value, preset()]);
  setZoom(null);
  if (!initial) {
    refresh();
    remember();
    toast(count ? '已载入 ' + name : '已载入模板，请生成手写稿');
  }
}
function generate() {
  if ($('generate').disabled) return;
  run('正在生成手写稿…', async () => {
    const result = await api.generate(editor.value, preset(), reuseSeed);
    count = result.count;
    seed = result.seed;
    originalStyle = style();
    rendered = layoutKey(originalStyle);
    reuseSeed = original = false;
    index = 0;
    setZoom(null);
    remember();
    refresh();
    toast('已生成 ' + count + ' 页手写稿');
  });
}
function exportDocument(kind) {
  if ($('export').disabled) return;
  run('请选择保存位置…', async () => {
    const source = kind === 'png' && $('source').checked ? editor.value : null;
    const name = await api.save_document(kind, preset(), source);
    if (name) toast('已导出 ' + count + ' 页 · ' + name);
  });
}
function applyPreset(cfg, imported = false) {
  setStyle(cfg);
  if (imported) seed = cfg.随机种子;
  reuseSeed = imported;
  original = false;
  remember();
  refresh();
  toast(imported ? '已导入预设' : '已恢复默认排版');
}

function closeMenu() {
  if (!openMenu) return;
  $(openMenu.dataset.menu).hidden = true;
  openMenu.setAttribute('aria-expanded', 'false');
  openMenu = null;
}
function menus() {
  for (const name of options.samples) {
    const button = document.createElement('button');
    button.textContent = name;
    button.onclick = () => run('正在载入示例…', () => loadSample(name));
    $('library').append(button);
  }
  const folder = document.createElement('button');
  folder.textContent = options.samples.length ? '打开示例目录' : '未安装示例';
  folder.disabled = !options.samples.length;
  folder.onclick = () => api.open_samples().catch(errorDialog);
  $('library').append(document.createElement('hr'), folder);
  document.addEventListener('click', e => {
    const button = e.target.closest('[data-menu]');
    if (e.target.closest('.option')) return;
    const toggle = button && button !== openMenu;
    closeMenu();
    if (toggle) {
      openMenu = button;
      $(button.dataset.menu).hidden = false;
      button.setAttribute('aria-expanded', 'true');
    }
  });
  document.addEventListener('focusin', e => {
    if (openMenu && !openMenu.parentElement.contains(e.target)) closeMenu();
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && openMenu) { openMenu.focus(); closeMenu(); }
    if (e.ctrlKey && e.key === 'Enter' && !e.isComposing && !document.querySelector('dialog[open]')) {
      e.preventDefault();
      closeMenu();
      generate();
    }
  });
  $('savePreset').onclick = () => run('保存排版预设…', async () => {
    const name = await api.preset_file(preset());
    if (name) toast('预设已保存 · 不包含文案或引擎路径');
  });
  $('importPreset').onclick = () => run('导入排版预设…', async () => {
    const cfg = await api.preset_file(null);
    if (cfg) applyPreset(cfg, true);
  });
  $('reset').onclick = $('defaults').onclick = () => applyPreset(options.defaults);
  $('trySample').onclick = () => run('正在载入示例…', () => loadSample(options.samples[0]));
  $('pdf').onclick = () => exportDocument('pdf');
  $('png').onclick = () => exportDocument('png');
}

async function openSettings() {
  const form = $('paths');
  try {
    const {labels, paths} = await api.engine_settings();
    form.replaceChildren();
    for (const [key, title] of Object.entries(labels)) {
      const label = document.createElement('label'), input = document.createElement('input');
      label.textContent = title;
      input.name = key;
      input.value = paths[key];
      label.append(input);
      const browse = document.createElement('button');
      browse.type = 'button';
      browse.textContent = '浏览';
      browse.onclick = async () => {
        try { input.value = await api.browse(key) || input.value; }
        catch (error) { errorDialog(error); }
      };
      form.append(label, browse);
    }
    $('report').textContent = '路径只保存在本机，环境变量优先。';
    $('engines').showModal();
  } catch (error) { errorDialog(error); }
}
async function configure(check) {
  const values = Object.fromEntries(new FormData($('paths')));
  try {
    $('check').disabled = $('saveSettings').disabled = true;
    $('report').textContent = check ? '正在检测本机依赖…' : '正在保存…';
    const report = await api.configure(values, check);
    if (check) $('report').textContent = report;
    else { $('engines').close(); toast('引擎设置已保存'); }
  } catch (error) { errorDialog(error); }
  finally { $('check').disabled = $('saveSettings').disabled = false; }
}
function setupEditor() {
  editor.oninput = update;
  editor.onfocus = undoState;
  for (const cmd of ['undo', 'redo']) {
    $(cmd).onmousedown = event => event.preventDefault();
    $(cmd).onclick = () => { editor.focus(); document.execCommand(cmd); undoState(); };
  }
  $('guide').onclick = async () => {
    const temp = document.createElement('textarea');
    try {
      temp.value = await api.guide();
      temp.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
      document.body.append(temp);
      temp.select();
      if (!document.execCommand('copy')) throw new Error('暂时无法访问剪贴板，请稍后重试。');
      toast('已复制《基本指导》，可粘贴给 AI 并附上题目或材料');
    } catch (error) { errorDialog(error); }
    finally { temp.remove(); }
  };
  $('generate').onclick = generate;
  $('settings').onclick = openSettings;
  $('check').onclick = () => configure(true);
  $('saveSettings').onclick = () => configure(false);
  $('accept').onclick = () => $('confirm').close('ok');
  for (const button of document.querySelectorAll('[data-close]')) {
    button.onclick = () => button.closest('dialog').close();
  }
}
function setupControls() {
  for (const panel of document.querySelectorAll('.panel')) {
    panel.onpointermove = e => {
      const box = panel.getBoundingClientRect();
      panel.style.setProperty('--light-x', e.clientX - box.left + 'px');
      panel.style.setProperty('--light-y', e.clientY - box.top + 'px');
    };
  }
  for (const name of options.choices.纸张) {
    const label = document.createElement('label'), choice = document.createElement('input');
    choice.type = 'radio';
    choice.name = '纸张';
    choice.value = name;
    label.append(choice, document.createElement('span'), name);
    $('papers').append(label);
  }
  for (const select of controls.querySelectorAll('select')) {
    for (const value of options.choices[select.name]) select.add(new Option(value, value));
  }
  layouts = {true: [options.defaults.字号, options.defaults.行距], false: [78, 130]};
  const tabs = document.querySelectorAll('.tabs button');
  for (const button of tabs) {
    button.onclick = () => {
      for (const tab of tabs) {
        tab.setAttribute('aria-pressed', tab === button);
        $(tab.getAttribute('aria-controls')).hidden = tab !== button;
      }
      controls.scrollTop = 0;
    };
  }
  controls.oninput = event => {
    const key = event.target.name;
    if (key === '纸张') changePaper();
    update();
    if (['每行错落程度','纸张','墨色','扫描强度','文档偏斜','位置偏移'].includes(key)) {
      original = false;
      refresh(170);
    }
  };
  controls.onchange = remember;
}

async function start() {
  api = window.pywebview.api;
  options = await api.bootstrap();
  $('settings').title = options.name + ' · ' + options.version;
  setupControls();
  setupEditor();
  previewTools();
  menus();
  setStyle(options.defaults);
  const last = options.last;
  if (last) {
    if (options.samples.includes(last.示例)) {
      try { await loadSample(last.示例, true); }
      catch (error) { toast('未能恢复示例：' + error.message); }
    }
    setStyle(last);
  }
  refresh();
  document.body.dataset.ready = 'true';
}
window.addEventListener('pywebviewready', () => start().catch(errorDialog), {once: true});
