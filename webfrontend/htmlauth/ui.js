// Shelly Manager web UI. Globals from index.php: TAB, SUB, API_BASE, PLUGIN_VERSION, LB_IP
let CFG = null, STATE = {}, DAEMON = '';

/* ------------------------------------------------------------------ helpers */
function esc(s) { return String(s === undefined || s === null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c])); }
function $(id) { return document.getElementById(id); }
const Q = s => JSON.stringify(String(s));      // JS string literal; the attribute is escaped by btn()/sw()
let msgTimer = 0;
function msg(text, ok) { const m = $('sh-toast'); clearTimeout(msgTimer); m.className = ok ? 'ok' : 'err'; m.textContent = text; msgTimer = setTimeout(() => { m.className = ''; }, ok ? 4000 : 9000); }
function store(k, v) { try { if (v === undefined) return localStorage.getItem('shm_' + k); localStorage.setItem('shm_' + k, v); } catch (e) { return null; } }
async function api(a, params = {}, body = null) {
    const opt = {};
    let url = 'ajax.php?a=' + encodeURIComponent(a);
    if (body !== null) { opt.method = 'POST'; opt.headers = {'Content-Type': 'application/json'}; opt.body = JSON.stringify(body); }
    else if (params.__post) { delete params.__post; opt.method = 'POST'; opt.body = new URLSearchParams(params); }
    else { for (const k in params) url += '&' + encodeURIComponent(k) + '=' + encodeURIComponent(params[k]); }
    try { const r = await fetch(url, opt), j = await r.json(); if (a === 'state' && j.ok && j.cfg && Array.isArray(j.cfg.devices)) CFG = j.cfg; return j; } catch (e) { return {ok: false, error: 'LoxBerry antwortet nicht'}; }
}
async function act(a, params, wait) {
    if (wait) msg(wait, true);
    const r = await api(a, Object.assign({__post: 1}, params));
    msg(r.ok ? (typeof r.result === 'string' ? r.result : 'Erledigt') : friendly(r.error), r.ok);
    return r;
}
let HOLD = 0;       // no automatic refresh while a command is on its way (the switch would jump back)
async function send(dev, cmd, payload) {
    HOLD = Date.now() + 30000;
    const r = await api('send', {__post: 1, dev: dev, cmd: cmd, payload: payload === undefined ? '' : String(payload)});
    if (!r.ok) msg(friendly(r.error), false);
    HOLD = Date.now() + 2800;       // the daemon writes its state every 2 s
    setTimeout(refreshState, 3000);
    return r;
}
async function saveCfg(part, text) {
    const r = await api('save', {}, part);
    if (r.ok) { CFG = r.cfg; msg(text || 'Gespeichert', true); } else msg('Nicht gespeichert: ' + r.error, false);
    return r.ok;
}
function ago(ts) { if (!ts) return '–'; const s = Math.max(0, Math.round(Date.now() / 1000 - ts)); return s < 60 ? s + ' s' : s < 3600 ? Math.round(s / 60) + ' min' : s < 172800 ? Math.round(s / 3600) + ' h' : Math.round(s / 86400) + ' Tagen'; }
function slug(s) { return String(s || '').toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss').replace(/[^a-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40); }
function fmt(v) { return typeof v === 'boolean' ? (v ? 'ja' : 'nein') : typeof v === 'number' ? (Math.round(v * 100) / 100).toLocaleString('de') : esc(v); }
function btn(label, js, cls) { return '<button type="button" class="btn ' + (cls || '') + '" data-role="none" onclick="' + esc(js) + '">' + label + '</button>'; }
// Loxone direction: 📥 input = Shelly → Loxone (values), 📤 output = Loxone → Shelly (commands)
function dirBtn(dir, label, js, tip) { return '<button type="button" class="btn sm ' + (dir === 'in' ? 'lxin' : 'lxout') + '" data-role="none" title="' + esc(tip || (dir === 'in' ? 'Virtuelle Eingänge: Zustände und Messwerte vom Shelly zum Miniserver' : 'Virtuelle Ausgänge: Befehle vom Miniserver zum Shelly')) + '" onclick="' + esc(js) + '">' + label + '</button>'; }
function lxActs(slots) { return '<div class="lxact">' + slots.map(s => s || '<span></span>').join('') + '</div>'; }
function dirLegend(inTxt, outTxt) { return '<div class="dirleg">' + (inTxt ? '<span class="dir dirin"><b>Eingang</b> Shelly → Loxone · ' + inTxt + '</span>' : '') + (outTxt ? '<span class="dir dirout"><b>Ausgang</b> Loxone → Shelly · ' + outTxt + '</span>' : '') + '</div>'; }
function sw(on, js, label) { return '<label class="sw"><input type="checkbox" data-role="none" aria-label="' + esc(label || 'Schalter') + '" ' + (on ? 'checked' : '') + ' onchange="' + esc(js) + ';this.blur()"><i></i></label>'; }
function seg(items, cur, fn) { return '<div class="seg">' + items.map(i => '<button type="button" data-role="none" class="' + (i[0] === cur ? 'on' : '') + '" onclick="' + esc(fn + '(' + Q(i[0]) + ')') + '">' + i[1] + '</button>').join('') + '</div>'; }
let OPEN = {};
function details(key, title, html, cls) { return '<details class="' + (cls || '') + '" ' + (OPEN[key] ? 'open' : '') + ' ontoggle="' + esc('OPEN[' + Q(key) + ']=this.open') + '"><summary>' + title + '</summary>' + html + '</details>'; }
function head(icon, title, sub, right, html) { return '<div class="head"><div class="ico">' + icon + '</div><div><h3 title="' + esc(title) + '">' + (html || esc(title)) + '</h3><div class="mut">' + sub + '</div></div>' + (right || '') + '</div>'; }
function expert() { return store('expert') === '1'; }
function setExpert(on) { store('expert', on ? '1' : '0'); $('sh-app').classList.toggle('expert', on); }
function friendly(e) {
    e = String(e || 'Unbekannter Fehler');
    if (/Passwort erforderlich/.test(e)) return 'Dieses Gerät ist mit einem Passwort geschützt. Bitte unter „Geräte“ eintragen.';
    if (/Passwort falsch/.test(e)) return 'Das gespeicherte Passwort stimmt nicht. Bitte unter „Geräte“ ändern.';
    if (/nicht erreichbar|timed out|No route|refused/i.test(e)) return 'Gerät nicht erreichbar. Hat es Strom und ist es im WLAN?';
    if (/anderes Gerät/.test(e)) return 'Die Adresse gehört jetzt einem anderen Gerät. Das Plugin sucht es automatisch neu.';
    return e;
}

/* ------------------------------------------------------------------ names for people */
const TYPE = {switch: 'Schalter', light: 'Licht', rgb: 'Farblicht', rgbw: 'Farblicht', cct: 'Licht', rgbcct: 'Farblicht', cover: 'Rollladen', input: 'Eingang', temperature: 'Temperatur', humidity: 'Luftfeuchte', em: 'Stromzähler', em1: 'Stromzähler',
    pm1: 'Strommessung', thermostat: 'Heizung', devicepower: 'Batterie', smoke: 'Rauchmelder', flood: 'Wassermelder', door: 'Tür/Fenster', motion: 'Bewegung', illuminance: 'Helligkeit', vibration: 'Erschütterung', voltmeter: 'Spannung', gas: 'Gas',
    zigbee: 'Zigbee', boolean: 'Virtueller Schalter', number: 'Virtuelle Zahl', text: 'Virtueller Text', enum: 'Virtuelle Auswahl', button: 'Taste', wifi: 'WLAN', sys: 'Gerät', presence: 'Anwesenheit', action: 'Taste', channel: 'Fernbedienung Kanal'};
const PROP = {output: 'Ein/Aus', power: 'Leistung', energy: 'Verbrauch', energy_returned: 'Einspeisung', voltage: 'Spannung', current: 'Strom', pf: 'Leistungsfaktor', freq: 'Frequenz', apparent_power: 'Scheinleistung', reactive_power: 'Blindleistung', brightness: 'Helligkeit',
    position: 'Position', state: 'Zustand', tC: '', rh: '', lux: '', battery: 'Batterie', battery_low: 'Batterie', external: 'Netzteil', device_temp: 'Gerätetemperatur', rssi: 'Empfangsstärke', update: 'Update verfügbar', restart_required: 'Neustart nötig', target_C: 'Solltemperatur', current_C: 'Isttemperatur',
    alarm: 'Alarm', open: 'offen', tilt: 'Neigung', red: 'Rot', green: 'Grün', blue: 'Blau', white: 'Weiß', ct: 'Farbtemperatur', mode: 'Modus', illumination: 'Helligkeitsstufe', enable: 'aktiv', errors: 'Fehler', network_state: 'Netz', value: '', direction: 'Richtung',
    overpower: 'Überlast', overtemperature: 'Überhitzung', window_open: 'Fenster offen', boost_minutes: 'Boost', schedule: 'Zeitplan', stop_reason: 'Stoppgrund', effect: 'Effekt', online: 'Erreichbar', temperature: 'Temperatur', humidity: 'Luftfeuchte', illuminance: 'Helligkeit',
    window: 'Fenster offen', door: 'Tür offen', motion: 'Bewegung', moisture: 'Bodenfeuchte', pressure: 'Luftdruck', rotation: 'Neigung', linkquality: 'Empfangsstärke', occupancy: 'Bewegung', contact: 'Kontakt geschlossen', opening: 'geöffnet', smoke: 'Rauch', vibration: 'Erschütterung',
    single_push: 'kurz gedrückt', double_push: 'doppelt gedrückt', triple_push: 'dreifach gedrückt', long_push: 'lang gedrückt', long_double_push: 'lang doppelt gedrückt', long_triple_push: 'lang dreifach gedrückt', rotate_left: 'links gedreht', rotate_right: 'rechts gedreht', hold_press: 'gehalten', error: 'Fehler', dewpoint: 'Taupunkt', co2: 'CO₂'};
const UNIT = {power: 'W', energy: 'Wh', energy_returned: 'Wh', voltage: 'V', current: 'A', freq: 'Hz', brightness: '%', position: '%', tC: '°C', rh: '%', lux: 'lx', battery: '%', device_temp: '°C', rssi: 'dBm', target_C: '°C', current_C: '°C', ct: 'K', temperature: '°C', humidity: '%', illuminance: 'lx', moisture: '%', pressure: 'hPa', co2: 'ppm', rotation: '°', tilt: '°', dewpoint: '°C'};
const WORDS = {open: 'offen', closed: 'geschlossen', opening: 'öffnet', closing: 'schließt', stopped: 'gestoppt', stop: 'gestoppt', joined: 'verbunden', disabled: 'aus', steering: 'sucht Netz', initializing: 'startet', failed: 'fehlgeschlagen', dark: 'dunkel', twilight: 'dämmrig', bright: 'hell'};
function word(v) { return typeof v === 'string' && WORDS[v] ? WORDS[v] : fmt(v); }
// 'switch/0/power' -> 'Schalter 1 – Leistung'; the number is only shown when the device has several channels
function label(k, keys, names) {
    if (names && names[k]) return names[k];
    const p = k.split('/');
    if (p.length === 1) return PROP[k] !== undefined ? PROP[k] : k.replace(/_/g, ' ');
    if (p[0] === 'action') return 'Taste ' + (PROP[p[1]] || p[1].replace(/_/g, ' '));
    if (p[0] === 'wifi' || p[0] === 'sys' || p[0] === 'zigbee') return (TYPE[p[0]] + ' ' + (PROP[p[1]] !== undefined ? PROP[p[1]] : p[1])).trim();
    if (p[0] === 'channel') return 'Kanal ' + (+p[1] + 1) + ', Taste ' + (+p[3] + 1) + ' – ' + (PROP[p[4]] || p[4]);
    const many = new Set((keys || []).filter(x => x.startsWith(p[0] + '/')).map(x => x.split('/')[1])).size > 1;
    const own = names && names[p[0] + '/' + p[1]];
    const t = own || (TYPE[p[0]] || p[0]) + (many || p[0] === 'button' || p[0] === 'input' ? ' ' + (+p[1] < 100 ? +p[1] + 1 : p[1]) : '');
    let prop = p.slice(2).join('/');
    const ph = prop.match(/^([abc]|n|total)_(act_power|aprt_power|voltage|current|pf|freq|total_act_energy|total_act_ret_energy)$/);       // three-phase meters
    if (ph) return t + ' – ' + ({n: 'Nullleiter', total: 'Gesamt'}[ph[1]] || 'Phase ' + ph[1].toUpperCase()) + ' ' + PROP[{act_power: 'power', aprt_power: 'apparent_power', total_act_energy: 'energy', total_act_ret_energy: 'energy_returned'}[ph[2]] || ph[2]];
    const n = PROP[prop] !== undefined ? PROP[prop] : prop.replace(/[_/]/g, ' ');
    return n && !(p[0] === 'devicepower' && prop === 'battery') ? t + ' – ' + n : t;
}
function unit(k) { return UNIT[k.split('/').pop()] || ''; }
// battery symbol, filled according to the charge: green, yellow, red when nearly empty
function batIcon(p) {
    const n = Math.max(0, Math.min(100, Math.round(p)));
    return '<span class="bat b' + (n > 60 ? 4 : n > 30 ? 3 : n > 15 ? 2 : 1) + '" title="Batterie ' + n + ' %"><i style="width:' + Math.max(n, 6) + '%"></i></span>';
}
function withUnit(k, v) {
    if (v === null || v === undefined) return '–';
    const last = k.split('/').pop();
    if (last === 'battery' && typeof v === 'number') return batIcon(v) + ' ' + fmt(v) + ' %';
    if ((last === 'energy' || last === 'energy_returned') && typeof v === 'number' && k.includes('/')) return fmt(v / 1000) + ' kWh';
    return word(v) + (typeof v === 'number' && unit(k) ? ' ' + unit(k) : '');
}
// room, category and own name of a device; the key survives renaming and a new IP address
function metaKey(t) { return t.dev ? 's_' + (t.dev.mac || t.dev.id) : t.grp === 'Bluetooth' ? 'b_' + t.st.addr : 'z_' + (t.st.ieee || t.st.id); }
function meta(t) { return (CFG.meta || {})[metaKey(t)] || {}; }
function mnames(key) { return ((CFG.meta || {})[key] || {}).names || {}; }
function zName(z) { const m = (CFG.meta || {})['z_' + (z.ieee || z.id)] || {}; return m.alias && !m.orig ? m.alias : z.name; }
function origName(t) {
    if (t.dev) return (meta(t).oname !== undefined ? meta(t).oname : t.st.dev_name) || ((t.st.product || t.dev.product || t.dev.model || 'Shelly') + ' ' + (t.dev.mac || '').slice(-4)).trim();
    return t.grp === 'Bluetooth' ? t.st.gw_name || t.st.local_name || t.st.addr : t.st.name;
}
async function saveMeta(t, change, part, text) {
    const all = JSON.parse(JSON.stringify(CFG.meta && !Array.isArray(CFG.meta) ? CFG.meta : {}));
    all[metaKey(t)] = Object.assign({}, meta(t), change);
    return saveCfg(Object.assign({general: {meta: all}}, part || {}), text);
}
function itemOf(id) { return allItems().find(x => x.id === id); }
// name: double click opens the editor
// below a friendly name: the real one, smaller
function realName(text, shown) { return text && text !== shown ? '<small class="real">' + esc(text) + '</small>' : ''; }
function nm(t) {
    const x = t.grp ? t : itemOf(t.id), m = x ? meta(x) : {};
    return '<span class="nm" title="Doppelklick: umbenennen" ondblclick="' + esc('nameEdit(this,' + Q(t.id) + ')') + '">' + esc(t.name) + '</span>' + (x && m.alias && !m.orig ? realName(origName(x), t.name) : '');
}
// the same device without any friendly names (for the templates)
function plainItem(t) { const m = meta(t); return Object.assign({}, t, {names: {}, name: m.alias ? origName(t) : t.name}); }
let NAMEED = '';
// inline editor: name, or the original one by checkbox
function openEditor(el, o) {
    NAMEED = '1';
    const s = window.getSelection && window.getSelection();
    if (s && s.removeAllRanges) s.removeAllRanges();
    const box = document.createElement('div');
    box.className = 'nmed';
    box.innerHTML = '<input class="in" data-role="none" maxlength="60" aria-label="Friendly Name" value="' + esc(o.value) + '"' + (o.orig ? ' disabled' : '') + '><label><input type="checkbox" data-role="none"' + (o.orig ? ' checked' : '') + '> Originalname <b>' + esc(o.origName) + '</b></label><div class="row">' + btn('Speichern', '', 'pri sm') + btn('Abbrechen', '', 'sm') + '</div>';
    const inp = box.querySelector('input.in'), cb = box.querySelector('input[type=checkbox]'), b = box.querySelectorAll('button');
    const close = () => { NAMEED = ''; box.replaceWith(el); };
    const save = async () => { if (!cb.checked && !inp.value.trim()) { msg('Bitte einen Namen eingeben.', false); return; } if (await o.save(inp.value.trim(), cb.checked)) { NAMEED = ''; nameDone(); } };
    cb.onchange = () => { inp.disabled = cb.checked; if (!cb.checked) { inp.focus(); inp.select(); } };
    b[0].onclick = save; b[1].onclick = close;
    box.ondblclick = e => e.stopPropagation();
    inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); save(); } else if (e.key === 'Escape') close(); };
    el.replaceWith(box);
    if (!o.orig) { inp.focus(); inp.select(); }
}
function nameEdit(el, id) {
    const t = itemOf(id), m = t && meta(t);
    if (t) openEditor(el, {value: m.orig && m.alias ? m.alias : t.name, orig: !!m.orig, origName: origName(t), save: (n, o) => nameSave(id, n, o)});
}
// channels and values: inputs, outputs, sensors. Components with one purpose are named as a whole, the others value by value
const ONE = ['input', 'temperature', 'humidity', 'smoke', 'flood', 'door', 'motion', 'illuminance', 'boolean', 'number', 'text', 'enum', 'button', 'voltmeter', 'gas', 'vibration', 'presence', 'switch', 'light', 'rgb', 'rgbw', 'cct', 'rgbcct', 'cover', 'thermostat'];
function chKey(t, k) {
    const p = k.replace(/\/$/, '').split('/');
    if (p.length < 2 || !/^\d+$/.test(p[1]) || !t.dev) return k.replace(/\/$/, '');
    const c = p[0] + '/' + p[1], own = ['state', 'tC', 'rh', 'lux', 'alarm', 'open', 'motion', 'value', 'voltage', 'output', 'single_push', 'double_push', 'triple_push', 'long_push'];
    return p.length === 2 || (ONE.includes(p[0]) && own.includes(p[2]) && !(p[0] !== 'voltmeter' && p[2] === 'voltage')) ? c : k;
}
function nmc(t, k, text) { const key = chKey(t, k); return '<span class="nm" title="Doppelklick: umbenennen" ondblclick="' + esc('event.stopPropagation();chEdit(this,' + Q(t.id) + ',' + Q(key) + ')') + '">' + esc(text) + '</span>' + (t.names[key] ? realName(chReal(t, k), text) : ''); }
function chReal(t, k) { return label(/^[a-z0-9]+\/\d+$/.test(k) ? k + '/' : k, Object.keys(t.vals)).replace(/ – $/, ''); }
function chOrig(t, key) { const own = t.dev && (t.st.dev_channels || {})[key]; return own || label(/^[a-z0-9]+\/\d+$/.test(key) ? key + '/' : key, Object.keys(t.vals)).replace(/ – $/, ''); }
function chEdit(el, id, key) {
    const t = itemOf(id);
    if (!t) return;
    const cur = t.names[key], al = (meta(t).nalias || {})[key];
    openEditor(el, {value: cur || al || chOrig(t, key), orig: !cur && !!al, origName: chOrig(t, key), save: (n, o) => chSave(id, key, n, o)});
}
async function chSave(id, key, name, orig) {
    const t = itemOf(id), m = meta(t), names = Object.assign({}, m.names), nalias = Object.assign({}, m.nalias), part = {}, cur = t.names[key];
    if (orig) { if (cur) nalias[key] = cur; } else nalias[key] = name;
    if (t.dev && /^[a-z0-9]+\/\d+$/.test(key)) {
        part.devices = JSON.parse(JSON.stringify(CFG.devices));
        const d = part.devices.find(x => x.id === t.dev.id), ch = Array.isArray(d.channels) || !d.channels ? {} : d.channels, own = (t.st.dev_channels || {})[key];
        if (!orig) ch[key] = name; else if (own) ch[key] = own; else delete ch[key];
        d.channels = ch;
        delete names[key];
    } else if (orig) delete names[key]; else names[key] = name;
    return saveMeta(t, {names: names, nalias: nalias}, part, orig ? 'Originalname: ' + chOrig(t, key) : 'Name: ' + name);
}
function nameDone() { ({overview: renderOverview, devices: drawDevs, sensors: () => SUB === 'zigbee' ? drawZigbee() : drawBle(), loxone: drawLx}[TAB] || (() => {}))(); }
// Settings -> Device name in the Shelly itself; its previous name is kept for the way back
async function nameToDevice(id) {
    const t = itemOf(id);
    if (!t || !t.dev) return;
    msg('Trage den Namen im Shelly ein …', true);
    const r = await api('name_set', {__post: 1, dev: id});
    if (r.ok && meta(t).oname === undefined) await saveMeta(t, {oname: r.pending ? t.st.dev_name || '' : r.prev || ''});
    msg(r.ok ? r.result : 'Name im Plugin gespeichert, aber nicht im Shelly: ' + friendly(r.error), r.ok);
}
async function nameSave(id, name, orig) {
    const t = itemOf(id);
    if (!orig && !name) { msg('Bitte einen Namen eingeben.', false); return false; }
    const final = orig ? origName(t) : name, change = {orig: orig};
    if (!orig) change.alias = name; else if (!meta(t).alias && t.name !== origName(t)) change.alias = t.name;       // remembered for the way back
    const part = {};
    if (t.dev) {
        if (CFG.friendly_names && slug(final) !== slug(t.dev.name) && !confirm('Der Friendly Name wird auch für MQTT verwendet. Nach dem Umbenennen müssen die Eingänge und Befehle in Loxone angepasst werden. Fortfahren?')) return false;
        part.devices = JSON.parse(JSON.stringify(CFG.devices));
        part.devices.find(d => d.id === t.dev.id).name = final;
    } else if (t.grp === 'Bluetooth') {
        const c = bleCfg(t.st.addr) || {};
        part.ble = (CFG.ble || []).filter(x => x.addr !== t.st.addr).concat([{addr: t.st.addr, id: c.id || String(t.st.id || '').replace(/^ble_/, ''), name: final, key: c.key || '', enabled: c.enabled !== false}]);      // the id and thus the topics stay
    }
    if (!await saveMeta(t, change, part, 'Name: ' + final)) return false;
    if (t.grp === 'Bluetooth') t.st.name = final;
    if (t.dev) await nameToDevice(t.id);
    return true;
}
// room and category: the choices come from the Loxone project
function assignHtml(t) {
    const m = meta(t), rooms = CFG.lox_rooms || [], cats = CFG.lox_cats || [];
    if (!rooms.length && !cats.length) return '<div class="mut" style="margin-top:8px">Raum und Kategorie: Lies zuerst deine Loxone-Projektdatei ein (.Loxone). Sie wird nur im Browser gelesen.<br><input type="file" data-role="none" accept=".Loxone,.loxone,.xml" aria-label="Loxone-Projektdatei" onchange="loxFile(this.files[0]).then(nameDone)"></div>';
    const sel = (k, l, text) => '<select class="in auto" data-role="none" style="max-width:200px" aria-label="' + text + '" onchange="' + esc('assign(' + Q(t.id) + ',' + Q(k) + ',this.value);this.blur()') + '"><option value="">' + text + ' …</option>' + (m[k] && !l.includes(m[k]) ? [m[k]].concat(l) : l).map(x => '<option' + (x === m[k] ? ' selected' : '') + '>' + esc(x) + '</option>').join('') + '</select>';
    return '<div class="row" style="margin-top:8px">' + sel('room', rooms, 'Raum') + sel('cat', cats, 'Kategorie') + '</div>';
}
async function assign(id, k, v) { const t = itemOf(id); if (t && await saveMeta(t, {[k]: v}, null, (k === 'room' ? 'Raum: ' : 'Kategorie: ') + (v || 'keine Zuordnung')) && TAB === 'overview') renderOverview(); }
function assignText(t) { const m = meta(t); return [m.room ? '📍 ' + esc(m.room) : '', m.cat ? '🏷 ' + esc(m.cat) : ''].filter(x => x).join(' · '); }
// all devices in one list: Shelly, Bluetooth, Zigbee
function allItems() {
    const st = STATE.devices || {};
    return CFG.devices.map(d => { const s = st[d.id] || {}; return {grp: 'Shelly', id: d.id, tid: s.tid || d.id, names: Object.assign({}, d.channels, mnames('s_' + (d.mac || d.id))), name: d.name, kind: s.product || d.product || d.model || 'Shelly', gen: s.gen || d.gen, vals: s.values || {}, online: !!s.online, inputs: s.inputs || [], dev: d, st: s, ts: s.ts}; })
        .concat(Object.values(STATE.ble || {}).filter(b => b.active).map(b => ({grp: 'Bluetooth', id: b.id, names: mnames('b_' + b.addr), name: b.name, kind: b.type === 'trv' ? 'Heizkörperthermostat BLU TRV' : KNOWN[((CFG.meta || {})['b_' + b.addr] || {}).model] || 'Bluetooth-Gerät', vals: b.values || {}, online: !!b.online, events: b.events, st: b, ts: b.ts, trv: b.type === 'trv'})))
        .concat((STATE.zigbee || []).map(z => ({grp: 'Zigbee', id: z.id, names: mnames('z_' + (z.ieee || z.id)), name: zName(z), kind: ((z.vendor || '') + ' ' + (z.model || '')).trim() || 'Zigbee-Gerät', vals: z.values || {}, online: z.online !== false && !!z.ts, events: z.events, st: z, ts: z.ts, exposes: z.exposes || []})));
}
function icon(t) {
    const k = Object.keys(t.vals).join(' '), n = (t.kind + ' ' + (t.dev ? t.dev.app + ' ' + t.dev.model : '')).toLowerCase();
    if (t.trv || /thermostat|trv/.test(k + n)) return '🔥';
    if (/cover\//.test(k)) return '🪟';
    if (/(light|rgbw?|cct|rgbcct)\/\d/.test(k) || (t.grp === 'Zigbee' && /brightness/.test(k))) return '💡';
    if (/smoke/.test(k + n)) return '🚨';
    if (/flood|leak/.test(k + n)) return '💧';
    if (/window|door|contact|opening/.test(k)) return '🚪';
    if (/motion|occupancy/.test(k)) return '🏃';
    if (/switch\/\d/.test(k)) return /plug|plg/.test(n) ? '🔌' : '⚡';
    if (/em1?\//.test(k) || /pm1\//.test(k)) return '📈';
    if (/temperature|tC/.test(k) && !/switch/.test(k) && t.grp !== 'Shelly' || /temperature\/\d/.test(k)) return '🌡️';
    if (t.grp === 'Zigbee' && t.exposes.includes('state')) return '🔌';
    if (t.grp === 'Bluetooth') return '🔘';
    return '📶';
}

// Product picture: only linked at the manufacturer (nothing is copied into the plugin), own symbol when there is none.
// No referrer, so the manufacturer does not learn the address of the LoxBerry.
const NOPIC = new Set();
function picsOn() { return store('pics') === '1'; }        // off unless switched on: the browser would ask shelly.cloud
// devices without a known model: guess it from sensors and actuators (the pictures of these models exist at the manufacturer)
const KNOWN = {'SBDW-002C': 'Shelly BLU Door/Window', 'SBHT-003C': 'Shelly BLU H&T', 'SBHT-203C': 'Shelly BLU H&T Display ZB', 'SBMO-003Z': 'Shelly BLU Motion', 'SBBT-002C': 'Shelly BLU Button', 'SBBT-004CEU': 'Shelly BLU Wall Switch 4', 'SBBT-004CUS': 'Shelly BLU RC Button 4', 'SBRC-005B': 'Shelly BLU Remote Control', 'SBDI-003E': 'Shelly BLU Distance', 'SBWS-90CM': 'Ecowitt WS90 Wetterstation', 'SBTR-001AEU': 'Shelly BLU TRV',
    'SHSW-1': 'Shelly 1', 'SHSW-PM': 'Shelly 1PM', 'SHSW-25': 'Shelly 2.5', 'SHPLG-S': 'Shelly Plug S', 'SHIX3-1': 'Shelly i3', 'SHEM': 'Shelly EM', 'SHEM-3': 'Shelly 3EM', 'SHUNI-1': 'Shelly Uni', 'SHDM-2': 'Shelly Dimmer 2', 'SHRGBW2': 'Shelly RGBW2', 'SHHT-1': 'Shelly H&T', 'SHWT-1': 'Shelly Flood', 'SHDW-2': 'Shelly Door/Window 2', 'SHSM-01': 'Shelly Smoke', 'SHGS-1': 'Shelly Gas', 'SHMOS-02': 'Shelly Motion 2', 'SHBTN-2': 'Shelly Button 1', 'SHTRV-01': 'Shelly TRV',
    'SNSW-001X16EU': 'Shelly Plus 1', 'SNSW-001P16EU': 'Shelly Plus 1PM', 'SNSW-002P16EU': 'Shelly Plus 2PM', 'SNSN-0024X': 'Shelly Plus i4', 'SNPL-00112EU': 'Shelly Plus Plug S', 'SNSN-0013A': 'Shelly Plus H&T', 'SNSN-0031Z': 'Shelly Plus Smoke', 'SNDC-0D4P10WW': 'Shelly Plus RGBW PM', 'SNSN-0043X': 'Shelly Plus Uni', 'SNGW-BT01': 'Shelly BLU Gateway', 'SNPM-001PCEU16': 'Shelly Plus PM Mini', 'SPSW-001PE16EU': 'Shelly Pro 1PM', 'SPSW-002PE16EU': 'Shelly Pro 2PM', 'SPSW-004PE16EU': 'Shelly Pro 4PM', 'SPEM-003CEBEU': 'Shelly Pro 3EM', 'SPEM-002CEBEU50': 'Shelly Pro EM',
    'S3SW-001X16EU': 'Shelly 1 Gen3', 'S3SW-001P16EU': 'Shelly 1PM Gen3', 'S3SW-002P16EU': 'Shelly 2PM Gen3', 'S3SN-0024X': 'Shelly i4 Gen3', 'S3PM-001PCEU16': 'Shelly PM Mini Gen3', 'S3PL-00112EU': 'Shelly Plug S Gen3', 'S3SN-0U12A': 'Shelly H&T Gen3', 'S3DM-0010WW': 'Shelly Dimmer Gen3', 'S3EM-002CXCEU': 'Shelly EM Gen3', 'S3EM-003CXCEU63': 'Shelly 3EM Gen3', 'S3GW-1DBT001': 'Shelly BLU Gateway Gen3',
    'S4SW-001X16EU': 'Shelly 1 Gen4', 'S4SW-001P16EU': 'Shelly 1PM Gen4', 'S4SW-002P16EU': 'Shelly 2PM Gen4', 'S4SN-0071A': 'Shelly Flood Gen4', 'S4PL-00416EU': 'Shelly Power Strip 4 Gen4', 'S4EM-001PXCEU16': 'Shelly EM Mini Gen4'};
function suggest(t) {
    const v = t.vals || {}, k = Object.keys(v), ev = (t.events || []).join(' '), has = rx => k.some(x => rx.test(x)), out = [], add = (...m) => m.forEach(x => { if (KNOWN[x] && !out.includes(x)) out.push(x); });
    if (t.grp === 'Bluetooth' || (t.grp === 'Zigbee' && /shelly/i.test(t.kind))) {
        const btn = new Set([...ev.matchAll(/button\/(\d+)\//g)].map(m => m[1])), many = btn.size > 1 || [...btn].some(x => +x > 0);
        if (t.trv || has(/^target_C$/)) add('SBTR-001AEU');
        if (has(/^(speed|direction|precipitation|uv_index)$/)) add('SBWS-90CM');
        if (has(/^distance/)) add('SBDI-003E');
        if (has(/^(window|door|opening|contact)$/)) add('SBDW-002C');
        if (has(/^(motion|occupancy)$/)) add('SBMO-003Z');
        if (has(/^temperature/) && has(/^humidity/)) add('SBHT-003C', 'SBHT-203C');
        if (/rotate_|dimmer/.test(ev) || has(/^channel$/) || /channel\//.test(ev)) add('SBRC-005B');
        if (many) add('SBBT-004CEU', 'SBBT-004CUS', 'SBRC-005B');
        else if (btn.size || (has(/^battery/) && !out.length)) add('SBBT-002C', ...(btn.size ? [] : ['SBBT-004CEU', 'SBRC-005B']));
        return out;
    }
    if (!t.dev) return out;
    // the product name the device reports counts more than its components
    const norm = x => String(x || '').toLowerCase().replace(/^shelly\s*/, '').replace(/[^a-z0-9]/g, ''), self = norm(t.kind);
    if (self) add(...Object.keys(KNOWN).filter(x => !x.startsWith('SB') && norm(KNOWN[x]) === self));
    const g = +t.gen || 0, n = rx => new Set(k.filter(x => rx.test(x)).map(x => x.split('/')[1])).size, sw = n(/^switch\/\d+\/output/), pm = has(/^(switch|light)\/\d+\/power/), cover = n(/^cover\//), light = has(/^light\//), rgb = has(/^rgbw?\//), inp = Math.max(n(/^input\//), (t.inputs || []).length);
    const by = (...a) => add(...[a[g - 1]].filter(x => x));       // one model per generation
    if (has(/^thermostat\//)) by('SHTRV-01');
    if (has(/^smoke\//)) by('SHSM-01', 'SNSN-0031Z');
    if (has(/^flood\//)) by('SHWT-1', '', '', 'S4SN-0071A');
    if (has(/^gas/)) by('SHGS-1');
    if (has(/^door\//)) by('SHDW-2');
    if (has(/^motion\//)) by('SHMOS-02');
    if (has(/^temperature\/0\//) && has(/^humidity\/0\//) && !sw) by('SHHT-1', 'SNSN-0013A', 'S3SN-0U12A');
    if (has(/^em\/0\//)) by('SHEM-3', 'SPEM-003CEBEU', 'S3EM-003CXCEU63');
    if (has(/^em1\//)) by(n(/^em1\//) > 2 ? 'SHEM-3' : 'SHEM', 'SPEM-002CEBEU50', 'S3EM-002CXCEU', 'S4EM-001PXCEU16');
    if (has(/^pm1\//)) by('', 'SNPM-001PCEU16', 'S3PM-001PCEU16');
    if (rgb) by('SHRGBW2', 'SNDC-0D4P10WW');
    if (light && !rgb) by('SHDM-2', '', 'S3DM-0010WW');
    if (sw >= 4) by('', 'SPSW-004PE16EU', '', 'S4PL-00416EU');
    else if (cover || sw === 2) by('SHSW-25', 'SNSW-002P16EU', 'S3SW-002P16EU', 'S4SW-002P16EU');
    else if (sw === 1 && pm) { if (inp) by('SHSW-PM', 'SNSW-001P16EU', 'S3SW-001P16EU', 'S4SW-001P16EU'); else by('SHPLG-S', 'SNPL-00112EU', 'S3PL-00112EU'); if (inp) by('SHPLG-S', 'SNPL-00112EU', 'S3PL-00112EU'); else by('SHSW-PM', 'SNSW-001P16EU', 'S3SW-001P16EU', 'S4SW-001P16EU'); }
    else if (sw === 1) by('SHSW-1', 'SNSW-001X16EU', 'S3SW-001X16EU', 'S4SW-001X16EU');
    else if (inp >= 3) by('SHIX3-1', 'SNSN-0024X', 'S3SN-0024X');
    else if (inp === 1 && !sw && !out.length) by('SHBTN-2');
    if (!out.length && (t.st.ble_gateway || /blu ?gw|gateway/i.test(t.kind))) by('', 'SNGW-BT01', 'S3GW-1DBT001');
    return out;
}
// '' = nothing to ask (model known, own choice, declined)
function guess(t) { const m = meta(t); if (m.model || m.nomodel || (modelOf(t) && !NOPIC.has(modelOf(t)))) return ''; return suggest(t)[0] || ''; }
function guessHtml(t) {
    const g = guess(t);
    return !g ? '' : '<div class="info gs"><span>🔎 Vermutlich: <b>' + esc(KNOWN[g]) + '</b></span><span class="sp"></span>' + btn('Ja', 'setModel(' + Q(t.id) + ',' + Q(g) + ')', 'pri sm') + btn('Andere', 'askModel(' + Q(t.id) + ')', 'sm') + btn('Nein', 'setModel(' + Q(t.id) + ',"")', 'sm') + '</div>';
}
async function setModel(id, m) { const t = itemOf(id); fwClose(); if (t && await saveMeta(t, {model: m, nomodel: !m}, null, m ? 'Modell: ' + KNOWN[m] : 'Kein Herstellerbild')) nameDone(); }
async function autoModel(id) { const t = itemOf(id); fwClose(); if (t && await saveMeta(t, {model: '', nomodel: false}, null, 'Automatisch')) nameDone(); }
function askModel(id) {
    const t = itemOf(id), s = suggest(t), rest = Object.keys(KNOWN).filter(x => !s.includes(x) && (t.grp === 'Shelly' ? !x.startsWith('SB') : x.startsWith('SB'))).sort((a, b) => KNOWN[a].localeCompare(KNOWN[b]));
    fwClose();
    const box = document.createElement('div');
    box.id = 'sh-fw';
    const opt = m => '<button type="button" data-role="none" class="fwo" onclick="' + esc('setModel(' + Q(id) + ',' + Q(m) + ')') + '">' + (picsOn() ? '<img alt="" loading="lazy" width="36" height="36" referrerpolicy="no-referrer" src="https://control.shelly.cloud/images/device_images/' + esc(m) + '.png">' : '') + '<span><b>' + esc(KNOWN[m]) + '</b><small>' + esc(m) + '</small></span></button>';
    box.innerHTML = '<div class="dlg" role="dialog" aria-modal="true" aria-label="Modell wählen"><div class="row"><h2 style="flex:1">Was ist „' + esc(t.name) + '“?</h2>' + btn('✕', 'fwClose()', 'sm') + '</div>' + (s.length ? '<p class="mut">Passt zu den Sensoren und Aktoren:</p>' + s.map(opt).join('') : '') + '<p class="mut" style="margin-top:10px">Alle Modelle:</p>' + rest.map(opt).join('') + '<div class="row">' + btn('Kein Herstellerbild', 'setModel(' + Q(id) + ',"")') + btn('Automatisch', 'autoModel(' + Q(id) + ')') + '</div></div>';
    box.onclick = e => { if (e.target === box) fwClose(); };
    $('sh-app').appendChild(box);
}
function modelOf(t) {
    const own = t.dev || t.grp === 'Bluetooth' || t.grp === 'Zigbee' ? meta(t).model : '';
    if (own) return own;
    if ((t.dev || t.grp === 'Bluetooth' || t.grp === 'Zigbee') && meta(t).nomodel) return '';
    if (t.grp === 'Zigbee' && !/shelly/i.test((t.st || {}).vendor || '')) return '';
    const m = t.dev ? (t.st || {}).model || t.dev.model : t.trv ? 'SBTR-001AEU' : ((t.st || {}).model || (String((t.st || {}).name || t.name || '').match(/\bSB[A-Z]{2}-[0-9A-Z]{4,}\b/) || [])[0]);
    return /^S[A-Z0-9]{2,5}-[A-Z0-9-]{1,20}$/i.test(m || '') ? m : '';
}
function pic(t, sym) {
    const known = modelOf(t), g = picsOn() && t.id && (t.dev || t.grp) && (!known || NOPIC.has(known)) ? guess(itemOf(t.id) || t) : '', m = picsOn() ? g || known : '';
    return !m || NOPIC.has(m) ? sym : '<span>' + sym + '</span><img class="pic' + (g ? ' maybe' : '') + '" alt=""' + (g ? ' title="Vermutlich ' + esc(KNOWN[g]) + '"' : '') + ' onload="this.previousSibling.remove();this.classList.add(\'ok\')" referrerpolicy="no-referrer" src="https://control.shelly.cloud/images/device_images/' + esc(m) + '.png" onerror="' + esc('noPic(this,' + Q(m) + ')') + '">';
}
function noPic(img, m) { NOPIC.add(m); img.remove(); }
function guessBtn(id) { const t = itemOf(id), g = t && guess(t); return g ? btn('🔎 ' + esc(KNOWN[g]) + '?', 'askModel(' + Q(id) + ')', 'sm') : ''; }

/* ------------------------------------------------------------------ frame */
const STYLES = [['', 'Aktuell', 'hell, grün'], ['loxone', 'Loxone', 'dunkelgrau, grün'], ['shelly', 'Shelly', 'dunkelblau, blau']];
function applyStyle(s) { const v = s === undefined ? CFG.style || '' : s; STYLES.forEach(x => { if (x[0]) $('sh-app').classList.toggle('th-' + x[0], x[0] === v); }); }
async function setStyle(v) { applyStyle(v); if (await saveCfg({general: {style: v}}, 'Stil gespeichert') && TAB === 'settings') renderSettings(); }
async function load() {
    const r = await api('get');
    if (!r.ok) { $('sh-root').innerHTML = '<div class="card err">' + esc(r.error) + '</div>'; return; }
    CFG = r.cfg; STATE = r.state || {}; DAEMON = r.daemon;
    $('sh-app').classList.toggle('expert', expert());
    applyStyle();
    drawStatus(r.stale);
    ({overview: renderOverview, devices: renderDevices, sensors: renderSensors, loxone: renderLoxone, settings: renderSettings})[TAB]();
}
function drawStatus(stale) {
    const bad = [];
    if (DAEMON !== 'running') bad.push('Der Dienst läuft nicht. ' + btn('Dienst starten', 'daemon("start")', 'sm pri'));
    else {
        if (!STATE.mqtt) bad.push('Keine Verbindung zum MQTT-Broker – der Miniserver bekommt keine Werte. Ist im LoxBerry das MQTT-Gateway aktiv?');
        if (stale) bad.push('Der Dienst reagiert gerade nicht. ' + btn('Neu starten', 'daemon("restart")', 'sm'));
        if (STATE.coiot_error) bad.push('Schnelle Meldungen von Gen1-Geräten sind nicht möglich (UDP-Port 5683 ist belegt).');
        if (STATE.ws_error) bad.push('Batteriegeräte können sich nicht melden (Port ' + esc(CFG.ws_port || 8098) + ' ist belegt).');
    }
    $('sh-status').innerHTML = bad.map(b => '<div class="upd" style="margin:0 0 12px">⚠️ <span>' + b + '</span></div>').join('');
}
async function refreshState() {
    if (document.hidden || TAB !== 'overview' || Date.now() < HOLD || NAMEED) return;
    const r = await api('state');
    if (!r.ok) return;
    STATE = r.state || {};
    const a = document.activeElement;
    if (!a || !$('sh-root').contains(a) || !['INPUT', 'SELECT'].includes(a.tagName)) renderOverview();
}
async function daemon(w) { msg('Einen Moment …', true); const r = await api('daemon', {__post: 1, w: w}); msg(r.ok ? (w === 'stop' ? 'Dienst gestoppt' : 'Dienst läuft') : r.error, r.ok); setTimeout(load, 1500); }

/* ------------------------------------------------------------------ firmware selection */
let FW = null;
async function fwOpen(id) {
    const t = itemOf(id);
    fwClose();
    const box = document.createElement('div');
    box.id = 'sh-fw';
    box.innerHTML = '<div class="dlg" role="dialog" aria-modal="true" aria-label="Firmware"><div class="row"><h2 style="flex:1">Firmware: ' + esc(t.name) + '</h2>' + btn('✕', 'fwClose()', 'sm') + '</div><div id="fwb"><p class="mut">Frage das Gerät ab …</p></div></div>';
    box.onclick = e => { if (e.target === box) fwClose(); };
    $('sh-app').appendChild(box);
    const r = await api('fw_list', {dev: id});
    if (!$('fwb')) return;
    if (!r.ok) { $('fwb').innerHTML = '<p class="err">' + esc(friendly(r.error)) + (t.dev.sleepy ? ' – Batteriegerät bitte aufwecken (Taste drücken) und noch einmal öffnen.' : '') + '</p>'; return; }
    FW = Object.assign(r, {id: id});
    const opt = (v, title, sub, dis) => '<label class="fwo' + (dis ? ' off' : '') + '"><input type="radio" name="fwsel" data-role="none" value="' + v + '"' + (dis ? ' disabled' : '') + (v === (r.stable ? 'stable' : '') ? ' checked' : '') + ' onchange="fwSel()"><span><b>' + title + '</b><small>' + sub + '</small></span></label>';
    $('fwb').innerHTML = '<p>Installiert: <b>' + esc(r.current || '–') + '</b></p>' +
        opt('stable', 'Stabil' + (r.stable ? ' ' + esc(r.stable) : ''), r.stable ? 'Empfohlen' : 'Keine neuere stabile Version verfügbar', !r.stable) +
        opt('beta', 'Beta' + (r.beta ? ' ' + esc(r.beta) : ''), r.beta ? 'Vorabversion zum Testen, kann Fehler enthalten' : 'Keine Beta verfügbar', !r.beta) +
        '<div class="x">' + opt('url', 'Eigene Adresse', 'Firmware-Datei von einer URL, z. B. eine ältere Version') + '<input class="in" data-role="none" id="fwurl" style="max-width:100%;display:none" placeholder="http://…/firmware.zip"></div>' +
        (r.alt.length ? '<p class="mut" style="margin-top:10px"><b>Alternative Firmware</b> (nur über die Seite des Shelly installierbar): ' + r.alt.map(a => esc(a.name) + (a.version ? ' ' + esc(a.version) : '') + (a.desc ? ' – ' + esc(a.desc) : '')).join('; ') + '</p>' : '') +
        '<div class="info" style="margin-top:12px">Das Gerät startet neu und darf währenddessen nicht vom Strom getrennt werden.</div><div class="row">' + btn('Installieren', 'fwInstall()', 'pri') + btn('Abbrechen', 'fwClose()') + '<span class="sp"></span>' + (t.dev ? openBtn(t.dev) : '') + '</div>';
    fwSel();
}
function fwClose() { const b = $('sh-fw'); if (b) b.remove(); FW = null; }
// all Shellys at once: ask every device, then start the stable updates that were ticked
async function fwAllOpen() {
    fwClose();
    const box = document.createElement('div');
    box.id = 'sh-fw';
    box.innerHTML = '<div class="dlg" role="dialog" aria-modal="true" aria-label="Alle aktualisieren"><div class="row"><h2 style="flex:1">Alle Shellys aktualisieren</h2>' + btn('✕', 'fwClose()', 'sm') + '</div><div id="fwb"><p class="mut">Frage alle Geräte nach neuer Firmware … (bis zu einer Minute)</p></div></div>';
    box.onclick = e => { if (e.target === box) fwClose(); };
    $('sh-app').appendChild(box);
    const r = await api('fw_check_all');
    if (!$('fwb')) return;
    if (!r.ok) { $('fwb').innerHTML = '<p class="err">' + esc(friendly(r.error)) + '</p>'; return; }
    FW = {all: r};
    const list = (l, f) => l.map(f).join('');
    $('fwb').innerHTML = (r.update.length
        ? '<p>Neue <b>stabile</b> Firmware für ' + r.update.length + ' Gerät' + (r.update.length === 1 ? '' : 'e') + ':</p>' + list(r.update, x => '<label class="fwo"><input type="checkbox" data-role="none" name="fwall" value="' + esc(x.id) + '" checked onchange="fwAllCount()"><span><b>' + esc(x.name) + '</b><small>' + esc(x.current || '?') + ' → ' + esc(x.to) + '</small></span></label>') +
          '<div class="info" style="margin-top:12px">Die Geräte starten nach dem Update neu; Ausgänge können dabei kurz schalten. Nicht vom Strom trennen. Den Fortschritt zeigt die Übersicht.</div><div class="row">' + btn('Aktualisieren', 'fwAllGo()', 'pri') + btn('Abbrechen', 'fwClose()') + '<span class="mut" id="fwcnt"></span></div>'
        : '<p><span class="chip ok">✓ Alle erreichbaren Shellys sind aktuell</span></p>') +
        (r.current.length ? details('fwcur', 'Aktuell (' + r.current.length + ')', list(r.current, x => '<div class="mut">' + esc(x.name) + (x.current ? ' · ' + esc(x.current) : '') + '</div>')) : '') +
        (r.skip.length ? details('fwskip', 'Übersprungen (' + r.skip.length + ')', list(r.skip, x => '<div class="mut">' + esc(x.name) + ': ' + esc(x.why) + '</div>')) : '') +
        (r.fail.length ? details('fwfail', 'Nicht erreichbar (' + r.fail.length + ')', list(r.fail, x => '<div class="mut">' + esc(x.name) + ': ' + esc(friendly(x.why)) + '</div>')) : '');
    fwAllCount();
}
function fwAllPicked() { return [...document.querySelectorAll('input[name=fwall]:checked')].map(e => e.value); }
function fwAllCount() { const n = fwAllPicked().length, c = $('fwcnt'); if (c) c.textContent = n + ' ausgewählt'; }
async function fwAllGo() {
    const ids = fwAllPicked(), all = FW && FW.all;
    if (!all || !ids.length) { msg('Bitte mindestens ein Gerät anhaken.', false); return; }
    if (!confirm(ids.length + ' Gerät' + (ids.length === 1 ? '' : 'e') + ' jetzt aktualisieren? Sie starten danach neu.')) return;
    const to = {};
    all.update.filter(x => ids.includes(x.id)).forEach(x => { to[x.id] = x.to; });
    msg('Starte die Updates …', true);
    const r = await api('fw_all', {}, {ids: to});
    if (!r.ok) { msg(friendly(r.error), false); return; }
    (r.started || []).forEach(x => { const s = (STATE.devices || {})[x.id]; if (s) s.ota = {state: 'running', since: Date.now() / 1000, from: s.fw || '', to: x.to}; });
    const bad = (r.fail || []).concat(r.skip || []);
    msg(r.started.length + ' Update' + (r.started.length === 1 ? '' : 's') + ' gestartet' + (bad.length ? ', nicht gestartet: ' + bad.map(x => x.name).join(', ') : ''), !bad.length);
    HOLD = Date.now() + 3500;
    fwClose();
    if (TAB === 'overview') renderOverview();
}
function fwChoice() { const c = document.querySelector('input[name=fwsel]:checked'); return c ? c.value : ''; }
function fwSel() { const u = $('fwurl'); if (u) u.style.display = fwChoice() === 'url' ? '' : 'none'; }
async function fwInstall() {
    const c = fwChoice(), url = c === 'url' ? $('fwurl').value.trim() : '', t = itemOf(FW.id);
    if (!c) { msg('Bitte eine Firmware auswählen.', false); return; }
    if (c === 'url' && !/^https?:\/\/\S+$/.test(url)) { msg('Bitte eine Adresse eingeben, die mit http:// oder https:// beginnt.', false); return; }
    const to = c === 'url' ? '' : FW[c];
    if (!confirm(c === 'url' ? 'Firmware von dieser Adresse auf „' + t.name + '“ installieren? Eine falsche Datei kann das Gerät unbrauchbar machen. Fortfahren?' : (c === 'beta' ? 'Beta-Version ' : 'Version ') + to + ' auf „' + t.name + '“ installieren? Das Gerät startet danach neu.')) return;
    const r = await api('fw_install', {}, {dev: FW.id, stage: c, url: url, to: to});
    msg(r.ok ? r.result : friendly(r.error), r.ok);
    if (!r.ok) return;
    const x = (STATE.devices || {})[FW.id];
    if (x) x.ota = {state: 'running', since: Date.now() / 1000, from: x.fw || '', to: to};
    HOLD = Date.now() + 3500;
    fwClose();
    if (TAB === 'overview') renderOverview();
}

/* ------------------------------------------------------------------ Übersicht */
let FLT = '', GRP = 'all', ROOM = store('room') || '', CAT = store('cat') || '';
function pickRoom(v) { ROOM = v; store('room', v); refilter(); }
function pickCat(v) { CAT = v; store('cat', v); refilter(); }
function refilter() { if (TAB === 'overview') renderOverview(); else { applyF(); lxFollow(); } }
/* search + room + category of the lists (Geräte, Bluetooth & Zigbee, Loxone): rows are only hidden, so nothing typed in them gets lost */
let fTimer = 0;
function fText(t) { const m = meta(t), d = t.dev || {}, s = t.st || {}; return [t.name, t.kind, m.room, m.cat, t.id, d.product, d.model, s.ip || d.ip, d.mac, s.addr, s.name, s.vendor, s.model].concat(Object.values(t.names || {})).filter(x => x).join(' ').toLowerCase(); }
function fHit(t) { const m = meta(t), f = FLT.trim().toLowerCase(); return (!ROOM || m.room === ROOM) && (!CAT || m.cat === CAT) && (!f || fText(t).includes(f)); }
// free: not added yet, has no room -> only the search applies
function fItem(t, html, free) { const m = meta(t); return '<div class="fitem" data-f="' + esc(fText(t)) + '" data-room="' + esc(m.room || '') + '" data-cat="' + esc(m.cat || '') + '"' + (free ? ' data-free="1"' : '') + '>' + html + '</div>'; }
function fItems() { return TAB === 'devices' ? allItems().filter(t => t.dev) : TAB === 'sensors' ? allItems().filter(t => t.grp === (SUB === 'zigbee' ? 'Zigbee' : 'Bluetooth')) : allItems(); }
function filterBar() {
    return '<div class="row fbar" id="fbar"><input class="in auto" type="search" data-role="none" id="fq" aria-label="Gerät suchen" placeholder="🔍 Gerät suchen" value="' + esc(FLT) + '" oninput="FLT=this.value;applyF();lxFollow()"><span class="row" id="fsel"></span><span class="mut" id="fn" role="status"></span><span id="fx"></span></div>';
}
function clearF() { FLT = ''; ROOM = CAT = ''; store('room', ''); store('cat', ''); if ($('fq')) $('fq').value = ''; applyF(); lxFollow(); }
function applyF() {
    if (!$('fbar')) return;
    const all = fItems(), sel = roomFilter(all, true), f = FLT.trim().toLowerCase(), on = !!(f || ROOM || CAT), rows = [...document.querySelectorAll('.fitem')];
    if (!$('fsel').contains(document.activeElement)) $('fsel').innerHTML = sel;
    rows.forEach(e => { const d = e.dataset; e.style.display = (d.free || ((!ROOM || d.room === ROOM) && (!CAT || d.cat === CAT))) && (!f || d.f.includes(f)) ? '' : 'none'; });
    const n = rows.length ? rows.filter(e => e.style.display !== 'none').length : all.filter(fHit).length, total = rows.length || all.length;
    $('fn').textContent = on ? n ? n + ' von ' + total : 'Nichts gefunden' : '';
    $('fx').innerHTML = on ? btn('✕ Filter löschen', 'clearF()', 'sm') : '';
    $('fbar').style.display = total || on ? '' : 'none';
    document.querySelectorAll('.fhint').forEach(e => { e.style.display = on ? '' : 'none'; });
    if ($('lxdev')) $('lxdev').innerHTML = lxOpts();
}
// Loxone -> Einzeln: the list offers the hits and the shown device
function lxOpts() { return allItems().filter(x => x.id === LX.dev || fHit(x)).map(x => '<option value="' + esc(x.id) + '"' + (x.id === LX.dev ? ' selected' : '') + '>' + esc(x.name) + (fHit(x) ? '' : ' (nicht im Filter)') + '</option>').join(''); }
function lxFollow() {       // after changing the filter: go to the first hit
    clearTimeout(fTimer);
    if (TAB !== 'loxone' || LX.what !== 'in') return;
    fTimer = setTimeout(() => {
        const l = allItems().filter(fHit);
        if ($('lxdev') && l.length && !l.some(x => x.id === LX.dev)) { LX.dev = l[0].id; LX.flt = ''; drawLx(); }
    }, 450);
}
function roomFilter(items, plain) {
    const of = k => [...new Set(items.map(t => meta(t)[k]).filter(x => x))].sort((a, b) => a.localeCompare(b)), r = of('room'), c = of('cat');
    if (!r.includes(ROOM)) ROOM = '';
    if (!c.includes(CAT)) CAT = '';
    const sel = (l, cur, fn, all) => !l.length ? '' : '<select class="in auto" data-role="none" aria-label="' + all + '" onchange="' + fn + '(this.value)"><option value="">' + all + '</option>' + l.map(x => '<option' + (x === cur ? ' selected' : '') + '>' + esc(x) + '</option>').join('') + '</select>';
    const h = sel(r, ROOM, 'pickRoom', 'Alle Räume') + sel(c, CAT, 'pickCat', 'Alle Kategorien');
    return plain ? h : h ? '<div class="row" style="margin-bottom:14px">' + h + '</div>' : '';
}
function otaRun(t) { const o = t.st.ota; return !!o && ['running', 'restart', 'step'].includes(o.state); }
function otaPct(t) { const o = t.st.ota; return o.state === 'restart' ? ' (startet neu)' : o.state === 'step' ? ' (' + o.text + ' installiert' + (o.to ? ', weiter zu ' + o.to : '') + ')' : o.pct === null || o.pct === undefined ? '' : ' (' + o.pct + ' %)'; }
function otaBox(t) {
    const o = t.dev && t.st.ota;
    if (!o) return '';
    if (otaRun(t)) return '<div class="upd"><div style="width:100%">⏳ <b>Update läuft' + esc(otaPct(t)) + '</b> <span class="mut">seit ' + ago(o.since) + (o.to && o.state !== 'step' ? ' · ' + esc(o.from) + ' → ' + esc(o.to) : '') + '</span><div class="bar" style="margin:6px 0 0"><i style="width:' + (o.pct === null || o.pct === undefined ? 8 : +o.pct) + '%"></i></div></div></div>';
    return o.state === 'done' ? '<div class="upd" style="background:var(--okb)">✓ Update fertig' + (o.text ? ' (' + esc(o.text) + ')' : '') + '</div>' : '<div class="upd">⚠ Update fehlgeschlagen' + (o.text ? ': ' + esc(o.text) : '') + '</div>';
}
function longText(l) {
    const left = l.until - Date.now() / 1000, n = (STATE.discovered || []).filter(x => x.seen >= l.started && !CFG.devices.some(d => d.mac === x.mac)).length;
    return 'Lange Gerätesuche läuft noch <b>' + (left > 3600 ? Math.ceil(left / 3600) + ' h' : Math.max(1, Math.ceil(left / 60)) + ' min') + '</b> – ' + (n === 1 ? '1 neues Gerät' : n + ' neue Geräte') + ' bisher';
}
function renderOverview() {
    const items = allItems(), root = $('sh-root'), neu = (STATE.discovered || []).length;
    if (!items.length) {
        root.innerHTML = '<div class="card empty"><div class="ico">📡</div><h2>Willkommen beim Shelly Manager</h2><p class="mut">In drei Schritten zu deinen Geräten in Loxone:</p>' +
            '<p>1. Geräte suchen &nbsp;→&nbsp; 2. Geräte hinzufügen &nbsp;→&nbsp; 3. Werte in Loxone übernehmen</p>' +
            '<a class="btn pri big" style="color:#fff;text-decoration:none" href="index.php?tab=devices&amp;sub=scan">Geräte suchen</a><p style="margin-top:12px"><a class="btn" style="text-decoration:none" href="index.php?tab=devices">🔋 Lange suchen (bis 36 h, für Batteriegeräte)</a></p>' + (neu ? '<p class="mut" style="margin-top:12px">' + neu + ' Gerät(e) wurden schon entdeckt.</p>' : '') + '</div>';
        return;
    }
    const off = items.filter(t => !t.online && !(t.dev && (t.dev.sleepy || !t.dev.enabled))), upd = items.filter(t => t.vals['sys/update'] && !(t.dev && otaRun(t)));
    const run = items.filter(t => t.dev && otaRun(t)), l = STATE.longscan, long = l && l.until > Date.now() / 1000;
    const alarm = items.filter(t => Object.entries(t.vals).some(e => /(smoke|flood|gas)(\/\d+\/alarm)?$/.test(e[0]) && e[1] === true));
    const grps = ['Shelly', 'Bluetooth', 'Zigbee'].filter(g => items.some(t => t.grp === g));
    root.innerHTML = (run.length ? '<div class="info"><b>⏳ ' + (run.length > 1 ? run.length + ' Updates laufen' : 'Ein Update läuft') + '</b> – bitte die Geräte nicht vom Strom trennen: ' + run.map(t => esc(t.name) + otaPct(t)).join(', ') + '</div>' : '') +
        (STATE.catalog_busy ? '<div class="info">🔍 Es wird gerade beim Hersteller nach neuen Geräten gesucht.</div>' : '') + (long ? '<div class="info row"><span>🔋 ' + longText(l) + '</span><span class="sp"></span><a class="btn sm" href="index.php?tab=devices">Ansehen</a></div>' : '') + (STATE.catalog_new ? '<div class="info row"><span>🆕 Der Hersteller hat <b>neue Geräte oder API-Funktionen</b> veröffentlicht.</span><span class="sp"></span><a class="btn sm" href="index.php?tab=settings&amp;sub=updates">Ansehen</a></div>' : '') + (neu ? '<div class="info row"><span>📡 <b>' + neu + ' neue' + (neu === 1 ? 's Gerät' : ' Geräte') + '</b> im Netzwerk gefunden.</span><span class="sp"></span><a class="btn sm" href="index.php?tab=devices">Ansehen</a></div>' : '') +
        '<div class="row" style="margin-bottom:14px"><span class="chip ok">✓ ' + items.filter(t => t.online).length + ' erreichbar</span>' + (off.length ? '<span class="chip bad">' + off.length + ' nicht erreichbar</span>' : '') + (run.length ? '<span class="chip warn">⏳ ' + run.length + ' Update' + (run.length > 1 ? 's laufen' : ' läuft') + '</span>' : '') + (upd.length ? '<span class="chip warn">' + upd.length + ' Update' + (upd.length > 1 ? 's' : '') + ' verfügbar</span>' : '') + (CFG.devices.length ? btn('⬆ Alle aktualisieren', 'fwAllOpen()', 'sm' + (upd.length ? ' pri' : '')) : '') +
        alarm.map(t => '<span class="chip bad">🚨 ' + esc(t.name) + '</span>').join('') + '<span class="sp"></span>' + (items.length > 8 ? '<input class="in auto" data-role="none" placeholder="Gerät suchen" value="' + esc(FLT) + '" oninput="FLT=this.value;drawCards()">' : '') + '</div>' +
        (grps.length > 1 ? seg([['all', 'Alle']].concat(grps.map(g => [g, g])), GRP, 'setGrp') : '') + roomFilter(items) + '<div class="grid" id="cards"></div>';
    drawCards();
    const go = new URLSearchParams(location.search).get('dev');
    if (go && !GONE) { GONE = true; setTimeout(() => gotoCard(go), 50); }
}
let GONE = false;
function setGrp(g) { GRP = g; renderOverview(); }
// the Shellys a Bluetooth device is received by; component = the Shelly can send the values itself, script = MQTT only
function bleGws(t) { return Object.entries((t.st || {}).gateways || {}).map(g => ({dev: CFG.devices.find(d => d.id === g[0]), via: g[1]})).filter(g => g.dev); }
function bleRx(t) {
    if (t.grp !== 'Bluetooth') return null;
    const l = bleGws(t).filter(g => g.via !== 'script' && g.dev.enabled), best = l.find(g => g.dev.id === (t.st || {}).last_gw) || l[0];
    return best ? best.dev : null;
}
function bleLxUrl(t) { const d = bleRx(t); return 'index.php?tab=loxone&what=in&dev=' + encodeURIComponent(d ? d.id : t.id) + (d ? '&flt=' + encodeURIComponent(t.name) : '&via=mqtt'); }
function gwLinks(t) {
    return bleGws(t).map(g => '<a href="index.php?tab=overview&amp;dev=' + encodeURIComponent(g.dev.id) + '"' + (TAB === 'overview' ? ' onclick="' + esc('event.preventDefault();gotoCard(' + Q(g.dev.id) + ')') + '"' : '') + '>' + esc(g.dev.name) + '</a>').join(', ');
}
// reception of every device: WLAN and Bluetooth in dBm, Zigbee as link quality 0-255; red = weak, green = very good
function sigText(t) {
    const v = t.vals || {}, wlan = v['wifi/rssi'], ble = v.rssi !== undefined ? v.rssi : (t.st || {}).rssi, q = v.linkquality;
    const show = (n, text, kind) => '<span class="sig s' + n + '" title="' + kind + '-Empfang"><i></i><i></i><i></i><i></i></span> ' + text + ' (' + ['', 'schwach', 'mäßig', 'gut', 'sehr gut'][n] + ')';
    const step = (x, a, b, c) => x > a ? 4 : x > b ? 3 : x > c ? 2 : 1;
    if (t.grp === 'Bluetooth' || (!t.dev && ble !== undefined)) return typeof ble === 'number' && ble < 0 ? show(step(ble, -60, -75, -88), Math.round(ble) + ' dBm', 'Bluetooth') : '';
    if (typeof wlan === 'number' && wlan < 0) return show(step(wlan, -55, -67, -78), Math.round(wlan) + ' dBm', 'WLAN');
    if (typeof q === 'number') return show(step(q, 150, 90, 40), q + '/255', 'Zigbee');
    return '';
}
function sigOf(t) { return t.dev && !t.dev.sleepy && !t.online ? '' : sigText(t); }        // not reachable: no outdated value
function gotoCard(id) {
    if (!$('card_' + id)) { FLT = ''; GRP = 'all'; ROOM = CAT = ''; renderOverview(); }
    const c = $('card_' + id);
    if (!c) return;
    c.scrollIntoView({behavior: 'smooth', block: 'center'});
    c.classList.add('hit');
    setTimeout(() => c.classList.remove('hit'), 2500);
}
function drawCards() {
    $('cards').innerHTML = allItems().filter(t => (GRP === 'all' || t.grp === GRP) && fHit(t)).map(card).join('') || '<p class="mut">Nichts gefunden.</p>';
}
function channels(vals) {
    const c = {};
    for (const k in vals) { const p = k.split('/'); if (p.length >= 3) (c[p[0] + '/' + p[1]] = c[p[0] + '/' + p[1]] || {})[p.slice(2).join('/')] = vals[k]; }
    return c;
}
function stepper(id, cmd, v) {
    const t = typeof v === 'number' ? v : 20;
    return '<span class="row" style="gap:6px;flex-wrap:nowrap">' + btn('−', 'send(' + Q(id) + ',' + Q(cmd) + ',' + (t - .5) + ')', 'sm') + '<b style="min-width:58px;text-align:center">' + fmt(t) + ' °C</b>' + btn('+', 'send(' + Q(id) + ',' + Q(cmd) + ',' + (t + .5) + ')', 'sm') + '</span>';
}
function val(title, v, cls, html) { return '<div class="val ' + (cls || '') + '"><b>' + v + '</b><span>' + (html || esc(title)) + '</span></div>'; }
const SHOW = ['power', 'energy', 'voltage', 'battery', 'tC', 'rh', 'lux', 'alarm', 'open', 'motion', 'state', 'value', 'current_C', 'position', 'energy_returned'];
function boolText(prop, v) { if (prop === 'battery_low' || prop === 'battery') return batIcon(v ? 5 : 100) + (v ? ' leer' : ' voll'); return ({alarm: ['OK', 'ALARM'], open: ['zu', 'offen'], window: ['zu', 'offen'], door: ['zu', 'offen'], opening: ['zu', 'offen'], motion: ['ruhig', 'Bewegung'], occupancy: ['ruhig', 'Bewegung'], contact: ['offen', 'zu'], smoke: ['OK', 'ALARM'], external: ['nein', 'ja']}[prop] || ['aus', 'ein'])[+v]; }
function card(t) {
    const keys = Object.keys(t.vals), id = Q(t.id), vals = [];
    let lines = '';
    if (t.grp === 'Shelly') {
        const ch = channels(t.vals);
        for (const key of Object.keys(ch).sort()) {
            const [ty, i] = key.split('/'), c = ch[key], name = label(key + '/', keys, t.names).replace(/ – $/, '');
            const slider = (v, cmd) => '<input type="range" data-role="none" aria-label="' + esc(name) + '" min="0" max="100" value="' + (+v || 0) + '" onchange="' + esc('send(' + id + ',' + Q(cmd) + ',this.value);this.blur()') + '">';
            const small = [c.power !== undefined ? withUnit('power', c.power) : '', c.energy !== undefined ? withUnit('x/0/energy', c.energy) : ''].filter(x => x).join(' · ');
            if ('output' in c && ['switch', 'light', 'rgb', 'rgbw', 'cct', 'rgbcct'].includes(ty)) {
                lines += '<div class="line"><div class="t">' + nmc(t, key + '/', name) + '<small>' + (small || (c.output ? 'ein' : 'aus')) + '</small></div>' +
                    (ty.startsWith('rgb') ? '<input type="color" data-role="none" aria-label="Farbe" value="#' + ['red', 'green', 'blue'].map(x => (+c[x] || 0).toString(16).padStart(2, '0')).join('') + '" onchange="' + esc('send(' + id + ',' + Q(key + '/color') + ',this.value);this.blur()') + '">' : '') +
                    sw(c.output, 'send(' + id + ',' + Q(key) + '+(this.checked?"/on":"/off"))', name) + '</div>' + (ty !== 'switch' ? slider(c.brightness, key + '/brightness') : '');
            } else if (ty === 'cover') {
                lines += '<div class="line"><div class="t">' + nmc(t, key + '/', name) + '<small>' + word(c.state) + (c.position !== undefined ? ' · ' + fmt(c.position) + ' % offen' : '') + '</small></div>' + btn('▲', 'send(' + id + ',' + Q(key + '/open') + ')', 'sm') + btn('■', 'send(' + id + ',' + Q(key + '/stop') + ')', 'sm') + btn('▼', 'send(' + id + ',' + Q(key + '/close') + ')', 'sm') + '</div>' +
                    (c.position !== undefined ? slider(c.position, key + '/position') : '');
            } else if (ty === 'thermostat') {
                lines += '<div class="line"><div class="t">' + nmc(t, key + '/', name) + '<small>' + (c.current_C !== undefined ? 'jetzt ' + fmt(c.current_C) + ' °C' : '') + '</small></div>' + stepper(t.id, key + '/target', c.target_C) + '</div>';
            } else if (ty === 'boolean') {
                lines += '<div class="line"><div class="t">' + nmc(t, key + '/', name) + '</div>' + sw(c.value, 'send(' + id + ',' + Q(key) + ',this.checked?1:0)', name) + '</div>';
            } else if (ty === 'button') {
                lines += '<div class="line"><div class="t">' + nmc(t, key + '/', name) + '</div>' + btn('Drücken', 'send(' + id + ',' + Q(key) + ')', 'sm') + '</div>';
            } else if (!['zigbee'].includes(ty)) {
                for (const p of SHOW) if (c[p] !== undefined && c[p] !== null && !(ty === 'devicepower' && p === 'voltage') && !((ty === 'em' || ty === 'em1') && p === 'voltage')) {
                    const k = key + '/' + p;
                    vals.push(typeof c[p] === 'boolean' ? val('', boolText(p, c[p]), p === 'alarm' && c[p] ? 'alarm' : '', nmc(t, k, label(k, keys, t.names).replace(/ – (Alarm|Zustand|offen)$/, ''))) : val('', withUnit(k, c[p]), '', nmc(t, k, label(k, keys, t.names))));
                }
            }
        }
    } else {
        if (t.trv) lines += '<div class="line"><div class="t">' + nmc(t, 'target_C', t.names.target_C || 'Solltemperatur') + '<small>' + (t.vals.current_C !== undefined ? 'jetzt ' + fmt(t.vals.current_C) + ' °C' : '') + '</small></div>' + stepper(t.id, 'target', t.vals.target_C) + '</div>';
        const states = (t.exposes || []).filter(x => /^state(_l\d+)?$/.test(x));
        if (t.grp === 'Zigbee' && t.exposes.includes('position')) lines += '<div class="line"><div class="t">' + nmc(t, 'position', t.names.position || 'Rollladen') + '</div>' + btn('▲', 'send(' + id + ',"open")', 'sm') + btn('■', 'send(' + id + ',"stop")', 'sm') + btn('▼', 'send(' + id + ',"close")', 'sm') + '</div>';
        else states.forEach(s => { const n = (s.match(/_l(\d+)/) || [])[1] || '0'; lines += '<div class="line"><div class="t">' + nmc(t, s, t.names[s] || 'Schalter' + (n !== '0' ? ' ' + n : '')) + '</div>' + sw(t.vals[s], 'send(' + id + ',' + Q('switch/' + n) + ',this.checked?1:0)', 'Schalter') + '</div>'; });
        for (const k of keys.sort()) {
            if (states.includes(k) || /^(linkquality|rssi|color|channel|target_C|current_C|error|update|last_seen)/.test(k) || k.includes('/')) continue;
            const v = t.vals[k];
            if (v === '' || v === null) continue;
            vals.push(typeof v === 'boolean' ? val('', boolText(k, v), k === 'smoke' && v ? 'alarm' : '', nmc(t, k, t.names[k] || label(k).replace(/ offen$/, ''))) : val('', withUnit(k, v), '', nmc(t, k, label(k, null, t.names))));
        }
    }
    const s = t.st, warn = t.dev && s.last_error ? '<div class="err">' + esc(friendly(s.last_error)) + '</div>' : '';
    const dot = '<span class="dot ' + (t.online ? 'on' : t.dev && t.dev.sleepy ? '' : 'off') + '"></span>';
    const state = t.dev && !t.dev.enabled ? 'ausgeschaltet' : t.online ? 'erreichbar' : t.dev && t.dev.sleepy ? 'schläft' : 'nicht erreichbar';
    let more = '<div class="mut">' + (t.gen ? 'Generation ' + esc(t.gen) + '<br>' : '') + (t.ts ? 'Letzte Meldung vor ' + ago(t.ts) + '<br>' : '') + (s.fw ? 'Firmware ' + esc(s.fw) + '<br>' : '') +
        (s.link ? 'Verbindung ' + esc(s.link) + '<br>' : '') + (s.last_event ? 'Letzter Tastendruck: ' + esc(PROP[s.last_event.event] || s.last_event.event) + ' vor ' + ago(s.last_event.ts) + '<br>' : '') + '</div>' + (t.dev && localUrl(t.dev) ? '<div class="row" style="margin-top:8px"><code>' + esc(localUrl(t.dev)) + '</code>' + cp(localUrl(t.dev)) + '</div>' : '');
    return '<div class="card" id="card_' + esc(t.id) + '">' + head(pic(t, icon(t)), t.name, dot + state + ' · ' + esc(t.kind), t.dev ? openBtn(t.dev) : '', nm(t)) + (assignText(t) ? '<div class="mut" style="margin-bottom:6px">' + assignText(t) + '</div>' : '') + (t.grp === 'Bluetooth' && gwLinks(t) ? '<div class="mut" style="margin-bottom:6px">📡 empfangen von ' + gwLinks(t) + '</div>' : '') + (sigOf(t) ? '<div class="mut" style="margin-bottom:6px">' + (t.dev ? 'WLAN ' : 'Empfang ') + sigOf(t) + '</div>' : '') + guessHtml(t) + lines + (vals.length ? '<div class="vals">' + vals.join('') + '</div>' : '') +
        (!keys.length ? '<p class="mut">' + (t.dev && t.dev.sleepy ? 'Wartet auf die erste Meldung. Batteriegeräte melden sich nur ab und zu – drücke einmal die Taste am Gerät.' : 'Noch keine Werte.') + '</p>' : '') + warn +
        otaBox(t) + (t.vals['sys/update'] && !(t.dev && otaRun(t)) ? '<div class="upd"><span class="t">Update ' + esc(s.update_version || '') + ' verfügbar</span>' + btn('Installieren', 'fwOpen(' + id + ')', 'sm') + '</div>' : '') +
        details('c_' + t.id, 'Mehr', more + assignHtml(t) + '<div class="row" style="margin-top:8px">' + (t.dev && t.gen ? btn('Firmware wählen', 'fwOpen(' + id + ')', 'sm') : '') + (t.grp !== 'Zigbee' || /shelly/i.test(t.kind) ? btn('Modell / Bild', 'askModel(' + id + ')', 'sm') : '') + '<a class="btn sm" style="text-decoration:none" href="' + esc(t.grp === 'Bluetooth' ? bleLxUrl(t) : 'index.php?tab=loxone&dev=' + encodeURIComponent(t.id)) + '">In Loxone verwenden</a></div>') + '</div>';
}

/* ------------------------------------------------------------------ Geräte */
let SCAN = null, scanTimer = 0, FOUND = [], EDIT = '', ACT = '';
function renderDevices() {
    $('sh-root').innerHTML = '<div class="card"><div class="row"><div style="flex:1;min-width:220px"><h2>Geräte suchen</h2><div class="mut">Durchsucht dein Heimnetz nach Shelly-Geräten aller Generationen.</div></div>' + btn('🔍 Jetzt suchen', 'startScan()', 'pri big') + '</div><div id="sprog"></div><div id="slong"></div><div id="sres"></div>' +
        details('scanhelp', 'Gerät nicht gefunden?', '<ul class="mut"><li><b>Batteriegerät?</b> Drücke kurz die Taste am Gerät und suche sofort noch einmal – es ist nur für kurze Zeit wach.</li><li>Ist das Gerät im selben WLAN/Netzwerk wie der LoxBerry?</li><li>Andere Netze (z. B. ein eigenes WLAN für Geräte) kannst du in den Einstellungen eintragen.</li></ul>' +
            '<div class="row"><input class="in auto" data-role="none" id="sip" placeholder="IP-Adresse, z. B. 192.168.1.50">' + btn('Über IP-Adresse hinzufügen', 'probeIp()') + '</div><div class="row x" style="margin-top:8px"><input class="in auto" data-role="none" id="snet" style="width:290px" placeholder="nur dieses Netz: 192.168.20.0/24">' + btn('Netz durchsuchen', 'startScan($("snet").value.trim())') + '</div>') + '</div>' +
        '<div class="card"><h2>Meine Geräte</h2>' + filterBar() + '<div id="devl"></div></div><div id="rawbox"></div>';
    drawDevs(); drawFound(); drawLong(); pollScan();
    if (SUB === 'scan') { SUB = ''; startScan(); }
}
function drawLong() {
    const el = $('slong'), l = STATE.longscan;
    if (!el) return;
    el.innerHTML = l && l.until > Date.now() / 1000
        ? '<div class="info row" style="margin:12px 0 0"><span>🔋 ' + longText(l) + '. Du kannst die Seite schließen.</span><span class="sp"></span>' + btn('Beenden', 'longScan(0)', 'sm') + '</div>'
        : '<div class="row" style="margin-top:14px;border-top:1px solid var(--line);padding-top:14px"><div style="flex:1;min-width:220px"><h3>🔋 Lange Gerätesuche</h3><div class="mut">Findet Batteriegeräte, die sich nur einmal in 24 Stunden melden. Läuft im Hintergrund weiter.</div></div><select class="in auto" data-role="none" id="lhours" aria-label="Dauer der langen Suche">' + [1, 6, 12, 24, 36].map(h => '<option value="' + h + '"' + (h === 36 ? ' selected' : '') + '>' + h + ' Stunde' + (h > 1 ? 'n' : '') + '</option>').join('') + '</select>' + btn('Lange suchen', 'longScan(+$("lhours").value)', 'pri big') + '</div>';
}
async function longScan(h) { const r = await act('longscan', {hours: h}); if (r.ok) setTimeout(refreshLong, 4000); }
async function refreshLong() { const r = await api('state'); if (r.ok && TAB === 'devices') { STATE = r.state || {}; drawLong(); drawFound(); } }
setInterval(() => { if (TAB === 'devices' && STATE.longscan && STATE.longscan.until > Date.now() / 1000 && !EDIT) refreshLong(); }, 30000);
setInterval(() => { if (TAB === 'devices' && !document.hidden && !EDIT && !ACT && !NAMEED && !($('devl') && $('devl').contains(document.activeElement))) reloadDevs(); }, 30000);
async function startScan(net) {
    const r = await api('scan', {__post: 1, net: net || ''});
    if (!r.ok) { msg(friendly(r.error), false); return; }
    setTimeout(pollScan, 700);
}
async function pollScan() {
    clearTimeout(scanTimer);
    const r = await api('scan_status'), p = $('sprog');
    SCAN = r.scan || null;
    if (!p) return;
    if (SCAN && SCAN.running) {
        const pc = SCAN.total ? Math.round(100 * SCAN.done / SCAN.total) : 2;
        p.innerHTML = '<div class="bar"><i style="width:' + pc + '%"></i></div><div class="mut">Suche läuft … ' + pc + ' % – ' + SCAN.found.length + ' Gerät(e) gefunden</div>';
        scanTimer = setTimeout(pollScan, 1200);
    } else p.innerHTML = SCAN ? (SCAN.error ? '<p class="err">' + esc(SCAN.error) + '</p>' : '<p class="mut">Letzte Suche vor ' + ago(SCAN.ts) + ': ' + SCAN.found.length + ' Shelly-Gerät(e) gefunden.</p>') : '';
    drawFound();
}
function drawFound() {
    if (!$('sres')) return;
    const all = {};
    for (const x of (STATE.discovered || []).concat(SCAN && SCAN.found || [])) all[x.mac] = Object.assign({}, all[x.mac] || {}, x);
    FOUND = Object.values(all).filter(x => !CFG.devices.some(d => d.mac === x.mac));
    if (!FOUND.length) { $('sres').innerHTML = SCAN && !SCAN.running && SCAN.found && SCAN.found.length ? '<p class="mut">Alle gefundenen Geräte sind schon hinzugefügt. ✓</p>' : ''; return; }
    if ($('sres').contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    $('sres').innerHTML = '<div class="row" style="margin:12px 0 4px"><h3>Neu gefunden (' + FOUND.length + ')</h3><span class="sp"></span>' + (FOUND.length > 1 ? btn('Alle hinzufügen', 'adoptAll()', 'sm') : '') + '</div>' +
        FOUND.map((x, i) => '<div class="line row"><div class="ico">' + pic({dev: x, st: {}}, x.sleepy ? '🔋' : '📶') + '</div><div class="t" style="min-width:150px">' + esc(x.product || x.model) + '<small>Generation ' + esc(x.gen) + ' · ' + esc(x.ip) + (x.auth ? ' · Passwort nötig' : '') + '</small></div><input class="in" style="width:200px" data-role="none" id="fname_' + i + '" placeholder="Name, z. B. Küche Licht" value="' + esc(x.name || '') + '">' +
            (x.auth ? '<input class="in" style="width:140px" data-role="none" id="fpw_' + i + '" type="password" autocomplete="new-password" placeholder="Passwort">' : '') + btn('Hinzufügen', 'adopt(' + i + ')', 'pri') + '</div>').join('');
}
// link to the device's own web page (by IP: works without mDNS)
function openBtn(d) {
    const ip = ((STATE.devices || {})[d.id] || {}).ip || d.ip;
    return ip ? '<a class="btn sm" style="text-decoration:none" href="http://' + esc(ip) + '/" target="_blank" rel="noopener noreferrer" title="' + (d.sleepy ? 'Öffnet die Seite des Geräts – nur möglich, solange es wach ist' : 'Öffnet die Seite des Geräts in einem neuen Tab') + '">Öffnen ↗</a>' : '';
}
// IP independent address of a device (mDNS), e.g. http://shellyplus1pm-a0b1c2d3e4f5.local
function localUrl(d) {
    const h = ((STATE.devices || {})[d.id] || {}).host || d.host;
    return h ? 'http://' + h + '.local' : '';
}
function newDev(x, name, pw, list) {
    name = name || x.name || (x.product || 'Shelly') + ' ' + (x.mac || '').slice(-4);
    const base = slug(name) || slug(x.mac);
    let id = base, n = 2;
    while (list.some(d => d.id === id)) id = base + '_' + n++;
    return {id: id, name: name, ip: x.ip || '', mac: x.mac || '', gen: x.gen || 0, model: x.model || '', app: x.app || '', product: x.product || '', host: x.host || '', user: 'admin', password: pw || '', sleepy: !!x.sleepy, enabled: true};
}
async function addFound(idx) {
    const list = CFG.devices.slice(), given = idx.map(i => ({x: FOUND[i], name: (($('fname_' + i) || {}).value || '').trim()}));
    idx.forEach(i => list.push(newDev(FOUND[i], ($('fname_' + i) || {}).value, ($('fpw_' + i) || {}).value, list)));
    if (!await saveCfg({devices: list}, idx.length > 1 ? idx.length + ' Geräte hinzugefügt' : 'Hinzugefügt: ' + list[list.length - 1].name)) return;
    const sleepy = idx.map(i => FOUND[i]).filter(x => x.sleepy), named = given.filter(g => g.name && g.name !== (g.x.name || ''));
    if (document.activeElement) document.activeElement.blur();
    drawFound(); drawDevs();
    if (sleepy.length) msg('Batteriegerät hinzugefügt: Bitte unten noch auf „Verbinden“ klicken, solange es wach ist.', true);
    for (const g of named) { const d = CFG.devices.find(v => v.mac === g.x.mac); if (d) { await saveMeta(itemOf(d.id), {alias: d.name, oname: g.x.name || ''}); await nameToDevice(d.id); } }
    setTimeout(reloadDevs, 5000);
}
function adopt(i) { return addFound([i]); }
function adoptAll() { return addFound(FOUND.map((x, i) => i)); }
async function reloadDevs() { const r = await api('state'); if (r.ok && TAB === 'devices' && !EDIT && !ACT && !NAMEED) { STATE = r.state || {}; drawDevs(); } }
async function probeIp() {
    const r = await api('probe', {__post: 1, ip: $('sip').value.trim()});
    if (!r.ok) { msg(friendly(r.error), false); return; }
    if (CFG.devices.some(d => d.mac === r.device.mac)) { msg('Dieses Gerät ist schon hinzugefügt.', true); return; }
    const list = CFG.devices.slice();
    list.push(newDev(r.device, '', '', list));
    if (await saveCfg({devices: list}, 'Hinzugefügt: ' + r.device.product)) drawDevs();
}
function drawDevs() {
    const l = $('devl'), st = STATE.devices || {};
    if (!CFG.devices.length) { l.innerHTML = '<p class="mut">Noch keine Geräte. Starte oben die Suche.</p>'; applyF(); return; }
    l.innerHTML = CFG.devices.map((d, i) => {
        const s = st[d.id] || {}, t = {grp: 'Shelly', id: d.id, name: d.name, kind: d.product, vals: s.values || {}, dev: d, st: s};
        const f = (k, n, type) => '<label>' + n + '</label><input class="in" data-role="none" id="e_' + k + '" type="' + (type || 'text') + '" autocomplete="' + (type ? 'new-password' : 'off') + '" value="' + esc(d[k]) + '">';
        return fItem(itemOf(d.id) || t, '<div class="line row"><div class="ico">' + pic(t, d.sleepy && !s.ts ? '🔋' : icon(t)) + '</div><div class="t" style="min-width:170px">' + nm({id: d.id, name: d.name}) + (assignText(t) ? '<small>' + assignText(t) + '</small>' : '') + '<small><span class="dot ' + (s.online ? 'on' : d.sleepy ? '' : 'off') + '"></span>' + (d.enabled ? s.online ? 'erreichbar' : d.sleepy ? 'schläft' : 'nicht erreichbar' : 'ausgeschaltet') + ' · ' + esc(d.product || d.model) + ' · Generation ' + esc(s.gen || d.gen || '?') + (sigOf(Object.assign({online: s.online}, t)) ? ' · WLAN ' + sigOf(Object.assign({online: s.online}, t)) : '') + (typeof t.vals['devicepower/0/battery'] === 'number' ? ' · ' + withUnit('battery', t.vals['devicepower/0/battery']) : '') + '</small>' +
            (s.last_error ? '<small class="err">' + esc(friendly(s.last_error)) + '</small>' : '') + (d.sleepy && !s.ts ? '<small>Gerät aufwecken (Taste drücken) und dann „Verbinden“ klicken, damit es sich künftig selbst meldet.</small>' : '') + '</div>' +
            guessBtn(d.id) + openBtn(d) + (localUrl(d) ? btn('Adresse kopieren', 'copyMsg(' + Q(localUrl(d)) + ',this)', 'sm') : '') + (d.sleepy ? btn('Verbinden', 'connectDev(' + Q(d.id) + ')', s.ts ? 'sm' : 'pri sm') : '') + btn(ACT === d.id ? 'Actions schließen' : '⚡ Actions', 'actOpen(' + Q(d.id) + ')', 'sm') + btn(EDIT === d.id ? 'Schließen' : 'Bearbeiten', 'ACT="";EDIT=' + (EDIT === d.id ? '""' : Q(d.id)) + ';drawDevs()', 'sm') + '</div>' +
            (ACT === d.id ? '<div id="actb" style="padding:6px 0 16px"></div>' : '') +
            (EDIT === d.id ? '<div style="padding:6px 0 16px"><div class="form">' + f('name', 'Friendly Name') + f('password', 'Passwort <span class="mut">(falls gesetzt)</span>', 'password') + '<label>Verwenden</label><div>' + sw(d.enabled, 'this.dataset.v=this.checked', 'Verwenden').replace('<input', '<input id="e_enabled"') + '</div>' +
                '<label>Batteriegerät</label><div>' + sw(d.sleepy, 'this.dataset.v=this.checked', 'Batteriegerät').replace('<input', '<input id="e_sleepy"') + '</div></div>' +
                '<div class="form x" style="margin-top:12px">' + f('id', 'ID <span class="mut">(MQTT/Loxone)</span>') + f('ip', 'IP-Adresse') + '<label>MAC</label><span class="mut">' + esc(d.mac) + (s.ip && s.ip !== d.ip ? ' · aktuell ' + esc(s.ip) : '') + '</span></div>' +
                '<h3 style="margin:16px 0 0">Raum und Kategorie</h3>' + assignHtml(t) + channelNames(d, s) + '<div class="row" style="margin-top:14px">' + btn('Speichern', 'saveDev(' + i + ')', 'pri') + btn('Gerät neu starten', 'if(confirm("Gerät neu starten?"))send(' + Q(d.id) + ',"reboot")') + btn('Firmware wählen', 'fwOpen(' + Q(d.id) + ')') + '<span class="x">' + btn('Technische Daten', 'showRaw(' + i + ')') + '</span><span class="sp"></span>' + btn('Entfernen', 'delDev(' + i + ')', 'red') + '</div></div>' : ''));
    }).join('');
    applyF();
}
/* ---- Actions: the Shelly itself calls another server, a Miniserver or another Shelly */
let AL = null, AF = {};
const EVT = {on: 'wird eingeschaltet', off: 'wird ausgeschaltet', toggle_on: 'geht auf EIN', toggle_off: 'geht auf AUS', button_push: 'kurz gedrückt', button_longpush: 'lang gedrückt', button_doublepush: 'doppelt gedrückt', button_triplepush: 'dreifach gedrückt', single_push: 'kurz gedrückt', double_push: 'doppelt gedrückt', triple_push: 'dreifach gedrückt', long_push: 'lang gedrückt',
    change: 'Wert ändert sich', value_change: 'Wert ändert sich', state_change: 'Zustand ändert sich', measure: 'Messwert', apower_change: 'Leistung ändert sich', voltage_change: 'Spannung ändert sich', current_change: 'Strom ändert sich', open: 'öffnet / ist offen', opening: 'öffnet', closed: 'ist geschlossen', closing: 'schließt', stopped: 'ist gestoppt', alarm: 'Alarm', alarm_off: 'Alarm vorbei', alarm_test: 'Testalarm', battery_low: 'Batterie schwach',
    out_on_url: 'Ausgang wird eingeschaltet', out_off_url: 'Ausgang wird ausgeschaltet', btn_on_url: 'Taster EIN', btn_off_url: 'Taster AUS', shortpush_url: 'Taster kurz', longpush_url: 'Taster lang', double_shortpush_url: 'Taster doppelt', triple_shortpush_url: 'Taster dreifach', roller_open_url: 'Rollladen offen', roller_close_url: 'Rollladen geschlossen', roller_stop_url: 'Rollladen gestoppt', over_power_url: 'Leistung überschritten', under_power_url: 'Leistung unterschritten', report_url: 'Sensorwerte melden', open_url: 'Tür/Fenster geöffnet', close_url: 'Tür/Fenster geschlossen', motion_on: 'Bewegung erkannt', motion_off: 'keine Bewegung mehr', flood_detected_url: 'Wasser erkannt', flood_gone_url: 'kein Wasser mehr', smoke_detected_url: 'Rauch erkannt', smoke_gone_url: 'kein Rauch mehr'};
function evText(e) {
    const p = e.event.split('.'), what = EVT[p[p.length - 1]] || p[p.length - 1].replace(/_url$/, '').replace(/_/g, ' ');
    const at = allItems().find(x => x.id === ACT), cn = at && e.key ? at.names[String(e.key).replace(':', '/')] : '';
    if (cn) return cn + ': ' + what;
    if (p.length < 2) return what + (e.many ? ' (Kanal ' + (e.cid + 1) + ')' : '');
    const t = {bthomesensor: 'Bluetooth-Messwert', bthomedevice: 'Bluetooth-Gerät', bthomecontrol: 'Bluetooth-Fernbedienung', blutrv: 'BLU TRV'}[p[0]] || TYPE[p[0]] || p[0];
    if (e.prop) return (e.name || t) + ' – ' + (PROP[e.prop.split('_')[0]] || PROP[e.prop] || e.prop) + ': ' + what;
    return (e.name ? e.name + ' (' + t + ')' : t + (e.many ? ' ' + (e.cid < 100 ? e.cid + 1 : e.cid) : '')) + ': ' + what;
}
async function actOpen(id) {
    ACT = ACT === id ? '' : id; EDIT = ''; AL = null;
    AF = {to: 'ms', ev: 0, val: 'Pulse', ms: '', inp: '', dev: '', cmd: 0, host: '', path: '/', user: '', pass: '', attr: '', op: '>', num: '', rep: '', vattr: '', vnum: '', lu: CFG.lox_user || '', lp: CFG.lox_pass || ''};
    drawDevs();
    if (ACT) actLoad();
}
async function actLoad() {
    const id = ACT;
    if ($('actb')) $('actb').innerHTML = '<p class="mut">Frage das Gerät ab …</p>';
    const r = await api('action_list', {dev: id}), m = await api('miniservers');
    if (ACT !== id || !$('actb')) return;
    if (!r.ok) { const d = CFG.devices.find(x => x.id === id) || {}; $('actb').innerHTML = '<p class="err">' + esc(friendly(r.error)) + (d.sleepy ? ' – Batteriegerät bitte aufwecken (Taste drücken) und sofort noch einmal öffnen.' : '') + '</p>'; return; }
    AL = r; AL.ms = m.ok ? Object.values(m.miniservers).filter(x => x.ip) : [];
    const cnt = {};
    r.events.forEach(e => { cnt[e.event] = (cnt[e.event] || 0) + 1; });
    r.events.forEach(e => { e.many = cnt[e.event] > 1; });
    if (!AF.ms && AL.ms.length) AF.ms = AL.ms[0].ip;
    drawAct();
}
function actGet() { for (const k of Object.keys(AF)) if ($('a_' + k)) AF[k] = $('a_' + k).value; }
function actSet(k, v) { actGet(); if (k) AF[k] = v; drawAct(); }
function actTargets() { return allItems().filter(t => t.dev && t.id !== ACT && t.gen && directRows(t).length && devAddr(t)); }
// commands of another Shelly, plus toggling
function actCmds(t) {
    const l = [];
    directRows(t).forEach(r => {
        if (r.on.includes('<v>')) return;
        l.push({label: r.label.replace(' ein / aus', '') + (r.off ? ' – Ein / Start' : ''), url: r.on});
        if (r.off) l.push({label: r.label.replace(' ein / aus', '') + ' – Aus / Stopp', url: r.off});
        const m = r.on.match(/^\/rpc\/(\w+)\.Set\?id=(\d+)&on=true$/), g = r.on.match(/^(\/(?:relay|light|color|white)\/\d+\?turn=)on$/);
        if (m || g) l.push({label: r.label.replace(' ein / aus', '') + ' – Umschalten', url: m ? '/rpc/' + m[1] + '.Toggle?id=' + m[2] : g[1] + 'toggle'});
    });
    return l;
}
function actCred(u, p) { return u ? encodeURIComponent(u) + (p ? ':' + encodeURIComponent(p) : '') + '@' : ''; }
// masked = for display only
function actUrl(masked) {
    const e = AL.events[+AF.ev] || {attrs: []};
    if (AF.to === 'ms') {
        const v = AF.val === 'attr' ? (AF.vattr && e.attrs.some(a => a.name === AF.vattr) ? '${ev.' + AF.vattr + '}' : e.attrs.length ? '${ev.' + e.attrs[0].name + '}' : '1') : AF.val === 'num' ? encodeURIComponent(AF.vnum || '0') : AF.val;
        return AF.ms && AF.inp ? 'http://' + actCred(AF.lu.trim(), masked && AF.lp ? '•••' : AF.lp).replace('%E2%80%A2%E2%80%A2%E2%80%A2', '•••') + AF.ms + '/dev/sps/io/' + encodeURIComponent(AF.inp.trim()) + '/' + v : '';
    }
    if (AF.to === 'shelly') {
        const t = actTargets().find(x => x.id === AF.dev) || actTargets()[0], c = t && actCmds(t)[+AF.cmd];
        return c ? devAddr(t) + c.url : '';
    }
    const h = AF.host.trim().replace(/^https?:\/\//, ''), s = /^https:/.test(AF.host.trim()) ? 'https://' : 'http://';
    return h ? s + actCred(AF.user.trim(), masked && AF.pass ? '•••' : AF.pass).replace('%E2%80%A2%E2%80%A2%E2%80%A2', '•••') + h.replace(/\/+$/, '') + (AF.path.startsWith('/') ? '' : '/') + AF.path.trim() : '';
}
function drawAct() {
    const b = $('actb');
    if (!b || !AL) return;
    const e = AL.events[+AF.ev] || {attrs: []}, sel = (k, opts, cur, re) => '<select class="in" data-role="none" id="a_' + k + '"' + (re ? ' onchange="actSet()"' : ' onchange="actUrlShow()"') + '>' + opts.map(o => '<option value="' + esc(o[0]) + '"' + (String(o[0]) === String(cur) ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('') + '</select>';
    const inp = (k, ph, type, list) => '<input class="in" data-role="none" id="a_' + k + '" type="' + (type || 'text') + '" autocomplete="' + (type === 'password' ? 'new-password' : 'off') + '" placeholder="' + esc(ph || '') + '" value="' + esc(AF[k] || '') + '"' + (list ? ' list="' + list + '"' : '') + ' oninput="actUrlShow()">';
    const hooks = AL.hooks.map(h => { const ev = AL.events.find(x => x.event === h.event && x.cid === h.cid) || {event: h.event, cid: h.cid, many: true};
        return '<div class="line row"><div class="t" style="min-width:200px">' + esc(h.name || evText(ev)) + '<small>' + (h.name ? esc(evText(ev)) + ' · ' : '') + h.urls.map(u => esc(decodeURI2(u))).join('<br>') + '</small>' + (h.condition || h.repeat ? '<small>' + (h.condition ? 'nur wenn ' + esc(h.condition.replace(/^ev\./, '')) : '') + (h.repeat > 0 ? ' · höchstens alle ' + esc(h.repeat) + ' s' : h.repeat < 0 ? ' · nur einmal je Auslösung' : '') + '</small>' : '') + '</div>' + sw(h.enable, 'actChange(' + Q(h.id) + ',this.checked?"on":"off")', 'Action ein') + btn('Löschen', 'if(confirm("Action löschen?"))actChange(' + Q(h.id) + ',"delete")', 'red sm') + '</div>'; }).join('');
    const targets = actTargets(), tt = targets.find(x => x.id === AF.dev) || targets[0], names = (CFG.loxone_inputs || {})[AF.ms] || [];
    const vals = [['Pulse', 'Impuls'], ['On', 'Ein (bleibt an)'], ['Off', 'Aus']].concat(e.attrs.length ? [['attr', 'Messwert übertragen']] : []).concat([['num', 'Fester Wert']]);
    if (!vals.some(v => v[0] === AF.val)) AF.val = 'Pulse';
    const ms = AL.ms.map(m => [m.ip, m.name + ' (' + m.ip + ')']).concat(AF.ms && !AL.ms.some(m => m.ip === AF.ms) ? [[AF.ms, AF.ms]] : []).concat([['__other', 'Andere IP …']]);
    const pwTarget = tt && (tt.dev.password || CFG.default_password);
    const target = AF.to === 'ms' ? '<label>Miniserver</label>' + '<select class="in" data-role="none" id="a_ms" onchange="actMs(this)">' + ms.map(o => '<option value="' + esc(o[0]) + '"' + (o[0] === AF.ms ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('') + '</select>' +
            '<label>Virtueller Eingang</label><div>' + inp('inp', 'Name genau wie in Loxone', 'text', 'a_inl') + '<datalist id="a_inl">' + names.map(n => '<option value="' + esc(n) + '">').join('') + '</datalist><div class="mut">' + (names.length ? names.length + ' Eingänge aus deinem Projekt als Vorschlag.' : 'Tipp: Unter Loxone → „Loxone-Projekt mitprüfen“ die Projektdatei einlesen, dann werden die Eingänge hier vorgeschlagen.') + '</div></div>' +
            '<label>Was senden?</label><div>' + sel('val', vals, AF.val, true) + (AF.val === 'attr' ? sel('vattr', e.attrs.map(a => [a.name, a.name + (a.desc ? ' – ' + a.desc : '')]), AF.vattr) : AF.val === 'num' ? inp('vnum', 'z. B. 21.5') : '') + '</div>' +
            '<label>Benutzer / Passwort</label><div><div class="row"><input class="in auto" data-role="none" id="a_lu" autocomplete="off" placeholder="Loxone-Benutzer" value="' + esc(AF.lu) + '" oninput="actUrlShow()"><input class="in auto" data-role="none" id="a_lp" type="password" autocomplete="new-password" placeholder="Passwort" value="' + esc(AF.lp) + '" oninput="actUrlShow()">' + btn('Merken', 'actLogin()', 'sm') + '</div><div class="mut">Der Shelly speichert Benutzer und Passwort lesbar in der Adresse. Lege dafür in Loxone einen eigenen Benutzer an, der nur diese Eingänge bedienen darf – kein Administrator.</div></div>'
        : AF.to === 'shelly' ? (tt ? '<label>Shelly</label>' + sel('dev', targets.map(t => [t.id, t.name]), tt.id, true) + '<label>Befehl</label>' + sel('cmd', actCmds(tt).map((c, i) => [i, c.label]), AF.cmd) + '<label>Adresse</label><div>' + addrSeg() + (pwTarget ? '<div class="err">Für dieses Gerät ist ein Passwort hinterlegt; es lehnt den Befehl ohne Anmeldung ab.</div>' : '') + '</div>' : '<label></label><span class="mut">Kein anderer schaltbarer Shelly vorhanden.</span>')
        : '<label>Server</label>' + inp('host', 'z. B. 192.168.1.50 oder 192.168.1.50:8080') + '<label>Pfad</label><div>' + inp('path', '/pfad?wert=${ev.…}') + (e.attrs.length ? '<div class="mut">Platzhalter: ' + e.attrs.map(a => '<code>${ev.' + esc(a.name) + '}</code>').join(' ') + '</div>' : '') + '</div><label>Benutzer / Passwort</label><div class="row">' + inp('user', 'optional') + inp('pass', 'optional', 'password') + '</div>';
    b.innerHTML = '<div class="info">Actions speichert der <b>Shelly selbst</b>. Er ruft die Adresse bei jeder Änderung auf, auch wenn der LoxBerry aus ist.</div><h3>Vorhandene Actions' + (AL.max ? ' (' + AL.hooks.length + ' von ' + AL.max + ')' : '') + '</h3>' + (hooks || '<p class="mut">Noch keine.</p>') +
        '<h3 style="margin:18px 0 8px">Neue Action</h3>' + (AL.events.length ? '<div class="form"><label>Wenn …</label>' + sel('ev', AL.events.map((x, i) => [i, evText(x)]), AF.ev, true) + '<label>… dann an</label><div>' + seg([['ms', '🏠 Miniserver'], ['shelly', '📶 anderer Shelly'], ['url', '🌐 anderer Server']], AF.to, 'actTo') + '</div>' + target +
            (AL.gen >= 2 && e.attrs.length ? '<label>Nur wenn <span class="mut">(optional)</span></label><div class="row">' + sel('attr', [['', 'immer']].concat(e.attrs.map(a => [a.name, a.name])), AF.attr).replace('class="in"', 'class="in auto"') + sel('op', [['>', '>'], ['<', '<'], ['>=', '≥'], ['<=', '≤'], ['==', '='], ['!=', '≠']], AF.op).replace('class="in"', 'class="in auto"') + inp('num', 'Wert').replace('class="in"', 'class="in" style="width:110px"') + '</div>' : '') +
            (AL.gen >= 2 ? '<label>Höchstens alle … s</label><div class="row">' + inp('rep', 'leer = jedes Mal').replace('class="in"', 'class="in" style="width:170px"') + '</div>' : '') +
            '<label>Adresse</label><div><code id="a_show"></code></div></div><div class="row" style="margin-top:14px">' + btn('Action speichern', 'actSave()', 'pri') + btn('Testen', 'actTest()') + '</div>' : '<p class="mut">Dieses Gerät meldet keine Ereignisse für Actions.</p>');
    actUrlShow();
}
function decodeURI2(u) { try { return decodeURI(u); } catch (e) { return u; } }
function addrSeg() { return seg([['local', '.local-Name'], ['ip', 'IP-Adresse']], store('addr') === 'ip' ? 'ip' : 'local', 'actAddr'); }
function actAddr(a) { actGet(); store('addr', a); drawAct(); }
function actTo(t) { actSet('to', t); }
function actMs(s) { let v = s.value; if (v === '__other') v = askIp() || AF.ms; s.value = v; actGet(); AF.ms = v; drawAct(); }
function actUrlShow() { actGet(); if ($('a_show')) $('a_show').textContent = decodeURI2(actUrl(true)) || 'noch unvollständig'; }
async function actLogin(quiet) {
    actGet();
    const u = AF.lu.trim(), p = AF.lp;
    if (u === (CFG.lox_user || '') && p === (CFG.lox_pass || '')) return true;
    const ok = await saveCfg({general: {lox_user: u, lox_pass: p}}, 'Anmeldung gemerkt');
    if (ok) actUrlShow();
    return ok;
}
async function actReady() {
    actGet();
    if (AF.to === 'ms' && $('a_lu') && !await actLogin(true)) return '';
    const u = actUrl(false);
    if (!u) msg('Bitte das Ziel vollständig angeben.', false);
    return u;
}
async function actSave() {
    const url = await actReady(), e = AL.events[+AF.ev];
    if (!url || !e) return;
    if (AL.gen < 2 && url.includes('${')) { msg('Gen1-Geräte können keine Messwerte in die Adresse einsetzen.', false); return; }
    if (AF.attr && AF.num.trim() === '') { msg('Bitte bei „Nur wenn“ einen Wert angeben.', false); return; }
    const r = await api('action_add', {}, {dev: ACT, event: e.event, cid: e.cid, url: url, condition: AL.gen >= 2 && AF.attr && e.attrs.some(a => a.name === AF.attr) ? 'ev.' + AF.attr + ' ' + AF.op + ' ' + AF.num.trim().replace(',', '.') : '', repeat: +AF.rep || 0, insecure: AF.to === 'url'});
    msg(r.ok ? r.result : friendly(r.error), r.ok);
    if (r.ok) { AF.attr = AF.num = AF.rep = ''; actLoad(); }
}
async function actTest() {
    const url = await actReady();
    if (!url || !confirm('Die Adresse wird jetzt einmal vom LoxBerry aufgerufen – der Befehl wird also wirklich ausgeführt. Fortfahren?')) return;
    const r = await api('action_test', {}, {url: url});
    msg(r.ok ? r.text + ' (Antwort ' + r.code + ')' : r.error, r.ok && r.good);
}
async function actChange(hook, what) { const r = await act('action_set', {dev: ACT, hook: hook, type: what}); actLoad(); return r; }
// friendly names of the channels; the device's own names are offered as suggestions
function chanList(d, s) {
    const keys = Object.keys(s.values || {}), set = new Set(Object.keys(d.channels || {}));
    for (const k of keys) { const p = k.split('/'); if (p.length >= 3 && !['zigbee', 'devicepower'].includes(p[0])) set.add(p[0] + '/' + p[1]); }
    (s.inputs || []).forEach(i => set.add('input/' + i));
    return [...set].sort();
}
function channelNames(d, s) {
    const keys = Object.keys(s.values || {}), l = chanList(d, s), own = s.dev_channels || {};
    return (l.length ? '<h3 style="margin:16px 0 8px">Namen der Kanäle</h3><div class="form">' + l.map(c => '<label>' + esc(label(c + '/', keys)) + '</label><input class="in chn" data-role="none" maxlength="60" data-c="' + esc(c) + '" value="' + esc((d.channels || {})[c] || '') + '" placeholder="' + esc(own[c] || 'z. B. Deckenlicht') + '">').join('') + '</div>' : '') +
        '<div class="row" style="margin-top:10px">' + (s.dev_name || Object.keys(own).length ? btn('Namen vom Shelly übernehmen', 'takeNames(' + Q(d.id) + ')', 'sm') : '') + (d.sleepy ? '' : btn('Namen in den Shelly schreiben', 'writeNames(' + Q(d.id) + ')', 'sm')) + '</div>';
}
function takeNames(id) {
    const s = (STATE.devices || {})[id] || {};
    if (s.dev_name) $('e_name').value = s.dev_name;
    document.querySelectorAll('.chn').forEach(e => { const n = (s.dev_channels || {})[e.dataset.c]; if (n) e.value = n; });
    msg('Namen eingetragen – bitte noch speichern.', true);
}
async function writeNames(id) {
    const i = CFG.devices.findIndex(d => d.id === id);
    if (!confirm('Die Namen werden gespeichert und in den Shelly geschrieben (auch in der Shelly-App sichtbar). Fortfahren?')) return;
    if (await saveDev(i, true)) act('names_write', {dev: id}, 'Schreibe Namen …');
}
async function saveDev(i, keep) {
    const list = JSON.parse(JSON.stringify(CFG.devices)), d = list[i], old = d.id, oldName = d.name;
    d.name = $('e_name').value.trim() || d.name; d.password = $('e_password').value; d.enabled = $('e_enabled').checked; d.sleepy = $('e_sleepy').checked; d.ip = $('e_ip').value.trim();
    d.id = slug($('e_id').value) || d.id;
    d.channels = {};
    document.querySelectorAll('.chn').forEach(e => { if (e.value.trim()) d.channels[e.dataset.c] = e.value.trim(); });
    if (CFG.friendly_names && slug(d.name) !== slug(CFG.devices[i].name) && !confirm('Der Friendly Name wird für MQTT, UDP und Loxone verwendet. Nach dem Umbenennen müssen die Eingänge und Befehle in Loxone angepasst werden. Fortfahren?')) return false;
    if (d.id !== old && !confirm('Mit der neuen ID ändern sich alle MQTT-Namen dieses Geräts. Eingänge in Loxone müssen angepasst werden. Fortfahren?')) return;
    const mt = JSON.parse(JSON.stringify(CFG.meta && !Array.isArray(CFG.meta) ? CFG.meta : {})), mk = 's_' + (d.mac || d.id);
    if (d.name !== CFG.devices[i].name) mt[mk] = Object.assign({}, mt[mk], {alias: d.name, orig: false});
    if (!await saveCfg({devices: list, general: {meta: mt}})) return false;
    if (mt[mk] && mt[mk].alias === d.name && d.name !== oldName) await nameToDevice(d.id);
    if (keep) EDIT = d.id; else EDIT = '';
    drawDevs();
    return true;
}
async function delDev(i) {
    if (!confirm('„' + CFG.devices[i].name + '“ aus dem Plugin entfernen? Am Gerät selbst ändert sich nichts.')) return;
    const list = CFG.devices.filter((d, j) => j !== i);
    if (await saveCfg({devices: list}, 'Entfernt')) { EDIT = ''; drawDevs(); drawFound(); }
}
async function connectDev(id) {
    let host = LB_IP;
    if (expert() || !host) { host = prompt('IP-Adresse des LoxBerry (bei Docker: des Docker-Hosts)', host); if (!host) return; }
    if (!confirm('Ist das Gerät gerade wach? Es wird so eingestellt, dass es seine Werte an diesen LoxBerry meldet.\n\nEine bereits eingerichtete andere Zentrale (z. B. Home Assistant) wird dabei ersetzt.')) return;
    msg('Verbinde …', true);
    let r = await api('connect', {__post: 1, dev: id, host: host});
    if (r.ask && confirm(r.error + '\n\nFortfahren?')) r = await api('connect', {__post: 1, dev: id, host: host, force: 1});
    msg(r.ok ? r.result : friendly(r.error), r.ok);
}
async function showRaw(i, type) {
    const d = CFG.devices[i], box = $('rawbox');
    box.innerHTML = '<div class="card"><h3>' + esc(d.name) + ' – technische Daten</h3><div class="row" style="margin:10px 0">' + btn('Status', 'showRaw(' + i + ',"status")', 'sm') + btn('Konfiguration', 'showRaw(' + i + ',"settings")', 'sm') + btn('Info', 'showRaw(' + i + ',"info")', 'sm') +
        (d.gen >= 2 ? '<input class="in auto" data-role="none" id="rpcm" placeholder="RPC-Methode, z. B. Switch.GetConfig"><input class="in auto" data-role="none" id="rpcp" placeholder=\'Parameter, z. B. {"id":0}\'>' + btn('RPC senden', 'sendRpc(' + i + ')', 'sm') : '') + '</div><pre class="log" id="rawpre">Lade …</pre></div>';
    const r = await api('raw', {dev: d.id, type: type || 'status'});
    $('rawpre').textContent = r.ok ? JSON.stringify(r.data, null, 2) : r.error;
    box.scrollIntoView({behavior: 'smooth'});
}
async function sendRpc(i) {
    const m = $('rpcm').value.trim();
    if (!m) return;
    const r = await api('send', {__post: 1, dev: CFG.devices[i].id, cmd: 'rpc/' + m, payload: $('rpcp').value});
    $('rawpre').textContent = r.ok ? JSON.stringify(r.result, null, 2) : r.error;
}

/* ------------------------------------------------------------------ Bluetooth & Zigbee */
let BLE = [];
function bleCfg(addr) { return (CFG.ble || []).find(b => b.addr === addr) || null; }
function renderSensors() {
    $('sh-root').innerHTML = seg([['ble', 'Bluetooth (BLU)'], ['zigbee', 'Zigbee']], SUB === 'zigbee' ? 'zigbee' : 'ble', 'sensorTab') + filterBar() + '<div id="sbody"></div>';
    SUB === 'zigbee' ? drawZigbee() : drawBleTab();
}
function sensorTab(t) { SUB = t; renderSensors(); }
function drawBleTab() {
    const st = STATE.devices || {}, gws = CFG.devices.filter(d => (st[d.id] || {}).ble_gateway), g2 = CFG.devices.filter(d => d.gen >= 2 && !d.sleepy);
    const opt = l => l.map(d => '<option value="' + esc(d.id) + '">' + esc(d.name) + '</option>').join('');
    $('sbody').innerHTML = '<div class="card"><h2>Meine Bluetooth-Geräte</h2><div id="blel"></div></div>' +
        '<div class="card"><h2>Neues Gerät hinzufügen</h2><p class="mut">Shelly-BLU-Geräte (Taster, Tür-/Fenstersensor, Bewegungsmelder, H&amp;T …) funken per Bluetooth. Ein Shelly in der Nähe empfängt sie für dich.</p>' +
        (gws.length ? '<div class="step"><div class="n">1</div><div class="c"><h3>Welcher Shelly soll empfangen?</h3><p><select class="in auto" data-role="none" id="bgw">' + opt(gws) + '</select> <span class="mut">Nimm einen in der Nähe des neuen Geräts.</span></p></div></div>' +
            '<div class="step"><div class="n">2</div><div class="c"><h3>Suche starten und Gerät wecken</h3><p class="mut">Klicke auf „Suchen“ und halte dann am BLU-Gerät die Taste etwa 10 Sekunden gedrückt.</p><div class="row">' + btn('🔍 Suchen', 'bleDiscover()', 'pri') + btn('Heizkörperthermostat (BLU TRV) anlernen', 'bleTrv()') + '</div><div id="bfound"></div></div></div>'
            : '<div class="info">Keiner deiner Shellys kann Bluetooth-Geräte direkt anlernen. Das geht mit Pro-Geräten der Generation 2 sowie Generation 3 und 4. Nutze stattdessen den Empfänger unten.</div>') +
        details('blescript', 'Anderer Weg: Bluetooth-Empfänger einrichten (für Plus-Geräte und andere Marken)', '<p class="mut">Installiert ein kleines Skript auf einem Shelly ab Generation 2. Damit werden alle Geräte nach dem BTHome-Standard empfangen. Neue Geräte erscheinen dann oben unter „Empfangen, noch nicht hinzugefügt“.</p>' +
            (g2.length ? '<div class="row"><select class="in auto" data-role="none" id="sgw">' + opt(g2) + '</select>' + btn('Empfänger einrichten', 'bleScript("install")', 'pri') + btn('Prüfen', 'bleScript("status")') + btn('Entfernen', 'bleScript("remove")', 'red') + '</div>' : '<p class="mut">Dafür brauchst du mindestens ein Gerät ab Generation 2.</p>')) + '</div>';
    if (!gws.length) OPEN.blescript = true;
    drawBle();
}
function drawBle() {
    BLE = Object.values(STATE.ble || {}).sort((a, b) => (b.active - a.active) || String(a.name).localeCompare(String(b.name)));
    const row = (b, i) => {
        const c = bleCfg(b.addr) || {}, gw = Object.entries(b.gateways || {}), comp = gw.find(g => g[1] !== 'script'), bt = {grp: 'Bluetooth', id: b.id, st: b};
        const text = Object.entries(b.values || {}).filter(e => e[1] !== '' && e[0] !== 'rssi').slice(0, 5).map(e => esc(mnames('b_' + b.addr)[e[0]] || label(e[0]).replace(/ offen$/, '')) + ': ' + (typeof e[1] === 'boolean' ? boolText(e[0], e[1]) : withUnit(e[0], e[1]))).join(' · ');
        const gwn = gw.map(g => esc((CFG.devices.find(d => d.id === g[0]) || {name: g[0]}).name)).join(', ');
        return fItem((b.active && itemOf(b.id)) || Object.assign({name: b.name, kind: ''}, bt), '<div class="line row"><div class="ico">' + pic({grp: 'Bluetooth', id: b.active ? b.id : '', st: b, trv: b.type === 'trv'}, icon({grp: 'Bluetooth', kind: '', vals: b.values || {}, trv: b.type === 'trv'})) + '</div><div class="t" style="min-width:180px">' + (b.active ? nm(b) : esc(b.name)) + (b.active && assignText(bt) ? '<small>' + assignText(bt) + '</small>' : '') + '<small>' + (text || 'noch keine Werte') + '</small><small>vor ' + ago(b.ts) + (gwn ? ' · empfangen von ' + gwLinks({st: b}) : '') + (sigText({st: b, vals: b.values}) ? ' · Empfang ' + sigText({st: b, vals: b.values}) : '') + '</small>' + (b.decode_error ? '<small class="err">' + esc(b.decode_error) + '</small>' : '') + '</div>' +
            (b.active ? guessBtn(b.id) + '<a class="btn sm" style="text-decoration:none" href="' + esc(bleLxUrl({grp: 'Bluetooth', id: b.id, name: b.name, st: b})) + '">Loxone</a>' + btn(EDIT === b.addr ? 'Schließen' : 'Bearbeiten', 'EDIT=' + (EDIT === b.addr ? '""' : Q(b.addr)) + ';drawBle()', 'sm') : '<input class="in" style="width:190px" data-role="none" id="bn_' + i + '" placeholder="Name, z. B. Fenster Bad">' + btn('Hinzufügen', 'bleSave(' + i + ',true,$("bn_' + i + '").value)', 'pri sm')) + '</div>' +
            (EDIT === b.addr ? '<div style="padding:6px 0 16px"><div class="form"><label>Name</label><input class="in" data-role="none" id="bename" value="' + esc(c.name || b.name) + '"><label>Schlüssel <span class="mut">(nur bei Verschlüsselung)</span></label><input class="in" data-role="none" type="password" autocomplete="new-password" id="bekey" value="' + esc(c.key || '') + '" placeholder="32 Zeichen"></div><p class="mut x">ID <code>' + esc(b.id) + '</code> · Adresse ' + esc(b.addr) + (b.rssi ? ' · ' + esc(b.rssi) + ' dBm' : '') + '</p>' + assignHtml(bt) +
                '<div class="row" style="margin-top:12px">' + btn('Speichern', 'bleSave(' + i + ',true,$("bename").value,$("bekey").value)', 'pri') + (comp && comp[1].startsWith('bthomedevice') ? btn('Fehlende Messwerte ergänzen', 'bleSensors(' + i + ')') : '') + '<span class="sp"></span>' + btn('Nicht mehr verwenden', 'bleSave(' + i + ',false)', 'red') + (comp ? btn('Vom Shelly abmelden', 'bleRemove(' + i + ')', 'red') : '') + '</div></div>' : ''), !b.active);
    };
    const on = BLE.map((b, i) => b.active ? row(b, i) : '').join(''), off = BLE.map((b, i) => b.active ? '' : row(b, i)).join('');
    $('blel').innerHTML = (on || '<p class="mut">Noch keine Bluetooth-Geräte.</p>') + (off ? '<h3 style="margin-top:14px">Empfangen, noch nicht hinzugefügt</h3><p class="mut">Das können auch Geräte deiner Nachbarn sein.</p>' + off : '');
    applyF();
}
async function bleSave(i, on, name, key) {
    const b = BLE[i], c = bleCfg(b.addr) || {}, list = (CFG.ble || []).filter(x => x.addr !== b.addr);
    list.push({addr: b.addr, id: c.id || '', name: name !== undefined ? name.trim() : c.name || '', key: key !== undefined ? key.trim() : c.key || '', enabled: on});
    const mt = JSON.parse(JSON.stringify(CFG.meta && !Array.isArray(CFG.meta) ? CFG.meta : {})), mk = 'b_' + b.addr;
    if (name !== undefined && name.trim() && name.trim() !== b.name) mt[mk] = Object.assign({}, mt[mk], {alias: name.trim(), orig: false});
    if (await saveCfg({ble: list, general: {meta: mt}})) { EDIT = ''; setTimeout(load, 2800); }
}
async function bleDiscover() {
    const box = $('bfound');
    box.innerHTML = '<div class="bar"><i style="width:8%"></i></div><p>Suche läuft 30 Sekunden – <b>jetzt die Taste am BLU-Gerät drücken</b>.</p>';
    setTimeout(() => { const b = box.querySelector('.bar i'); if (b) { b.style.transition = 'width 30s linear'; b.style.width = '100%'; } }, 50);
    const gw = $('bgw').value, r = await api('ble_discover', {__post: 1, dev: gw, seconds: 30});
    if (!r.ok) { box.innerHTML = '<p class="err">' + esc(friendly(r.error)) + '</p>'; return; }
    window._bf = r.found;
    box.innerHTML = r.found.length ? r.found.map((f, i) => '<div class="line row"><div class="ico">🔘</div><div class="t">' + esc(f.name || 'Bluetooth-Gerät') + '<small>' + esc(f.addr) + '</small></div>' + (f.known ? '<span class="chip ok">schon angelernt</span>' : '<input class="in" style="width:180px" data-role="none" id="fn_' + i + '" placeholder="Name, z. B. Fenster Bad">' +
        (f.encrypted ? '<input class="in" style="width:180px" data-role="none" id="fk_' + i + '" placeholder="Schlüssel (32 Zeichen)">' : '') + btn('Hinzufügen', 'bleAdd(' + Q(gw) + ',' + i + ')', 'pri')) + '</div>').join('') : '<p class="mut">Nichts gefunden. Bitte näher herangehen und die Taste länger drücken.</p>';
}
async function bleAdd(gw, i) {
    const f = window._bf[i];
    const r = await api('ble_add', {__post: 1, dev: gw, addr: f.addr, name: $('fn_' + i).value.trim(), key: $('fk_' + i) ? $('fk_' + i).value.trim() : ''});
    msg(r.ok ? (r.sensors.length ? 'Hinzugefügt mit ' + r.sensors.length + ' Messwert(en)' : 'Hinzugefügt – Messwerte kommen mit der nächsten Meldung. Falls nicht: „Bearbeiten → Fehlende Messwerte ergänzen“.') : friendly(r.error), r.ok);
    if (r.ok) setTimeout(load, 4000);
}
function bleComp(i) { return Object.entries(BLE[i].gateways || {}).filter(g => g[1] !== 'script'); }
async function bleSensors(i) {
    const [gw, key] = bleComp(i)[0], r = await api('ble_sensors', {__post: 1, dev: gw, addr: BLE[i].addr, key: key});
    msg(r.ok ? (r.sensors.length ? 'Ergänzt: ' + r.sensors.map(s => label(s)).join(', ') : 'Es fehlt nichts.') : friendly(r.error), r.ok);
}
async function bleRemove(i) {
    if (!confirm('„' + BLE[i].name + '“ von allen Shellys abmelden? Es muss danach neu angelernt werden.')) return;
    for (const [gw, key] of bleComp(i)) await act('ble_remove', {dev: gw, addr: BLE[i].addr, key: key});
    EDIT = ''; setTimeout(load, 3000);
}
function bleTrv() { act('ble_trv_pair', {dev: $('bgw').value}).then(r => { if (r.ok) msg('Anlernen ist 60 Sekunden aktiv. Versetze jetzt das Thermostat in den Anlernmodus.', true); }); }
async function bleScript(type) {
    const dev = $('sgw').value;
    if (type === 'status') { const r = await api('ble_script_status', {dev: dev}); msg(r.ok ? (r.installed ? (r.running ? 'Der Empfänger läuft.' : 'Der Empfänger ist installiert, aber gestoppt.') : 'Hier ist kein Empfänger eingerichtet.') : friendly(r.error), r.ok); return; }
    if (type === 'remove' && !confirm('Empfänger von diesem Shelly entfernen?')) return;
    if (type === 'install' && !confirm('Auf diesem Shelly wird ein Skript installiert und bei Bedarf Bluetooth eingeschaltet (dann startet er kurz neu). Fortfahren?')) return;
    act('ble_script', {dev: dev, type: type}, 'Einen Moment …');
}
function drawZigbee() {
    const z = STATE.z2m || {}, st = STATE.devices || {}, list = STATE.zigbee || [];
    const g4 = CFG.devices.filter(d => { const s = st[d.id] || {}; return (s.zigbee !== undefined && s.zigbee !== null) || (s.gen || d.gen) >= 4; });
    $('sbody').innerHTML = '<div class="info">💡 <b>Gut zu wissen:</b> Ein Shelly kann selbst keine Zigbee-Geräte aufnehmen. Dafür brauchst du einen Zigbee-USB-Stick und das kostenlose Programm <b>Zigbee2MQTT</b>. Das Plugin holt dessen Geräte hierher.</div>' +
        '<div class="card"><div class="row"><div style="flex:1;min-width:200px"><h2>Zigbee2MQTT verwenden</h2><div class="mut">' + (CFG.z2m_enabled ? (z.state === 'online' ? '<span class="dot on"></span>verbunden' : '<span class="dot off"></span>Zigbee2MQTT meldet sich nicht') : 'ausgeschaltet') + (z.permit_join ? ' · Anlernen ist aktiv' : '') + '</div></div>' + sw(CFG.z2m_enabled, 'saveZ2m({z2m_enabled:this.checked})', 'Zigbee2MQTT') + '</div>' +
        (CFG.z2m_enabled ? '<div class="row" style="margin-top:12px">' + btn('Neues Gerät anlernen (4 Minuten)', 'send("zigbee","permit_join",240).then(r=>r.ok&&msg("Anlernen aktiv – jetzt das Zigbee-Gerät in den Anlernmodus versetzen.",true))', 'pri') + btn('Anlernen beenden', 'send("zigbee","permit_join",0)') + '</div>' : '') +
        '<div class="form x" style="margin-top:14px"><label>Basis-Topic</label><input class="in" data-role="none" id="zbase" value="' + esc(CFG.z2m_base || 'zigbee2mqtt') + '" onchange="saveZ2m({z2m_base:this.value})"><label>Geräte</label><select class="in" data-role="none" onchange="saveZ2m({z2m_filter:this.value})"><option value="all">alle</option><option value="shelly"' + (CFG.z2m_filter === 'shelly' ? ' selected' : '') + '>nur Shelly</option></select></div></div>' +
        (CFG.z2m_enabled ? '<div class="card"><h2>Zigbee-Geräte (' + list.length + ')</h2>' + (list.map(d => fItem(itemOf(d.id) || {grp: 'Zigbee', id: d.id, name: d.name, st: d}, '<div class="line row"><div class="ico">' + pic({grp: 'Zigbee', id: d.id, st: d}, icon({grp: 'Zigbee', kind: d.model || '', vals: d.values || {}, exposes: d.exposes || []})) + '</div><div class="t">' + nm({id: d.id, name: zName(d)}) + (assignText({grp: 'Zigbee', st: d}) ? '<small>' + assignText({grp: 'Zigbee', st: d}) + '</small>' : '') + '<small>' + esc(d.vendor) + ' ' + esc(d.model) + (d.ts ? ' · vor ' + ago(d.ts) : ' · noch keine Werte') + (sigText({vals: d.values}) ? ' · Empfang ' + sigText({vals: d.values}) : '') + '</small></div>' + guessBtn(d.id) + '</div>')).join('') || '<p class="mut">Noch keine Geräte.</p>') + '<p class="mut">Bedienen kannst du sie in der Übersicht.</p></div>' : '') +
        (g4.length ? details('zg4', 'Shelly Generation 4 in ein Zigbee-Netz aufnehmen', '<p class="mut">Normalerweise nicht nötig: Über WLAN liefern die Geräte mehr Werte. Im Zigbee-Modus kann der Shelly keine Bluetooth-Geräte empfangen.</p>' + g4.map(d => '<div class="line row"><div class="t">' + esc(d.name) + '<small id="zg_' + esc(d.id) + '">' + esc(word((st[d.id] || {}).zigbee || 'Status unbekannt')) + '</small></div>' + btn('Prüfen', 'zgStatus(' + Q(d.id) + ')', 'sm') + btn('Einschalten', 'zgSet(' + Q(d.id) + ',"on")', 'sm') + btn('Netz beitreten', 'zgSet(' + Q(d.id) + ',"join")', 'sm') + btn('Ausschalten', 'zgSet(' + Q(d.id) + ',"off")', 'sm red') + '</div>').join(''), 'card') : '');
    applyF();
}
async function zgStatus(id) { const r = await api('zigbee_status', {dev: id}); $('zg_' + id).textContent = r.ok ? (r.config && r.config.enable ? 'ein' : 'aus') + ', ' + word((r.status || {}).network_state) : friendly(r.error); }
function zgSet(id, t) { if (t !== 'join' && !confirm('Zigbee ' + (t === 'on' ? 'einschalten' : 'ausschalten') + '? Das Gerät startet eventuell neu.' + (t === 'on' ? ' Es kann dann keine Bluetooth-Geräte mehr empfangen.' : ''))) return; act('zigbee', {dev: id, type: t}); }
async function saveZ2m(o) { if (await saveCfg({general: o})) setTimeout(load, 2800); }

/* ------------------------------------------------------------------ Loxone */
// navigator.clipboard exists only on https/localhost, LoxBerry usually runs on plain http
async function copyText(text) {
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; } } catch (e) { /* fall through */ }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
    document.body.appendChild(ta);
    ta.select();
    ta.setSelectionRange(0, text.length);
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    return ok;
}
let LASTCOPY = '';        // for "Einfügen": a page without https must not read the clipboard
async function copyMsg(text, el) {
    LASTCOPY = text;
    if (await copyText(text)) {
        msg('Kopiert: ' + (text.length > 160 ? text.slice(0, 160) + ' …' : text), true);
        if (el && el.tagName === 'BUTTON' && el.textContent !== '✓ Kopiert') { const t = el.textContent; el.textContent = '✓ Kopiert'; setTimeout(() => { el.textContent = t; }, 1500); }
    } else window.prompt('Automatisches Kopieren nicht möglich – bitte mit Strg+C kopieren:', text);
}
function cp(text) { return btn('Kopieren', 'copyMsg(' + Q(text) + ',this)', 'sm'); }
function apiOn() { return !!CFG.api_enabled; }
function apiPath() { return '/plugins/' + API_BASE.split('/plugins/')[1]; }
const PUSH = ['single_push', 'double_push', 'triple_push', 'long_push'];
let LX = {dev: new URLSearchParams(location.search).get('dev') || '', what: new URLSearchParams(location.search).get('what') === 'in' ? 'in' : 'tpl', flt: new URLSearchParams(location.search).get('flt') || '', via: new URLSearchParams(location.search).get('via') || ''}, ROWS = [];
function valueRows(t) {
    const rows = [{k: 'online', v: t.online, type: 'digital'}];
    for (const k of Object.keys(t.vals).sort()) {
        if (k === 'sys/uptime' || k === 'online') continue;
        const v = t.vals[k];
        rows.push({k: k, v: v, type: typeof v === 'boolean' ? 'digital' : typeof v === 'number' ? 'analog' : 'text'});
    }
    const ev = new Set(t.events || []);
    (t.inputs || []).forEach(i => PUSH.forEach(p => ev.add('input/' + i + '/' + p)));
    for (const k of [...ev].sort()) rows.push({k: k, v: null, type: 'impuls'});
    const keys = rows.map(r => r.k);
    rows.forEach(r => { r.label = label(r.k, keys, t.names); });
    return rows;
}
// the ways a value can get into the Miniserver
function copyForms(t, r) {
    const topic = (CFG.topic || 'shelly') + '/' + (t.tid || t.id) + '/' + r.k;
    return {topic: topic, http: topic.replace(/[\/%]/g, '_'), udp: r.type === 'text' ? '' : 'MQTT:\\i' + topic + '=\\i\\v'};
}
// commands of a device (same list as the template generator in shelly.py)
function commandRows(t) {
    const out = [], keys = Object.keys(t.vals).sort();
    const add = (l, on, off) => out.push({label: l, on: on, off: off || ''});
    for (const k of keys) {
        const nm = label(k.replace(/\/[^/]*$/, '/'), keys, t.names).replace(/ – $/, '');
        let m = k.match(/^(switch|light|rgb|rgbw|cct|rgbcct)\/(\d+)\/output$/);
        if (m) {
            const a = m[1] + '/' + m[2] + '/';
            add(nm + ' ein / aus', a + 'on', a + 'off');
            if (m[1] !== 'switch') add(nm + ' Helligkeit (0–100)', a + 'brightness <v>');
            if (m[1].startsWith('rgb')) add(nm + ' Farbe (Loxone)', a + 'loxcolor <v>');
        }
        m = k.match(/^cover\/(\d+)\/state$/);
        if (m) { const a = 'cover/' + m[1] + '/'; add(nm + ' auf', a + 'open', a + 'stop'); add(nm + ' zu', a + 'close', a + 'stop'); add(nm + ' Position (0 = offen)', a + 'loxposition <v>'); }
        m = k.match(/^(?:thermostat\/(\d+)\/)?target_C$/);
        if (m) add('Solltemperatur', 'thermostat/' + (m[1] || 0) + '/target <v>');
        m = k.match(/^boolean\/(\d+)\/value$/);
        if (m) add(nm + ' ein / aus', 'boolean/' + m[1] + ' 1', 'boolean/' + m[1] + ' 0');
        m = k.match(/^number\/(\d+)\/value$/);
        if (m) add(nm, 'number/' + m[1] + ' <v>');
        if (t.grp === 'Zigbee') {
            m = k.match(/^state(?:_l(\d+))?$/);
            if (m) add((t.names[k] || 'Schalter ' + (m[1] || '')) + ' ein / aus', 'switch/' + (m[1] || 0) + ' 1', 'switch/' + (m[1] || 0) + ' 0');
            if (k === 'brightness') add('Helligkeit (0–100)', 'brightness <v>');
            if (k === 'position') add('Position (0 = offen)', 'loxposition <v>');
        }
    }
    return out;
}
function cmdText(t, c) {
    if (!c) return '';
    const [a, v] = c.split(' ');
    return 'publish ' + (CFG.topic || 'shelly') + '/cmd/' + (t.tid || t.id) + '/' + a + ' ' + (v || '1');
}
// commands straight to the device (no LoxBerry in between); Loxone colours and the inverted blind position need the plugin
function directRows(t) {
    const out = [], keys = Object.keys(t.vals).sort(), model = (t.dev || {}).model || t.st.model || '';
    const add = (l, on, off) => out.push({label: l, on: on, off: off || ''});
    if (t.gen >= 2) keys.forEach(k => { const m = k.match(/^(smoke|flood)\/(\d+)\/alarm$/); if (m) add('Alarm stumm schalten', '/rpc/' + (m[1] === 'smoke' ? 'Smoke' : 'Flood') + '.Mute?id=' + m[2]); });
    if (!t.dev || t.dev.sleepy || !t.gen) return out;
    for (const k of keys) {
        const nm = label(k.replace(/\/[^/]*$/, '/'), keys, t.names).replace(/ – $/, '');
        let m = k.match(/^(switch|light|rgb|rgbw|cct|rgbcct)\/(\d+)\/output$/);
        if (m) {
            const ty = m[1], n = m[2];
            if (t.gen >= 2) {
                const rpc = '/rpc/' + {switch: 'Switch', light: 'Light', rgb: 'RGB', rgbw: 'RGBW', cct: 'CCT', rgbcct: 'RGBCCT'}[ty] + '.Set?id=' + n;
                add(nm + ' ein / aus', rpc + '&on=true', rpc + '&on=false');
                if (ty !== 'switch') add(nm + ' Helligkeit (1–100)', rpc + '&on=true&brightness=<v>');
            } else {
                const base = '/' + (ty === 'switch' ? 'relay' : model === 'SHRGBW2' ? (ty === 'light' ? 'white' : 'color') : 'light') + '/' + n + '?turn=';
                add(nm + ' ein / aus', base + 'on', base + 'off');
                const color = ty !== 'light' || t.vals['light/' + n + '/mode'] === 'color';
                if (ty !== 'switch') add(nm + ' Helligkeit (1–100)', base + 'on&' + (color ? 'gain' : 'brightness') + '=<v>');
            }
        }
        m = k.match(/^cover\/(\d+)\/state$/);
        if (m) {
            const a = t.gen >= 2 ? {o: '/rpc/Cover.Open?id=' + m[1], c: '/rpc/Cover.Close?id=' + m[1], s: '/rpc/Cover.Stop?id=' + m[1], p: '/rpc/Cover.GoToPosition?id=' + m[1] + '&pos=<v>'}
                : {o: '/roller/' + m[1] + '?go=open', c: '/roller/' + m[1] + '?go=close', s: '/roller/' + m[1] + '?go=stop', p: '/roller/' + m[1] + '?go=to_pos&roller_pos=<v>'};
            add(nm + ' auf', a.o, a.s); add(nm + ' zu', a.c, a.s); add(nm + ' Position (100 = offen)', a.p);
        }
        m = k.match(/^thermostat\/(\d+)\/target_C$/);
        if (m) add('Solltemperatur', t.gen >= 2 ? '/rpc/Thermostat.SetConfig?id=' + m[1] + '&config=%7B%22target_C%22:<v>%7D' : '/settings/thermostats/' + m[1] + '?target_t_enabled=1&target_t=<v>');
        m = k.match(/^boolean\/(\d+)\/value$/);
        if (m) add(nm + ' ein / aus', '/rpc/Boolean.Set?id=' + m[1] + '&value=true', '/rpc/Boolean.Set?id=' + m[1] + '&value=false');
        m = k.match(/^number\/(\d+)\/value$/);
        if (m) add(nm, '/rpc/Number.Set?id=' + m[1] + '&value=<v>');
    }
    return out;
}
function saveBlob(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    msg('Vorlage heruntergeladen: ' + name, true);
}
/* One choice for the whole page: 'shelly' = device <-> Miniserver (UDP + HTTP), 'mqtt' = MQTT gateway.
   Gen1 values, Zigbee and Bluetooth received by script are available over MQTT only. */
function conn() { return LX.via === 'mqtt' || (!LX.via && store('conn') === 'mqtt') ? 'mqtt' : 'shelly'; }
function setConn(c) { LX.via = ''; store('conn', c); renderLoxone(); }
function gwFound() { return MQS && store('wayman') !== '1' && (MQS.use === 'udp' || MQS.use === 'http') ? MQS.use : ''; }     // read from the settings of the gateway
function gwWay() { return gwFound() || (store('way') === 'http' ? 'http' : 'udp'); }
function setWay(w) { store('way', w); renderLoxone(); }
function lxWay() { return gwWay(); }
// MQTT topics: of the plugin (all devices) or of the Shelly itself (central MQTT settings)
function mqSrc() { return (store('mqsrc') || (CFG.mq_subs || {}).src) === 'shelly' ? 'shelly' : 'plugin'; }
function setMqSrc(v) { store('mqsrc', v); renderLoxone(); }
/* ---- MQTT: source, way and the values the gateway subscribes to */
let MQSTAMP = '', MQFULL = 0, TSL = false, MQS = null, SEL = null, MQO = {}, MQF = '';
const MQG = [['out', '🔌 Schaltkanäle des Shelly', 'Relais, Licht, Rollladen'], ['in', '🎚 Taster und Schalter am Shelly', 'Eingänge SW/S1/S2'], ['val', '📊 Sensoren und Messwerte', '']];
function mqGroup(k) {
    return /^(input|button|channel)(\/|$)|^action$/.test(k) ? 'in'
        : /^(switch|light|rgb|rgbw|cct|rgbcct)\/\d+\/(output|brightness|red|green|blue|white|ct|temp|rgb|mode|effect)$|^cover\/\d+\/(state|position)$|^(boolean|number|enum|text)\/|^thermostat\/\d+\/(target_C|position|enable)$|^(blutrv\/\d+\/)?target_C$|^(brightness|position)$|^state(_l\d+)?$/.test(k) ? 'out' : 'val';
}
function mqSel() {      // working copy; saved with "Abonnieren"
    if (!SEL) { const s = CFG.mq_subs || {}, o = x => x && !Array.isArray(x) ? JSON.parse(JSON.stringify(x)) : {}; SEL = {mode: s.mode === 'pick' ? 'pick' : 'all', src: s.src, sel: {plugin: o((s.sel || {}).plugin), shelly: o((s.sel || {}).shelly)}, dirty: !s.mode}; }
    return SEL;
}
function mqOf(id) { return mqSel().sel[mqSrc()][id] || {}; }
function gwV2() { return !!MQS && MQS.ver === 2; }
function mqNorm(t) { return gwV2() ? t : String(t).split('|')[0]; }       // gateway V1: the whole message of a component, V2: single values of it
function mqHas(sel, v) { return mqSrc() === 'plugin' ? v.k in sel : Object.values(sel).some(x => mqNorm(x) === mqNorm(v.t)); }
// is this value subscribed (as saved)?
function subOk(t, k) {
    const s = CFG.mq_subs || {};
    if (!s.mode || (s.mode === 'all' && s.src === mqSrc())) return true;
    const x = ((s.sel || {})[mqSrc()] || {})[t.id] || {}, v = (mqVals(t) || []).find(y => y.k === k);
    return v ? mqHas(x, v) : k in x;
}
// subscribed as saved, for the rows in "In Loxone übernehmen"
function subInfo(t) {
    const s = CFG.mq_subs || {}, vals = mqVals(t);
    if (!s.mode || (s.mode === 'all' && s.src === mqSrc())) return {have: 1, part: false, txt: '✓ alle Werte abonniert'};
    const x = ((s.sel || {})[mqSrc()] || {})[t.id] || {};
    if (vals) { const h = vals.filter(v => mqHas(x, v)).length; return {have: h, part: h > 0 && h < vals.length, txt: !h ? 'nicht abonniert' : h === vals.length ? '✓ alle ' + h + ' Werte abonniert' : '✓ ' + h + ' von ' + vals.length + ' Werten abonniert'}; }
    const n = Object.keys(x).length;
    return {have: n, part: false, txt: n ? '✓ ' + n + ' Werte abonniert' : 'nicht abonniert'};
}
// what Loxone needs for one value: name of the virtual input (HTTP) or the UDP command recognition
function natForm(r) { return {udp: r.check, http: gwV2() && r.path ? (r.sub + '_' + r.path.replace(/@@/g, '_')).replace(/[\/ %]/g, '_') : r.topic.replace(/[\/%]/g, '_')}; }
function inForm(t, k) {
    if (mqNative(t)) { const r = MROWS[t.id] && MROWS[t.id].rows.find(x => x.k === k); return r ? natForm(r) : null; }
    const r = valueRows(t).find(x => x.k === k);
    return r ? copyForms(t, r) : null;
}
function inCopy(t, k) {
    const f = inForm(t, k), http = gwWay() === 'http', s = f ? (http ? f.http : f.udp) : '';
    return s ? dirBtn('in', '📋', 'copyMsg(' + Q(s) + ',this)', (http ? 'Name des virtuellen Eingangs kopieren: ' : 'Befehlserkennung für den virtuellen UDP-Eingang kopieren: ') + s).replace('class="btn sm ', 'class="btn sm mqcp ') : '';
}
// blue part of the legend, shown above the list where the values are ticked
function mqInLegend() {
    const http = gwWay() === 'http';
    return dirLegend((http ? 'virtuelle Eingänge mit festem Namen' : 'Werte über UDP 11883') + ' · <b style="margin:0">📋</b> kopiert ' + (http ? 'den Namen' : 'die Befehlserkennung'), '') +
        '<p class="mut" style="margin:-4px 0 6px">☑ = In MQTT abonniert – im Plugin und im MQTT-Gateway</p>';
}
function subBox(t, k) {
    const on = subOk(t, k);
    return '<label class="subck' + (on ? ' on' : '') + '" title="Im Plugin und im MQTT-Gateway abonnieren"><input type="checkbox" data-role="none"' + (on ? ' checked' : '') + ' onchange="' + esc('subSet(' + Q(t.id) + ',' + Q(k) + ',this.checked)') + '"> abonniert</label>';
}
// a tick in the list: saved at once, in the plugin and in the MQTT gateway
async function subSet(id, k, on) {
    const t = itemOf(id), redraw = () => drawLx();
    if (!await mqNeed(t)) return redraw();
    const s = mqSel();
    if (s.mode !== 'pick') {
        if (on) { if (!await mqSave(true)) redraw(); return; }
        if (!confirm('Bisher ist „Alles“ abonniert. Dafür wird auf „Auswahl“ umgestellt: alles andere bleibt abonniert, nur ' + (k ? 'dieser Wert' : 'dieses Gerät') + ' nicht mehr. Fortfahren?')) return redraw();
        msg('Frage die Geräte ab …', true);
        for (const x of mqItems()) if (mqSrc() === 'plugin' || !x.dev.sleepy || mqVals(x)) await mqNeed(x);
        s.sel[mqSrc()] = {};
        mqItems().forEach(x => { const v = mqVals(x); if (v) mqPut(x, v, true); });
        s.mode = 'pick';
    }
    const v = mqVals(t);
    mqPut(t, k ? v.filter(x => x.k === k) : v, on);
    if (!await mqSave(true)) redraw();
}
function subChip(t, k) { return subOk(t, k) ? '' : ' <span class="chip">nicht abonniert</span>'; }
// values of a device; null = not asked yet (topics of the Shelly itself)
function mqVals(t) {
    if (mqSrc() === 'shelly') { const r = MROWS[t.id]; return r ? r.rows.map(x => ({k: x.k, t: (x.sub || '') + (x.path ? '|' + x.path : ''), title: label(x.k, r.rows.map(y => y.k), t.names), v: x.v})) : null; }
    return valueRows(t).filter(r => r.type !== 'text' || gwWay() === 'http').map(r => ({k: r.k, t: '', title: r.label, v: r.v}));
}
function mqItems() { return allItems().filter(t => mqSrc() === 'plugin' || t.dev); }
function mqCard(on, js, title, text) { return '<button type="button" data-role="none" class="mqo' + (on ? ' on' : '') + '" aria-pressed="' + !!on + '" onclick="' + esc(js) + '"><b>' + (on ? '● ' : '○ ') + title + '</b><small>' + text + '</small></button>'; }
function mqSetup() {
    const s = mqSel(), nat = mqSrc() === 'shelly', way = gwWay(), found = gwFound();
    return '<p class="mqflow"><span>Shelly</span> → <span>LoxBerry (MQTT)</span> → <span>Miniserver</span></p><p class="mut">Der LoxBerry sammelt die Werte und gibt sie an Loxone weiter. Dafür drei Angaben:</p>' +
        '<h3>A. Wer liefert die Werte?</h3><div class="mqos">' +
        mqCard(!nat, 'setMqSrc("plugin")', 'Das Plugin <span class="chip ok">empfohlen</span>', 'Für alle Geräte, auch Bluetooth, Zigbee und Tasten. Im Shelly ist nichts einzustellen.') +
        mqCard(nat, 'setMqSrc("shelly")', 'Jeder Shelly selbst', 'Läuft auch, wenn das Plugin steht. Nur WLAN-Shellys, ohne Bluetooth, Zigbee, Tasten und Loxone-Farben.') + '</div>' +
        (nat ? '<p class="mut">Voraussetzung: MQTT ist in den Shellys eingeschaltet. <a href="index.php?tab=settings&amp;sub=mqtt">Jetzt für alle einrichten</a></p>' : '') +
        '<h3>B. Wie kommen sie in den Miniserver?</h3>' + (found
            ? '<p><span class="chip ok">✓ ' + found.toUpperCase() + '</span> <span class="mut">so ist dein MQTT-Gateway eingestellt.</span> ' + btn('Selbst wählen', 'store("wayman","1");store("way",' + Q(found) + ');renderLoxone()', 'sm') + '</p>'
            : '<div class="mqos">' + mqCard(way === 'http', 'setWay("http")', 'HTTP', 'Für jeden Wert ein virtueller Eingang mit festem Namen. Auch Texte möglich.') + mqCard(way === 'udp', 'setWay("udp")', 'UDP', 'Alle Werte über einen virtuellen UDP-Eingang. Mit Vorlage zum Importieren.') + '</div><p class="mut">Nimm das, was im MQTT-Gateway des LoxBerry eingestellt ist.' + (MQS && MQS.use === 'both' ? ' Bei dir ist beides eingeschaltet.' : '') + (MQS && store('wayman') === '1' && /^(udp|http)$/.test(MQS.use) ? ' ' + btn('Automatisch erkennen', 'store("wayman","");renderLoxone()', 'sm') : '') + '</p>') +
        '<h3>C. Was soll abonniert werden?</h3><p class="mut">Nur abonnierte Werte kommen im Miniserver an (als Eingang in Loxone). Zum Schalten (Ausgang in Loxone) ist kein Abonnement nötig.</p><div class="mqos">' +
        mqCard(s.mode === 'all', 'mqMode("all")', 'Alles', 'Alle Werte aller Geräte, auch später hinzugefügte.') +
        mqCard(s.mode === 'pick', 'mqMode("pick")', 'Auswahl', 'Nur angehakte Geräte und Werte (Schaltkanäle, Taster, Messwerte). Entlastet den Miniserver.') + '</div>' +
        (s.mode === 'pick' ? '<div id="mqpick">' + mqPick() + '</div>' : '') + '<div id="mqfoot">' + mqFoot() + '</div>';
}
function mqPick() {
    const items = mqItems(), f = MQF.trim().toLowerCase();
    return (items.length > 4 ? '<input class="in auto" type="search" data-role="none" id="mqq" aria-label="Gerät suchen" placeholder="🔍 Gerät suchen" value="' + esc(MQF) + '" oninput="MQF=this.value;mqDraw()">' : '') +
        mqInLegend() + '<div class="row" style="margin:8px 0"><span class="mut">Bei allen Geräten:</span>' + MQG.map(g => btn('☑ ' + g[1], 'mqPickAll(' + Q(g[0]) + ')', 'sm')).join('') + btn('Nichts', 'mqNone()', 'sm') + '</div><div id="mqlist">' + mqList(items, f) + '</div>';
}
function mqList(items, f) {
    return items.filter(t => !f || fText(t).includes(f)).map(t => {
        const vals = mqVals(t), sel = mqOf(t.id), n = Object.keys(sel).length, open = MQO[t.id];
        const box = (on, part, js, html, cls) => '<label class="mqc ' + (cls || '') + '"><input type="checkbox" data-role="none"' + (on ? ' checked' : '') + (part ? ' data-ind="1"' : '') + ' onchange="' + esc(js) + '"><span>' + html + '</span></label>';
        const total = vals ? vals.length : 0, have = vals ? vals.filter(v => mqHas(sel, v)).length : n;
        return '<div class="mqd"><div class="row">' + box(vals ? total && have === total : n > 0, vals ? have > 0 && have < total : false, 'mqDev(' + Q(t.id) + ',this.checked)', '<b>' + esc(t.name) + '</b> <small>' + esc(t.kind) + ' · ' + (vals ? have + ' von ' + total + ' Werten' : n ? n + ' Werte' : 'nichts gewählt') + '</small>' + (mqSrc() === 'shelly' && (MROWS[t.id] || {}).enable === false ? ' <span class="chip warn">MQTT im Shelly aus</span>' : ''), 'dev') +
            btn(open ? 'Schließen' : 'Einzeln wählen', 'mqOpen(' + Q(t.id) + ')', 'sm') + '</div>' +
            (!open ? '' : !vals ? '<p class="mut">Frage das Gerät ab …</p>' : MQG.map(g => {
                const l = vals.filter(v => mqGroup(v.k) === g[0]), h = l.filter(v => mqHas(sel, v)).length;
                return !l.length ? '' : '<div class="mqg">' + box(h === l.length, h > 0 && h < l.length, 'mqGrp(' + Q(t.id) + ',' + Q(g[0]) + ',this.checked)', '<b>' + g[1] + '</b>' + (g[2] ? ' <small>' + g[2] + '</small>' : '')) + '<div class="mqv">' + l.map(v => '<div class="mqvi">' + box(mqHas(sel, v), false, 'mqVal(' + Q(t.id) + ',' + Q(v.k) + ',this.checked)', esc(v.title) + (v.v === null || v.v === undefined ? '' : ' <small>' + (typeof v.v === 'boolean' ? (v.v ? 1 : 0) : withUnit(v.k.split('/').pop(), v.v)) + '</small>')) + inCopy(t, v.k) + '</div>').join('') + '</div></div>';
            }).join('')) + '</div>';
    }).join('') || '<p class="mut">Nichts gefunden.</p>';
}
function mqCount() { const ids = new Set(mqItems().map(t => t.id)); return Object.entries(mqSel().sel[mqSrc()]).filter(e => ids.has(e[0])).reduce((n, e) => n + (mqSrc() === 'plugin' ? Object.keys(e[1]).length : new Set(Object.values(e[1]).map(mqNorm)).size), 0); }
function mqFoot() {
    const s = mqSel(), saved = CFG.mq_subs || {}, n = mqCount(), dirty = s.dirty || saved.src !== mqSrc(), own = [CFG.topic || 'shelly', CFG.mq_base || 'shellies', 'shellies'];
    const wide = MQS && s.mode === 'pick' ? MQS.manual.filter(m => !MQS.topics.includes(m)).filter(m => m === '#' || (m.endsWith('/#') && own.some(b => b === m.slice(0, -2) || b.startsWith(m.slice(0, -1))))) : [];
    const link = '<a class="btn sm" style="text-decoration:none" href="/admin/system/mqtt-gateway.cgi?form=subscriptions" target="_blank">Abonnements öffnen</a>';
    return '<div class="row" style="margin-top:12px">' + btn(s.mode === 'pick' ? 'Abonnieren (' + n + ' Wert' + (n === 1 ? '' : 'e') + ')' : 'Alles abonnieren', 'mqSave()', dirty ? 'pri' : '') + (dirty ? '<span class="err">Noch nicht übernommen</span>' : MQS && MQS.active ? '<span class="chip ok">✓ Mit dem MQTT-Gateway V' + MQS.ver + ' abgeglichen</span>' : '<span class="chip ok">✓ Übernommen</span>') + (MQS && MQS.active ? btn('↻ Jetzt abgleichen', 'mqSubsLoad(true,true)', 'sm') : '') + '</div>' +
        '<p class="mut">' + (MQS && MQS.error ? '<span class="err">' + esc(MQS.error) + (MQS.ver === 1 ? ' – die Abonnements stehen ersatzweise in der Datei des Plugins.' : ' – bitte die Abonnements im Gateway von Hand eintragen.') + '</span>' : 'Änderungen gelten in beide Richtungen: Was du hier abonnierst, steht auch im MQTT-Gateway. Was du dort hinzufügst oder löschst, wird hier übernommen.') + (gwV2() ? ' Das Gateway V2 kennt keine Platzhalter, deshalb wird jeder Wert einzeln eingetragen.' : '') + (s.mode === 'all' && gwWay() === 'http' ? ' Bei HTTP lieber „Auswahl“ nehmen: Werte ohne passenden virtuellen Eingang erzeugen Fehler im Miniserver.' : '') + (mqExtra() ? ' Zusätzlich sind ' + mqExtra() + ' Werte ' + (mqSrc() === 'plugin' ? 'direkt von den Shellys' : 'vom Plugin') + ' abonniert.' : '') + '</p>' +
        (wide.length ? '<div class="upd">⚠ <span>Im MQTT-Gateway ist von Hand <b>' + esc(wide.join(', ')) + '</b> eingetragen. Dadurch kommt weiterhin alles an. Bitte dort löschen.</span> ' + link + '</div>' : '') +
        (MQS && MQS.topics.length ? details('mqt', 'Eingetragene Abonnements (' + MQS.topics.length + ')', '<div class="row">' + btn('Alle kopieren', 'copyMsg(MQS.topics.join("\\n"),this)', 'sm') + link + '</div><pre class="mqt">' + esc(MQS.topics.map(t => t.replace('|', '  →  ').replace(/@@/g, ' / ')).join('\n')) + '</pre>') : '');
}
function mqInd() { document.querySelectorAll('#mqset [data-ind]').forEach(e => { e.indeterminate = true; }); }
function mqDraw() { if ($('mqlist')) $('mqlist').innerHTML = mqList(mqItems(), MQF.trim().toLowerCase()); if ($('mqfoot')) $('mqfoot').innerHTML = mqFoot(); mqInd(); }
function mqMode(m) { mqSel().mode = m; SEL.dirty = true; if ($('mqset')) $('mqset').innerHTML = mqSetup(); mqInd(); if (TAB === 'loxone' && $('lxb')) drawLx(); }      // step 2: blue legend only without "Auswahl"
async function mqNeed(t) {
    if (mqVals(t)) return true;
    try { await mqRows(t); return true; } catch (e) { msg(t.name + ': ' + e.message, false); return false; }
}
function mqPut(t, list, on) { const all = mqSel().sel[mqSrc()], x = all[t.id] = all[t.id] || {}; list.forEach(v => { if (!on) { delete x[v.k]; if (v.t) Object.keys(x).forEach(k => { if (mqNorm(x[k]) === mqNorm(v.t)) delete x[k]; }); } else if (!mqHas(x, v)) x[v.k] = v.t; }); if (!Object.keys(x).length) delete all[t.id]; SEL.dirty = true; }
async function mqDev(id, on) { const t = itemOf(id); if (!on) { delete mqSel().sel[mqSrc()][id]; SEL.dirty = true; } else if (await mqNeed(t)) mqPut(t, mqVals(t), true); mqDraw(); }
function mqGrp(id, g, on) { const t = itemOf(id); mqPut(t, mqVals(t).filter(v => mqGroup(v.k) === g), on); mqDraw(); }
function mqVal(id, k, on) { const t = itemOf(id); mqPut(t, mqVals(t).filter(v => v.k === k), on); mqDraw(); }
async function mqOpen(id) { MQO[id] = !MQO[id]; mqDraw(); if (MQO[id]) { if (!await mqNeed(itemOf(id))) MQO[id] = false; mqDraw(); } }
async function mqPickAll(g) { if (mqSrc() === 'shelly') msg('Frage die Geräte ab …', true); const l = mqItems().filter(t => mqSrc() === 'plugin' || !t.dev.sleepy || mqVals(t)), src = mqSrc(); for (const t of l) { if (src !== mqSrc()) return; await mqNeed(t); } if (src !== mqSrc()) return; l.forEach(t => { const v = mqVals(t); if (v) mqPut(t, v.filter(x => mqGroup(x.k) === g), true); }); mqDraw(); }
function mqNone() { mqSel().sel[mqSrc()] = {}; SEL.dirty = true; mqDraw(); }
function mqExtra() { const s = CFG.mq_subs || {}; if (s.v !== 2 || s.src !== mqSrc()) return 0; return Object.values((s.sel || {})[mqSrc() === 'plugin' ? 'shelly' : 'plugin'] || {}).reduce((n, x) => n + Object.keys(x).length, 0); }
// changed in the gateway meanwhile: take it into the working copy, own unsaved changes stay
function mqMerge(now) {
    const old = CFG.mq_subs || {}, flat = s => { const m = {}; ['plugin', 'shelly'].forEach(w => Object.entries((s.sel || {})[w] || {}).forEach(e => Object.entries(e[1] || {}).forEach(x => { m[JSON.stringify([w, e[0], x[0]])] = x[1]; }))); return m; };
    if (!now || Array.isArray(now) || JSON.stringify(now) === JSON.stringify(old)) return false;
    if (SEL && SEL.dirty) {
        const a = flat(old), b = flat(now);
        Object.keys(b).filter(k => !(k in a)).forEach(k => { const [w, d, v] = JSON.parse(k); (SEL.sel[w][d] = SEL.sel[w][d] || {})[v] = b[k]; });
        Object.keys(a).filter(k => !(k in b)).forEach(k => { const [w, d, v] = JSON.parse(k); if (SEL.sel[w][d]) { delete SEL.sel[w][d][v]; if (!Object.keys(SEL.sel[w][d]).length) delete SEL.sel[w][d]; } });
        if (now.mode !== old.mode && SEL.mode === old.mode) SEL.mode = now.mode;
    } else { SEL = null; if (now.src && now.src !== old.src) store('mqsrc', now.src); }
    CFG.mq_subs = now;
    return true;
}
setInterval(async () => {        // follow changes made in the gateway
    if (TAB !== 'loxone' || document.hidden || conn() !== 'mqtt' || !MQS || !$('mqset')) return;
    const s = await api('mqtt_stamp');            // starts no Python: only when a file changed
    if (!s.ok || (s.stamp === MQSTAMP && Date.now() - MQFULL < 300000)) return;      // in any case every 5 minutes
    const first = !MQSTAMP;
    MQSTAMP = s.stamp;
    if (first) { MQFULL = Date.now(); return; }
    MQFULL = Date.now();
    const r = await api('mqtt_subs');
    if (!r.ok || !$('mqset')) return;
    MQS = r;
    if (mqMerge(r.subs) && !($('mqset').contains(document.activeElement) && document.activeElement.type === 'search')) { $('mqset').innerHTML = mqSetup(); mqInd(); MROWS = {}; TSL = false; tplRedraw(); msg('Vom MQTT-Gateway übernommen', true); }
}, 15000);
async function mqSubsLoad(again, tell) {
    if (MQS && !again) return;
    const r = await api('mqtt_subs');
    if (!r.ok) { if (tell) msg(friendly(r.error), false); return; }
    MQS = r;
    mqMerge(r.subs);
    if (tell) msg(r.error || 'Abgeglichen', !r.error);
    if (TAB === 'loxone' && conn() === 'mqtt' && $('mqset')) { $('mqset').innerHTML = mqSetup(); mqInd(); drawLx(); }
}
async function mqSave(keep) {
    const c = await api('mqtt_subs');
    if (c.ok) { MQS = c; mqMerge(c.subs); }            // never undo what was changed in the gateway meanwhile
    const s = mqSel(), other = mqSrc() === 'plugin' ? 'shelly' : 'plugin';
    if ((CFG.mq_subs || {}).src !== mqSrc() || (CFG.mq_subs || {}).v !== 2) s.sel[other] = {};          // other source: instead, not in addition
    if (s.mode === 'pick' && !mqCount()) { msg('Bitte mindestens einen Wert anhaken.', false); return false; }
    if (!await saveCfg({general: {mq_subs: {mode: s.mode, src: mqSrc(), v: 2, sel: s.sel}}}, 'Speichere …')) return false;
    const r = await api('mqtt_subs_set', {__post: 1});
    if (!r.ok) { msg(friendly(r.error), false); return false; }
    MQS = r; SEL = null;
    if (r.subs && !Array.isArray(r.subs)) CFG.mq_subs = r.subs;
    if (r.error) msg(r.error, false); else msg(r.topics.length + ' Abonnement' + (r.topics.length === 1 ? '' : 's') + ' eingetragen', true);
    if (TAB === 'loxone') { if (keep) { if ($('mqset')) { $('mqset').innerHTML = mqSetup(); mqInd(); } drawLx(); } else renderLoxone(); }
    return true;
}
let MROWS = {};
async function mqRows(t, again) {
    if (MROWS[t.id] && !again) return MROWS[t.id];
    const r = await api('mqtt_rows', {dev: t.id});
    if (!r.ok) throw new Error(friendly(r.error));
    return MROWS[t.id] = r;
}
function mqNative(t) { return conn() === 'mqtt' && mqSrc() === 'shelly' && !!t.dev; }
function mqLabel(t, c) { const n = label(c.k.replace(/\/[^/]*$/, '/'), Object.keys(t.vals), t.names).replace(/ – $/, ''); return c.label ? n + ' ' + c.label : n + (c.off ? ' ein / aus' : ''); }
// the same list for every way: {title, check} and {label, on, off}; native topics are asked from the device
async function mqIn(t) {
    if (mqNative(t)) return (await mqRows(t)).rows.map(r => Object.assign({k: r.k, v: r.v, title: label(r.k, (MROWS[t.id].rows || []).map(x => x.k), t.names)}, natForm(r)));
    return valueRows(t).filter(r => r.type !== 'text').map(r => { const f = copyForms(t, r); return {k: r.k, v: r.v, title: r.label, udp: f.udp, http: f.http}; });
}
async function mqOut(t) {
    if (mqNative(t)) return (await mqRows(t)).cmds.map(c => ({label: mqLabel(t, c), on: 'publish ' + c.topic + ' ' + c.on, off: c.off ? 'publish ' + c.topic + ' ' + c.off : ''}));
    return commandRows(t).map(r => ({label: r.label, on: cmdText(t, r.on), off: cmdText(t, r.off)}));
}
function xa(s) { return '"' + esc(s).replace(/&#39;/g, "'") + '"'; }
function mqXmlIn(title, rows) {
    return ['<?xml version="1.0" encoding="utf-8"?>', '<VirtualInUdp Title=' + xa(title) + ' Comment="LoxBerry Shelly Manager" Address="" Port="11883">'].concat(rows.map(r => '\t<VirtualInUdpCmd Title=' + xa(r.title) + ' Comment="" Address="" Check=' + xa(r.check) + ' Signed="true" Analog="true" SourceValLow="0" DestValLow="0" SourceValHigh="100" DestValHigh="100" DefVal="0" MinVal="-2147483648" MaxVal="2147483647"/>'), ['</VirtualInUdp>', '']).join('\r\n');
}
function mqXmlOut(title, addr, rows) {
    return ['<?xml version="1.0" encoding="utf-8"?>', '<VirtualOut Title=' + xa(title) + ' Comment="LoxBerry Shelly Manager" Address=' + xa(addr) + ' CmdInit="" CloseAfterSend="true" CmdSep="">'].concat(rows.map(r => '\t<VirtualOutCmd Title=' + xa(r.title) + ' Comment="" CmdOnMethod="GET" CmdOn=' + xa(r.on) + ' CmdOnHTTP="" CmdOnPost="" CmdOffMethod="GET" CmdOff=' + xa(r.off) + ' CmdOffHTTP="" CmdOffPost="" Analog="' + (r.on.includes('<v>') ? 'true' : 'false') + '" Repeat="0" RepeatRate="0"/>'), ['</VirtualOut>', '']).join('\r\n');
}
// signature of what a template contains: after a change of subscriptions, topics, port or address the loaded one is out of date
function tsKey(t, dir) { return 'ts_' + dir + '_' + (conn() === 'mqtt' ? 'm_' + mqSrc() + '_' + gwWay() : 'd') + '_' + t.id; }
function tsNow(t, dir) {
    let l = null;
    if (conn() === 'mqtt') {
        const r = mqNative(t) ? MROWS[t.id] : null;
        if (mqNative(t)) l = !r ? null : dir === 'in' ? r.rows.filter(x => subOk(t, x.k)).map(x => gwWay() === 'http' ? x.topic : x.check) : r.cmds.map(x => x.topic + ' ' + x.on + ' ' + x.off);
        else l = dir === 'in' ? valueRows(t).filter(x => x.type !== 'text' && subOk(t, x.k)).map(x => copyForms(t, x).topic) : commandRows(t).map(x => cmdText(t, x.on) + cmdText(t, x.off));
    } else if (dir === 'out') l = natOut(t) ? [devAddr(t)].concat(natRowsOut(t).map(x => x.on + x.off)) : null;
    else { const x = UDPL && t.dev && UDPL.devices[t.id]; l = x && x.dst ? [dstSplit(x.dst)[1]] : null; }
    if (!l) return null;
    let h = 5381;
    for (const ch of l.join('\n')) h = (h * 33 ^ ch.codePointAt(0)) >>> 0;
    return String(h);
}
function tsMark(t, dir) { const s = tsNow(t, dir); if (s !== null) store(tsKey(t, dir), s); }
function tsStale(t, dir) { const o = store(tsKey(t, dir)), s = o ? tsNow(t, dir) : null; return !!o && s !== null && o !== s; }
function tsChip(t) { const x = [['in', gwWay() === 'http' && conn() === 'mqtt' ? 'Namen' : 'Eingänge'], ['out', 'Ausgänge']].filter(d => tsStale(t, d[0])).map(d => d[1]); return x.length ? '<small><span class="chip warn">⚠ ' + x.join(' und ') + ' geändert – Vorlage neu laden</span></small>' : ''; }
// topics of the Shellys themselves must be asked before a change can be seen
async function tsLoad() {
    if (conn() !== 'mqtt' || mqSrc() !== 'shelly') return;
    let n = 0;
    for (const t of allItems().filter(x => x.dev && !x.dev.sleepy && !MROWS[x.id] && (store(tsKey(x, 'in')) || store(tsKey(x, 'out'))))) { try { await mqRows(t); n++; } catch (e) { /* not reachable */ } }
    if (n) tplRedraw();
}
function tplRedraw() { if (TAB === 'loxone' && LX.what === 'tpl' && $('lxb') && !$('lxb').querySelector('.tp') && !$('lxb').contains(document.activeElement)) drawLx(); }
async function tplMq(dir, ids) {
    const list = allItems().filter(t => (ids === 'all' || t.id === ids) && (mqSrc() === 'plugin' || t.dev)).map(plainItem), rows = [], bad = [];
    msg('Erstelle die Vorlage …', true);
    for (const t of list) {
        try {
            if (mqNative(t)) await mqRows(t, true);            // the topic may have been changed in the Shelly
            if (dir === 'in') (await mqIn(t)).filter(r => subOk(t, r.k)).forEach(r => rows.push({title: t.name + ' ' + r.title, check: r.udp}));
            else (await mqOut(t)).forEach(r => rows.push({title: t.name + ' ' + r.label, on: r.on, off: r.off}));
        } catch (e) { bad.push(t.name); }
    }
    if (!rows.length) { msg(bad.length ? 'Nicht erreichbar: ' + bad.join(', ') : dir === 'in' ? 'Keine abonnierten Werte vorhanden.' : 'Nichts zum Schalten vorhanden.', false); return; }
    const one = ids === 'all' ? 'Shelly MQTT' : 'Shelly ' + list[0].name + ' MQTT', file = (dir === 'in' ? 'VIU' : 'VO') + '_Shelly_MQTT_' + (ids === 'all' ? 'alle' : slug(ids)) + '.xml';
    saveBlob(new Blob([dir === 'in' ? mqXmlIn(one, rows) : mqXmlOut(one, gwAddr(), rows)], {type: 'application/xml'}), file);
    list.filter(t => !bad.includes(t.name)).forEach(t => tsMark(itemOf(t.id), dir));
    if (bad.length) msg('Vorlage erstellt, nicht erreichbar: ' + bad.join(', '), false);
    tplRedraw();
}
async function tplMqNames(id) { try { if (mqNative(itemOf(id))) await mqRows(itemOf(id), true); const l = (await mqIn(plainItem(itemOf(id)))).filter(r => subOk(itemOf(id), r.k)).map(r => r.http).filter(x => x); if (l.length) { copyMsg(l.join('\n')); tsMark(itemOf(id), 'in'); document.activeElement && document.activeElement.blur(); tplRedraw(); } else msg('Von diesem Gerät ist nichts abonniert.', false); } catch (e) { msg(e.message, false); } }
function mqTplHtml() {
    const names = gwWay() === 'http', nat = mqSrc() === 'shelly';
    const row = t => {
        const can = !nat || t.dev, outs = nat ? t.dev && directRows(Object.assign({}, t)).length : commandRows(t).length;
        return fItem(t, '<div class="line row"><div class="t" style="min-width:170px">' + esc(t.name) + (assignText(t) ? '<small>' + assignText(t) + '</small>' : '') + '<small>' + esc(t.kind) + (can ? ' · ' + subInfo(t).txt : ' · nur über die Topics des Plugins') + '</small>' + tsChip(t) + '</div>' +
            lxActs([can ? names ? '' : dirBtn('in', '⬇ Eingänge', 'tplMq("in",' + Q(t.id) + ')') : '', can && outs ? dirBtn('out', '⬇ Ausgänge', 'tplMq("out",' + Q(t.id) + ')') : '', can && outs ? btn('🧪 Testen', 'tpOpen(' + Q(t.id) + ',this)', 'sm') : '', btn('➕ Einzeln', 'lxSingle(' + Q(t.id) + ')', 'sm')]) + '</div>');
    };
    // with "Auswahl" the blue part (inputs, subscriptions) is shown in step 1 at the ticked values
    const picked = mqSel().mode === 'pick';
    return dirLegend(picked ? '' : names ? 'virtuelle Eingänge mit festem Namen' : 'Werte über UDP 11883', 'Adresse im virtuellen Ausgang: <code>' + esc(gwAddr()) + '</code> ' + cp(gwAddr())) + allItems().map(row).join('') + '<div class="row" style="margin-top:14px">' + (names ? '' : dirBtn('in', '⬇ Alle Eingänge', 'tplMq("in","all")').replace(' sm ', ' ')) + dirBtn('out', '⬇ Alle Ausgänge', 'tplMq("out","all")').replace(' sm ', ' ') + '<span class="mut fhint" style="display:none">enthält alle Geräte, auch ausgeblendete</span></div>' +
        '<p class="mut" style="margin-top:10px">' + (names ? 'Bei HTTP legt man virtuelle Eingänge mit genau diesen Namen an, dafür gibt es keine Vorlage. ' : 'Eingänge: UDP-Port 11883 am Miniserver. ') + ((CFG.mq_subs || {}).mode === 'pick' ? 'Sie enthalten nur die abonnierten Werte. ' : '') + 'Ausgänge enthalten Ein- und Ausschalten und gehen an das MQTT-Gateway (UDP ' + gwUdp() + ').' + ' Importieren: <b>Virtuelle Eingänge bzw. Ausgänge → Vordefinierte Geräte → Vorlage importieren</b>.</p>';
}
/* ---- test: send a command now */
// st: ok = the device did it, warn = accepted but not proven, bad = failed, wait = on its way
const TST = {ok: ['ok', '✓ Ausgeführt'], info: ['ok', '✓ Antwort erhalten'], warn: ['warn', 'Angenommen'], bad: ['bad', '✕ Nicht ausgeführt'], wait: ['', '⏳ Sende …']};
function tchip(st) { return '<span class="chip ' + TST[st][0] + '">' + TST[st][1] + '</span>'; }
// cmd: the text for Loxone (what the copy button gives)
function tnew(what, el, cmd) {
    const row = el && el.closest('.line'), l = {st: 'wait', what: what, cmd: cmd || what, text: 'Warte auf die Rückmeldung …', ts: Date.now() / 1000, box: null};
    if (row) { l.box = row.nextElementSibling && row.nextElementSibling.classList.contains('fb') ? row.nextElementSibling : row.insertAdjacentElement('afterend', Object.assign(document.createElement('div'), {className: 'fb'})); l.box.setAttribute('role', 'status'); }
    tshow(l);
    return l;
}
function tshow(l) {
    if (!l.box) return;
    l.box.innerHTML = '<div class="row">' + tchip(l.st) + '<span style="flex:1;min-width:180px">' + esc(l.text) + '</span></div>' +
        '<div class="fbl"><span>Befehl</span><code>' + esc(l.what) + '</code>' + btn('Kopieren', 'copyMsg(' + Q(l.what) + ',this)', 'sm') + (l.cmd !== l.what && !/^https?:/.test(l.cmd) ? btn('Für Loxone', 'copyMsg(' + Q(l.cmd) + ',this)', 'sm') : '') + '</div>' +
        (l.st === 'wait' ? '' : '<div class="fbl"><span>Antwort</span><code>' + esc(l.answer || (l.st === 'bad' ? 'keine' : 'ohne Inhalt')) + '</code>' + (l.answer ? btn('Kopieren', 'copyMsg(' + Q(l.answer) + ',this)', 'sm') : '') + '</div>' + (l.note ? '<small>' + esc(l.note) + '</small>' : ''));
}
function tset(l, st, text, answer) {
    l.st = st; l.text = text; l.answer = answer || ''; l.ts = Date.now() / 1000;
    tshow(l);
    msg((st === 'ok' ? '✓ ' : st === 'warn' ? 'Angenommen, nicht bestätigt: ' : '') + text, st !== 'bad');
}
// what the device itself reported before and after the command
function fbItems(v) {
    const t = itemOf(v.dev), keys = t ? Object.keys(t.vals) : [], txt = x => { const e = document.createElement('div'); e.innerHTML = x; return e.textContent; };
    const val = (k, x) => x === undefined || x === null ? '?' : typeof x === 'boolean' ? /output$|value$/.test(k) ? x ? 'EIN' : 'AUS' : txt(boolText(k.split('/').pop(), x)) : typeof x === 'string' ? word(x) : txt(withUnit(k.replace(/^blutrv\/\d+\//, ''), x));
    return (v.items || []).map(i => ({name: txt(label(i.k.replace(/^blutrv\/\d+\//, ''), keys, t ? t.names : {})).replace(/ – Ein\/Aus$/, ''), now: val(i.k, i.now), before: val(i.k, i.before), same: i.before === i.now, raw: i.now}));
}
function feedback(v) {
    const t = itemOf(v.dev);
    return (t ? t.name + ': ' : 'Gerät: ') + (fbItems(v).map(i => i.name + (i.same ? ' ist ' : ' ist jetzt ') + i.now + (i.same ? '' : ' (vorher ' + i.before + ')')).join(', ') || 'kein Zustand gemeldet');
}
// only asks, changes nothing
function tpReads(c) { return /\.(Get|List|Check|Detect|Scan)[A-Za-z]*/.test(c) ? !/BluTrv\.Call/.test(c) : /^https?:/.test(c) && !/[?&](turn|go|pos|update|reset_totals|target_t|boost_minutes|timer)=|\/(reboot|calibrate|self_test|mute|unmute|rpc\/)/.test(c); }
function judge(l, v, answer, sent) {
    // the answer is the state AFTER the command, read from the device; its own text (e.g. {"was_on":true}) describes the state before
    const now = fbItems(v).filter(i => i.raw !== undefined && i.raw !== null).map(i => i.name + ' = ' + i.now + (typeof i.raw === 'boolean' ? ' (' + (i.raw ? 1 : 0) + ')' : '')).join('\n'), was = /"was_on"\s*:/.test(answer || '');
    if (now) {
        const mq = /^publish /.test(l.what) && answer && !was;          // what the device sent by MQTT after the command
        l.note = expert() && answer && !mq ? 'Rohtext des Geräts' + (was ? ' („was_on“ = Zustand vor dem Befehl)' : '') + ': ' + answer : '';
        answer = now + (mq ? '\n' + answer : '');
    } else if (was) { l.note = expert() ? 'Rohtext („was_on“ = Zustand vor dem Befehl): ' + answer : ''; answer = 'Befehl angenommen'; }
    const why = v.why ? ' ' + v.why + '.' : '';
    if (v.state === 'ok') tset(l, 'ok', feedback(v) + (v.secs ? ', nach ' + String(v.secs).replace('.', ',') + ' s' : ''), answer);
    else if (v.state === 'same') tset(l, 'warn', feedback(v) + ' – war schon so. Zum sicheren Prüfen zuerst den Gegenbefehl senden.', answer);
    else if (v.state === 'reported') tset(l, 'warn', sent + ', aber kein Wert hat sich geändert.' + why, answer);
    else if (v.state === 'no') tset(l, 'bad', (v.items && v.items.length ? feedback(v) + ' – der gewünschte Zustand wurde nicht erreicht.' : 'Nicht bestätigt.') + why, answer);
    else if (answer && tpReads(l.what)) tset(l, 'info', 'Das Gerät hat geantwortet.', answer);
    else tset(l, 'warn', sent + '.' + why, answer);
    setTimeout(refreshState, 3000);
}
function askValue(text) { if (!text.includes('<v>')) return text; const v = prompt('Welcher Wert soll gesendet werden?', '50'); return v === null || !/^-?\d+([.,]\d+)?$/.test(v.trim()) ? (v !== null && msg('Bitte eine Zahl eingeben.', false), '') : text.split('<v>').join(v.trim().replace(',', '.')); }
async function testHttp(url, el, cmd) {
    url = askValue(url);
    if (!url) return;
    const l = tnew(url.replace(/\/\/([^/@:]*):[^/@]*@/, '//$1:•••@'), el, cmd), r = await api('action_test', {}, {url: url, verify: true});
    if (!r.ok) return tset(l, 'bad', friendly(r.error));
    if (!r.good) return tset(l, 'bad', r.code === 401 ? 'Anmeldung nötig – Passwort fehlt oder ist falsch (401)' : r.text + ' (' + r.code + ')', r.body);
    if (r.verify) return judge(l, r.verify, r.body, 'Der Shelly hat den Befehl angenommen (' + r.code + ')');
    tset(l, /^Wert /.test(r.body) ? 'ok' : 'warn', /^Wert /.test(r.body) ? 'Der Miniserver bestätigt den Befehl (200)' : 'Die Gegenstelle hat geantwortet (' + r.code + '). Sie ist keines deiner Geräte, deshalb ist nur die Antwort prüfbar.', r.body);
}
async function testMqtt(topic, payload, el) {
    const v = askValue(payload);
    if (v === '' && payload !== '') return;
    const own = el && el.closest('[data-dev]'), l = tnew('publish ' + topic + ' ' + v, el, 'publish ' + topic + ' ' + payload), r = await api('mqtt_test', {}, {topic: topic, payload: v, dev: own ? own.dataset.dev : el && TAB === 'loxone' ? LX.dev : ''});
    if (!r.ok) return tset(l, 'bad', friendly(r.error));
    const sent = r.delivered ? 'Der Broker hat die Nachricht zugestellt' : 'An den Broker gesendet (Zustellung nicht bestätigt)';
    const ans = (r.replies || []).map(x => x[0] + ' = ' + x[1]).join('\n') || (r.delivered && !tpReads('publish ' + v) ? 'Broker: zugestellt' : '');
    r.verify ? judge(l, r.verify, ans, sent) : tset(l, 'warn', sent, ans);
}
function testCmd(text, addr, el) {       // the same text that is copied into Loxone
    const m = text.match(/^(?:publish|retain) (\S+) ?([\s\S]*)$/);
    return m ? testMqtt(m[1], m[2], el) : testHttp(addr + text, el, text);
}
/* test panel of one device: its commands, the sent command and the answer */
let TPN = 0;
async function tpOpen(id, el) {
    const line = el.closest('.line'), next = line.nextElementSibling;
    if (next && next.classList.contains('tp')) { next.remove(); return; }
    const t = itemOf(id), p = Object.assign(document.createElement('div'), {className: 'tp'});
    p.dataset.dev = id;
    line.insertAdjacentElement('afterend', p);
    p.innerHTML = '<p class="mut">Frage das Gerät ab …</p>';
    let rows = [], err = '';
    try { rows = conn() === 'mqtt' ? await mqOut(t) : outRows(t).map(r => ({label: r.label, on: outText(t, r.on), off: outText(t, r.off)})); } catch (x) { err = x.message; }
    if (!p.isConnected) return;
    p.innerHTML = (err ? '<p class="err">' + esc(err) + '</p>' : rows.length ? cmdLines(rows, outAddr(t)) : '<p class="mut">Keine fertigen Befehle für dieses Gerät.</p>') + tpOwn(t);
}
/* possible commands of a device, after the documentation of the manufacturer (shelly-api-docs.shelly.cloud, gen1/ and gen2/ComponentsAndServices);
   Gen2+ is asked for the methods it really has (Shelly.ListMethods) */
const MET = {}, TPC = {};
const TPGRP = {switch: 'Schalter', light: 'Licht', rgb: 'Farblicht RGB', rgbw: 'Farblicht RGBW', cct: 'Licht (Farbtemperatur)', rgbcct: 'Farblicht RGBCCT', cover: 'Rollladen', input: 'Eingang', smoke: 'Rauchmelder', flood: 'Wassermelder', temperature: 'Temperatur', humidity: 'Luftfeuchte', voltmeter: 'Spannung', illuminance: 'Helligkeit', devicepower: 'Batterie', em: 'Stromzähler', em1: 'Stromzähler', pm1: 'Leistungsmesser', presence: 'Anwesenheit', thermostat: 'Thermostat', boolean: 'Virtuell Ja/Nein', number: 'Virtuelle Zahl', enum: 'Virtuelle Auswahl', text: 'Virtueller Text'};
const TPNAME = {switch: 'Switch', light: 'Light', rgb: 'RGB', rgbw: 'RGBW', cct: 'CCT', rgbcct: 'RGBCCT', cover: 'Cover', input: 'Input', smoke: 'Smoke', flood: 'Flood', temperature: 'Temperature', humidity: 'Humidity', voltmeter: 'Voltmeter', illuminance: 'Illuminance', devicepower: 'DevicePower', em: 'EM', em1: 'EM1', pm1: 'PM1', presence: 'Presence', thermostat: 'Thermostat', boolean: 'Boolean', number: 'Number', enum: 'Enum', text: 'Text'};
function tpComps(t) {
    const out = [...new Set(Object.keys(t.vals).map(k => (k.match(/^([a-z0-9]+)\/(\d+)\//) || []).slice(1, 3).join('/')).filter(x => x && TPNAME[x.split('/')[0]]))];
    (t.inputs || []).forEach(i => { if (!out.includes('input/' + i)) out.push('input/' + i); });
    return out.map(x => x.split('/')).sort((a, b) => Object.keys(TPNAME).indexOf(a[0]) - Object.keys(TPNAME).indexOf(b[0]) || a[1] - b[1]);
}
// [group, text, method, parameters]
function tpRpc(t) {
    const out = [], comps = tpComps(t), many = c => comps.filter(x => x[0] === c).length > 1;
    for (const [c, n] of comps) {
        const id = +n, N = TPNAME[c], own = t.names[c + '/' + n], g = (own || TPGRP[c] + (many(c) ? ' ' + (id < 100 ? id + 1 : id) : '')), add = (l, m, p) => out.push([g, l, N + '.' + m, Object.assign({id: id}, p || {})]);
        if (['switch', 'light', 'rgb', 'rgbw', 'cct', 'rgbcct'].includes(c)) {
            add('Einschalten', 'Set', {on: true}); add('Ausschalten', 'Set', {on: false}); add('Umschalten', 'Toggle');
            add('Einschalten für 60 Sekunden', 'Set', {on: true, toggle_after: 60}); add('Ausschalten für 60 Sekunden', 'Set', {on: false, toggle_after: 60});
        }
        if (['light', 'rgb', 'rgbw', 'cct', 'rgbcct'].includes(c)) {
            add('Helligkeit einstellen (%)', 'Set', {on: true, brightness: '<v>'}); add('Helligkeit sanft einstellen (5 s)', 'Set', {on: true, brightness: '<v>', transition_duration: 5}); add('Helligkeit +10 %', 'Set', {offset: 10}); add('Helligkeit −10 %', 'Set', {offset: -10});
            add('Heller dimmen', 'DimUp'); add('Dunkler dimmen', 'DimDown'); add('Dimmen anhalten', 'DimStop');
        }
        if (['rgb', 'rgbw', 'rgbcct'].includes(c)) { add('Farbe Rot', 'Set', {on: true, rgb: [255, 0, 0]}); add('Farbe Grün', 'Set', {on: true, rgb: [0, 255, 0]}); add('Farbe Blau', 'Set', {on: true, rgb: [0, 0, 255]}); }
        if (c === 'rgbw') add('Weiß einstellen (0–255)', 'Set', {on: true, white: '<v>'});
        if (c === 'cct' || c === 'rgbcct') add('Farbtemperatur (Kelvin)', 'Set', {on: true, ct: '<v>'});
        if (c === 'light') add('Kalibrieren', 'Calibrate');
        if (c === 'cover') { add('Öffnen', 'Open'); add('Schließen', 'Close'); add('Anhalten', 'Stop'); add('Auf Position fahren (100 = offen)', 'GoToPosition', {pos: '<v>'}); add('5 Sekunden öffnen', 'Open', {duration: 5}); add('5 Sekunden schließen', 'Close', {duration: 5}); add('Kalibrieren', 'Calibrate'); }
        if (c === 'input') ['single_push', 'double_push', 'long_push'].forEach((e, i) => add('Tastendruck auslösen: ' + ['kurz', 'doppelt', 'lang'][i], 'Trigger', {event_type: e}));
        if (c === 'smoke') add('Alarm stumm schalten', 'Mute');
        if (c === 'thermostat') add('Solltemperatur (°C)', 'SetConfig', {config: {target_C: '<v>'}});
        if (c === 'boolean') { add('Ein', 'Set', {value: true}); add('Aus', 'Set', {value: false}); }
        if (c === 'number') add('Wert setzen', 'Set', {value: '<v>'});
        if (c === 'text' || c === 'enum') add('Wert setzen', 'Set', {value: 'abc'});
        if (['switch', 'light', 'cover', 'input', 'pm1'].includes(c)) add('Zähler zurücksetzen', 'ResetCounters');
        add('Zustand abfragen', 'GetStatus'); add('Einstellungen abfragen', 'GetConfig');
        if (c === 'em' || c === 'em1') out.push([g, 'Zählerstände abfragen', N + 'Data.GetStatus', {id: id}], [g, 'Zählerstände zurücksetzen', N + 'Data.ResetCounters', {id: id}]);
    }
    const all = (l, m, p) => out.push(['Gerät', l, m, p || {}]);
    all('Gesamten Zustand abfragen', 'Shelly.GetStatus'); all('Geräteinfo', 'Shelly.GetDeviceInfo'); all('Einstellungen abfragen', 'Shelly.GetConfig'); all('Alle Methoden auflisten', 'Shelly.ListMethods'); all('Bluetooth- und virtuelle Komponenten', 'Shelly.GetComponents', {dynamic_only: true}); all('Profile abfragen', 'Shelly.ListProfiles');
    all('Nach Updates suchen', 'Shelly.CheckForUpdate'); all('Update installieren', 'Shelly.Update', {stage: 'stable'}); all('Neu starten', 'Shelly.Reboot');
    all('WLAN-Zustand', 'WiFi.GetStatus'); all('WLANs suchen', 'WiFi.Scan'); all('MQTT-Zustand', 'Mqtt.GetStatus'); all('MQTT-Einstellungen', 'Mqtt.GetConfig'); all('Cloud-Zustand', 'Cloud.GetStatus'); all('Bluetooth-Zustand', 'BLE.GetStatus'); all('Actions auflisten', 'Webhook.List'); all('Zeitpläne auflisten', 'Schedule.List'); all('Skripte auflisten', 'Script.List');
    return out;
}
function tpTrv(id) {
    const call = (m, p) => ({id: id, method: 'TRV.' + m, params: Object.assign({id: 0}, p || {})}), g = 'Thermostat';
    return [[g, 'Solltemperatur (°C)', 'BluTrv.Call', call('SetTarget', {target_C: '<v>'})], [g, 'Boost 5 Minuten', 'BluTrv.Call', call('SetBoost', {duration: 300})], [g, 'Boost beenden', 'BluTrv.Call', call('ClearBoost')], [g, 'Ventil einstellen (%)', 'BluTrv.Call', call('SetPosition', {pos: '<v>'})],
        [g, 'Zustand abfragen', 'BluTrv.GetStatus', {id: id}], [g, 'Zustand direkt vom Thermostat', 'BluTrv.GetRemoteStatus', {id: id}], [g, 'Einstellungen direkt vom Thermostat', 'BluTrv.GetRemoteConfig', {id: id}], [g, 'Geräteinfo', 'BluTrv.GetRemoteDeviceInfo', {id: id}], [g, 'Nach Updates suchen', 'BluTrv.CheckForUpdates', {id: id}]];
}
// Gen1: [group, text, path, MQTT topic, MQTT value]
function tpGen1(t) {
    const out = [], model = (t.st || {}).model || t.dev.model || '', comps = tpComps(t), many = c => comps.filter(x => x[0] === c).length > 1;
    for (const [c, n] of comps) {
        const g = t.names[c + '/' + n] || TPGRP[c] + (many(c) ? ' ' + (+n + 1) : ''), add = (l, p, tp, v) => out.push([g, l, p, tp || '', v || '']);
        if (['switch', 'light', 'rgbw'].includes(c)) {
            const base = c === 'switch' ? 'relay' : model === 'SHRGBW2' ? (c === 'light' ? 'white' : 'color') : 'light', mb = c === 'switch' ? 'relay' : base === 'light' && /^SH(CB|BLB|CL)/.test(model) ? 'color' : base, p = '/' + base + '/' + n, q = mb + '/' + n;
            add('Einschalten', p + '?turn=on', q + '/command', 'on'); add('Ausschalten', p + '?turn=off', q + '/command', 'off'); add('Umschalten', p + '?turn=toggle', q + '/command', 'toggle');
            add('Einschalten für 60 Sekunden', p + '?turn=on&timer=60'); add('Ausschalten für 60 Sekunden', p + '?turn=off&timer=60');
            if (c !== 'switch') {
                const col = base === 'color' || (t.vals['light/' + n + '/mode'] === 'color'), key = col ? 'gain' : 'brightness';
                add('Helligkeit einstellen (%)', p + '?turn=on&' + key + '=<v>', q + '/set', '{"turn":"on","' + key + '":<v>}');
                if (base === 'color' || /^SH(CB|BLB|CL)/.test(model)) [['Rot', 255, 0, 0], ['Grün', 0, 255, 0], ['Blau', 0, 0, 255]].forEach(x => add('Farbe ' + x[0], p + '?turn=on&red=' + x[1] + '&green=' + x[2] + '&blue=' + x[3], q + '/set', '{"turn":"on","red":' + x[1] + ',"green":' + x[2] + ',"blue":' + x[3] + '}'));
                if (t.vals['light/' + n + '/ct'] !== undefined) add('Farbtemperatur (Kelvin)', p + '?turn=on&temp=<v>', q + '/set', '{"turn":"on","temp":<v>}');
            }
            add('Zustand abfragen', p); add('Einstellungen abfragen', '/settings' + p);
        }
        if (c === 'cover') { const p = '/roller/' + n, q = 'roller/' + n + '/command'; add('Öffnen', p + '?go=open', q, 'open'); add('Schließen', p + '?go=close', q, 'close'); add('Anhalten', p + '?go=stop', q, 'stop'); add('Auf Position fahren (100 = offen)', p + '?go=to_pos&roller_pos=<v>', q + '/pos', '<v>'); add('5 Sekunden öffnen', p + '?go=open&duration=5'); add('Kalibrieren', p + '/calibrate', q, 'rc'); add('Zustand abfragen', p); }
        if (c === 'em1') { add('Zustand abfragen', '/emeter/' + n); add('Zähler zurücksetzen', '/emeter/' + n + '?reset_totals=1', 'emeter/' + n + '/command', 'reset_totals'); }
        if (c === 'thermostat') { add('Solltemperatur (°C)', '/settings/thermostats/' + n + '?target_t_enabled=1&target_t=<v>'); add('Boost 5 Minuten', '/settings/thermostats/' + n + '?boost_minutes=5'); add('Ventil einstellen (%)', '/thermostats/' + n + '?pos=<v>'); add('Zustand abfragen', '/thermostats/' + n); }
    }
    if (model === 'SHGS-1') [['Selbsttest', 'self_test'], ['Alarm stumm schalten', 'mute'], ['Stummschaltung aufheben', 'unmute']].forEach(x => out.push(['Gasmelder', x[0], '/' + x[1], 'sensor/' + (x[1] === 'self_test' ? 'start_self_test' : x[1]), x[1] === 'self_test' ? 'start' : x[1]]));
    const all = (l, p, tp, v) => out.push(['Gerät', l, p, tp || '', v || '']);
    all('Gesamten Zustand abfragen', '/status'); all('Geräteinfo', '/shelly', 'command', 'announce'); all('Alle Werte neu senden (MQTT)', '', 'command', 'update'); all('Einstellungen abfragen', '/settings'); all('Nach Updates suchen', '/ota/check'); all('Update-Zustand', '/ota'); all('Update installieren', '/ota?update=1', 'command', 'update_fw'); all('Actions auflisten', '/settings/actions'); all('WLANs suchen', '/wifiscan'); all('Neu starten', '/reboot');
    return out;
}
// commands over the topics of the plugin: [group, text, action, value]
function tpPlugin(t) {
    if (t.grp === 'Zigbee') return commandRows(t).flatMap(r => { const c = x => { const [a, v] = x.split(' '); return [t.name, '', a, v || '1']; }; return r.off ? [[t.name, r.label.replace(/ ein \/ aus$/, '').trim() + ': ein'].concat(c(r.on).slice(2)), [t.name, r.label.replace(/ ein \/ aus$/, '').trim() + ': aus'].concat(c(r.off).slice(2))] : [[t.name, r.label].concat(c(r.on).slice(2))]; });
    const out = [], trv = !!t.trv, comps = trv ? [['thermostat', '0']] : tpComps(t), many = c => comps.filter(x => x[0] === c).length > 1;
    for (const [c, n] of comps) {
        const g = t.names[c + '/' + n] || TPGRP[c] + (many(c) ? ' ' + (+n < 100 ? +n + 1 : n) : ''), add = (l, a, v) => out.push([g, l, c + '/' + n + (a ? '/' + a : ''), v || '1']);
        if (['switch', 'light', 'rgb', 'rgbw', 'cct', 'rgbcct'].includes(c)) { add('Einschalten', 'on'); add('Ausschalten', 'off'); add('Umschalten', 'toggle'); add('Einschalten für 60 Sekunden', '', '1;60'); if (c !== 'switch') add('Helligkeit einstellen (%)', 'brightness', '<v>'); if (/^rgb/.test(c)) { add('Farbe Rot', 'color', '255,0,0'); add('Loxone-Farbe', 'loxcolor', '<v>'); } if (/cct$/.test(c)) add('Farbtemperatur (Kelvin)', 'ct', '<v>'); }
        if (c === 'cover') { add('Öffnen', 'open'); add('Schließen', 'close'); add('Anhalten', 'stop'); add('Position (100 = offen)', 'position', '<v>'); add('Position (0 = offen, Loxone)', 'loxposition', '<v>'); add('Kalibrieren', 'calibrate'); }
        if (c === 'thermostat') { add('Solltemperatur (°C)', 'target', '<v>'); add('Boost (Minuten)', 'boost', '<v>'); add('Ventil einstellen (%)', 'valve', '<v>'); add('Externe Temperatur (°C)', 'ext_temp', '<v>'); }
        if (c === 'boolean') { add('Ein', '', '1'); add('Aus', '', '0'); }
        if (c === 'number') add('Wert setzen', '', '<v>');
    }
    if (!trv && t.dev) [['Neu starten', 'reboot'], ['Nach Updates suchen', 'check'], ['Update installieren', 'update']].forEach(x => out.push(['Gerät', x[0], x[1], '1']));
    return out;
}
const TPWARN = /Reboot|FactoryReset|Shelly\.Update|Reset(Counters|WiFiConfig|_?totals)|reset_(totals|data)|Calibrate|Delete|SetAuth|SetProfile|Put(User|TLS|HTTP)|UpdateFirmware|\/ota\?update|update_fw|\/reboot\b|\/calibrate|\/update\b|\brc$/i;
// [{g, l, c: text for the fields}]
function tpList(t) {
    const http = conn() !== 'mqtt', d = outDev(t), J = p => JSON.stringify(p).replace(/"<v>"/g, '<v>'), met = d && MET[d.id], has = m => !met || met.includes(m.toLowerCase());
    if (!http && !mqNative(t)) { const pre = (CFG.topic || 'shelly') + '/cmd/' + (t.tid || t.id) + '/'; return tpPlugin(t).map(x => ({g: x[0], l: x[1], c: 'publish ' + pre + x[2] + ' ' + x[3]})); }
    const pre = http ? '' : ((MROWS[t.id] || {}).prefix || '');
    if (t.dev && t.gen < 2) return tpGen1(t).filter(x => http ? x[2] : x[3] && pre).map(x => ({g: x[0], l: x[1], c: http ? x[2] : 'publish ' + pre + '/' + x[3] + ' ' + x[4]}));
    const rows = t.dev ? tpRpc(t) : t.trv && d ? tpTrv(d.trvId * 1) : [];
    const enc = v => typeof v === 'object' ? encodeURIComponent(J(v)).replace(/%3Cv%3E/g, '<v>').replace(/%2C/g, ',').replace(/%3A/g, ':') : typeof v === 'string' && v !== '<v>' ? encodeURIComponent('"' + v + '"') : v;
    const out = rows.filter(x => has(x[2])).map(x => ({g: x[0], l: x[1], c: http ? '/rpc/' + x[2] + (Object.keys(x[3]).length ? '?' + Object.entries(x[3]).map(e => e[0] + '=' + enc(e[1])).join('&') : '') : 'publish ' + pre + '/rpc ' + J({id: 1, src: 'loxone', method: x[2], params: x[3]})}));
    if (!http && t.dev && pre) tpComps(t).filter(x => ['switch', 'cover', 'light'].includes(x[0])).forEach(x => { const g = 'Kurzbefehle (MQTT)', nm = label(x.join('/') + '/', Object.keys(t.vals), t.names).replace(/ – $/, ''), tp = 'publish ' + pre + '/command/' + x.join(':') + ' '; (x[0] === 'cover' ? [['öffnen', 'open'], ['schließen', 'close'], ['anhalten', 'stop'], ['Position (100 = offen)', 'pos,<v>']] : [['ein', 'on'], ['aus', 'off'], ['umschalten', 'toggle'], ['ein für 60 Sekunden', 'on,60']].slice(0, x[0] === 'light' ? 3 : 4)).concat([['Zustand senden', 'status_update']]).forEach(y => out.push({g: g, l: nm + ': ' + y[0], c: tp + y[1]})); });
    return out;
}
function tpSelect(n, t) {
    const l = TPC[n] = tpList(t), groups = [...new Set(l.map(x => x.g))];
    return '<option value="">Befehl aus der Shelly-Doku wählen (' + l.length + ') …</option>' + groups.map(g => '<optgroup label="' + esc(g) + '">' + l.map((x, i) => x.g === g ? '<option value="' + i + '">' + (TPWARN.test(x.c) ? '⚠ ' : '') + esc(x.l) + '</option>' : '').join('') + '</optgroup>').join('');
}
async function tpMethods(n, id) {       // only what this device really knows
    const t = itemOf(id), d = t && outDev(t);
    if (!d || !(t.trv || t.gen >= 2) || d.sleepy || (conn() === 'mqtt' && !mqNative(t)) || MET[d.id]) return;
    const r = await api('raw', {dev: d.id, type: 'methods'}), l = r.ok && r.data && r.data.methods;
    if (!Array.isArray(l) || !l.length) return;
    MET[d.id] = l.map(x => String(x).toLowerCase());
    if ($('ts_' + n) && !$('ts_' + n).value) $('ts_' + n).innerHTML = tpSelect(n, t);
}
function tpPick(n, i) {
    const x = TPC[n][i];
    if (!x) return;
    tpFill(n, x.c, conn() !== 'mqtt', '');
    const f = $('tp_' + n);
    f.classList.add('got');
    setTimeout(() => f.classList.remove('got'), 1200);
}
function tpSure(text) { return !TPWARN.test(text) || confirm('Dieser Befehl greift in das Gerät ein:\n\n' + text + '\n\nWirklich senden?'); }
// own command, addressed to this device
function tpOwn(t) {
    const n = ++TPN, http = conn() !== 'mqtt', addr = http ? devAddr(t) : '', pre = http ? '' : mqNative(t) ? ((MROWS[t.id] || {}).prefix || '') + '/' : (CFG.topic || 'shelly') + '/cmd/' + (t.tid || t.id) + '/';
    if (http && !addr) return '';
    const sel = tpSelect(n, t);
    setTimeout(() => tpMethods(n, t.id), 50);
    return (TPC[n].length ? '<div class="line row"><div class="t" style="min-width:110px">Mögliche Befehle</div><select class="in" data-role="none" id="ts_' + n + '" aria-label="Mögliche Befehle" style="flex:3;min-width:200px;max-width:560px" onchange="tpPick(' + n + ',this.value)">' + sel + '</select></div>' : '') + '<div class="line row"><div class="t" style="min-width:110px">Eigener Befehl</div>' + (http
        ? '<code>' + esc(addr) + '</code><input class="in" data-role="none" id="tp_' + n + '" aria-label="Pfad" style="flex:1;min-width:150px" placeholder="' + (t.gen >= 2 ? '/rpc/Shelly.GetStatus' : '/status') + '" onpaste="' + esc('tpPaste(event,' + n + ',true,' + Q(addr) + ')') + '">' + btn('📋 Einfügen', 'tpInsert(' + n + ',true,' + Q(addr) + ')', 'sm') + btn('▶ Senden', 'tpHttp(' + n + ',' + Q(addr) + ',this)', 'sm pri')
        : '<input class="in" data-role="none" id="tp_' + n + '" aria-label="Topic" style="flex:2;min-width:170px" value="' + esc(pre) + '" onpaste="' + esc('tpPaste(event,' + n + ',false,"")') + '"><input class="in" data-role="none" id="tv_' + n + '" aria-label="Wert" style="width:100px" placeholder="Wert">' + btn('📋 Einfügen', 'tpInsert(' + n + ',false,"")', 'sm') + btn('▶ Senden', 'tpMqtt(' + n + ',this)', 'sm pri')) + '</div>';
}
// a copied command (path, full address, "publish topic value") in the form the fields need
function tpParse(text, http, addr) {
    const s = String(text || '').trim().split(/[\r\n]+/)[0].replace(/^GET\s+/i, '').trim();
    if (http) { const low = addr.toLowerCase(); return {cmd: low && s.toLowerCase().startsWith(low + '/') ? s.slice(addr.length) : s}; }
    let m = s.match(/^(?:publish|retain)\s+(\S+)(?:\s+([\s\S]*))?$/i);
    if (m) return {cmd: m[1], val: m[2] || ''};
    m = s.match(/^(\S+\/\S*?)(?:\s*=\s*|\s+)([\s\S]+)$/);
    return m ? {cmd: m[1], val: m[2]} : {cmd: s};
}
function tpFill(n, text, http, addr) { const p = tpParse(text, http, addr); $('tp_' + n).value = p.cmd; if (p.val !== undefined && $('tv_' + n)) $('tv_' + n).value = p.val; }
function tpFits(text, http) { const s = String(text || '').trim(); return http ? /^(GET\s+)?(https?:\/\/|\/)/i.test(s) : /^(publish|retain)\s/i.test(s) || /^[^\s\/]+\/\S+/.test(s); }
// "Befehl bei EIN/AUS": copies and puts it into the field of this device
function tpTake(text, el) {
    copyMsg(text, el);
    const f = (el.closest('.tp') || $('lxb')).querySelector('input[id^="tp_"]'), http = conn() !== 'mqtt';
    if (!f || !tpFits(text, http)) return;
    tpFill(f.id.slice(3), text, http, '');
    f.classList.add('got');
    setTimeout(() => f.classList.remove('got'), 1200);
}
// pasted into the field: a whole command replaces what is there
function tpPaste(ev, n, http, addr) {
    const s = (ev.clipboardData || window.clipboardData || {getData: () => ''}).getData('text');
    if (!tpFits(s, http)) return;
    ev.preventDefault();
    tpFill(n, s, http, addr);
}
async function tpInsert(n, http, addr) {
    let s = LASTCOPY;
    try { if (navigator.clipboard && window.isSecureContext) s = await navigator.clipboard.readText() || s; } catch (e) { /* not allowed: what was copied on this page */ }
    if (!s) { msg('Zuerst oben einen Befehl kopieren oder mit Strg+V einfügen.', false); $('tp_' + n).focus(); return; }
    if (!tpFits(s, http)) { msg(http ? 'Das ist kein HTTP-Befehl: ' + s.slice(0, 80) : 'Das ist kein MQTT-Befehl: ' + s.slice(0, 80), false); return; }
    tpFill(n, s, http, addr);
    $('tp_' + n).focus();
}
function tpHttp(n, addr, el) {
    const p = tpParse($('tp_' + n).value, true, addr).cmd;
    if (!p) { msg('Bitte einen Befehl eingeben, z. B. /status', false); return; }
    $('tp_' + n).value = p;
    if (!tpSure(p)) return;
    testHttp(/^https?:\/\//i.test(p) ? p : addr + (p[0] === '/' ? '' : '/') + p, el, p);
}
function tpMqtt(n, el) {
    if (/\s/.test($('tp_' + n).value.trim())) tpFill(n, $('tp_' + n).value, false, '');
    const p = $('tp_' + n).value.trim(), v = $('tv_' + n).value;
    if (!p || p.endsWith('/')) { msg('Bitte das Topic vervollständigen, z. B. …/switch/0', false); return; }
    if (!tpSure(p + ' ' + v)) return;
    testMqtt(p, v, el);
}
function viaText(t) {
    const d = bleRx(t);
    return d ? 'Werte kommen über <a href="' + esc(bleLxUrl(t)) + '" onclick="' + esc('event.preventDefault();lxSingle(' + Q(t.id) + ')') + '">' + esc(d.name) + '</a>' : 'Werte nur über <a href="#" onclick="' + esc('event.preventDefault();LX.dev=' + Q(t.id) + ';setConn("mqtt")') + '">MQTT</a>';
}
function natIn(t) { return conn() === 'shelly' && !!t.dev && t.gen >= 2; }
// outputs go to the Shelly itself (BLU TRV: to its gateway), never to the LoxBerry; Zigbee devices have no address of their own
function outDev(t) {
    if (t.dev) return t.dev;
    const g = t.trv ? Object.entries(t.st.gateways || {}).find(x => /^blutrv:\d+$/.test(x[1]) && CFG.devices.some(d => d.id === x[0])) : null;
    return g ? Object.assign({trvId: g[1].split(':')[1]}, CFG.devices.find(d => d.id === g[0])) : null;
}
function devAddr(t) {
    const d = outDev(t), st = d ? (STATE.devices || {})[d.id] || {} : {}, ip = d ? st.ip || d.ip : '', l = d ? localUrl(d) : '';
    return store('addr') === 'ip' || !l ? (ip ? 'http://' + ip : '') : l;
}
function natRowsOut(t) {
    const d = outDev(t);
    if (t.dev || !d) return directRows(t);
    const call = (m, p) => '/rpc/BluTrv.Call?id=' + d.trvId + '&method=%22' + m + '%22&params=%7B%22id%22:0' + p + '%7D';
    return [{label: 'Solltemperatur', on: call('TRV.SetTarget', ',%22target_C%22:<v>'), off: ''}, {label: 'Boost 5 min', on: call('TRV.SetBoost', ',%22duration%22:300'), off: call('TRV.ClearBoost', '')}];
}
function natOut(t) { return conn() !== 'mqtt' && !!outDev(t) && !!devAddr(t) && natRowsOut(t).length > 0; }
function setAddr(a) { store('addr', a); drawLx(); }
function outRows(t) { return natOut(t) ? natRowsOut(t) : conn() === 'mqtt' ? commandRows(t) : []; }
function gwUdp() { return (MQS && MQS.udpin) || 11884; }
function gwAddr() { return '/dev/udp/' + (LB_IP || 'LoxBerry-IP') + '/' + gwUdp(); }      // where virtual outputs send to the MQTT gateway
function outAddr(t) { return natOut(t) ? devAddr(t) : gwAddr(); }
function outText(t, c) { return natOut(t) ? c : cmdText(t, c); }
// what the last template of a device contained: later additions are marked as new
function seenKey(t, dir) { return 'tq_' + dir + '_' + (dir === 'out' ? '' : conn() + '_') + t.id; }
function seenSet(t, dir, list) { store(seenKey(t, dir), JSON.stringify(list)); }
function isNew(t, dir, x) { try { const l = JSON.parse(store(seenKey(t, dir)) || 'null'); return Array.isArray(l) && !l.includes(x); } catch (e) { return false; } }
const NEW = ' <span class="chip warn">neu</span>';
let UDPL = null, NAT = {};
async function udpLoad(again) {
    if (conn() === 'mqtt' || (UDPL && !again)) return;
    const r = await api('udp_list');
    if (!r.ok) { msg(friendly(r.error), false); return; }
    UDPL = r;
    if (TAB === 'loxone' && $('msbox')) $('msbox').innerHTML = msPick() + portCheck();
    if (TAB === 'loxone' && !(document.activeElement && /^(uip|upt)_/.test(document.activeElement.id))) drawLx();
}
function dstSplit(dst) { const m = String(dst || '').match(/^(.*):(\d+)$/); return m ? [m[1], m[2]] : [dst || '', '']; }
async function udpSet(id, box) {       // box = null: change the target of an active device
    const x = UDPL.devices[id], on = !box || box.checked, host = $('uip_' + id).value.trim(), port = +$('upt_' + id).value, back = () => { if (box) box.checked = !on; };
    if (on && !/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) { msg('Bitte eine gültige Empfänger-IP eingeben, z. B. 192.168.1.77.', false); return back(); }
    if (on && !(port >= 1 && port <= 65535)) { msg('Bitte einen gültigen Port eingeben.', false); return back(); }
    if (on && x.dst === host + ':' + port) { msg('Das ist bereits eingetragen.', true); return; }
    if (on && x.dst && !confirm('Das Gerät sendet bisher an ' + x.dst + '. Das wird durch ' + host + ':' + port + ' ersetzt. Fortfahren?')) return back();
    if (!on && !confirm('Das Gerät sendet dann nicht mehr per UDP an ' + x.dst + '. Fortfahren?')) return back();
    if (box) box.disabled = true;
    const lox = on ? ((UDPL.loxone[host] || {})[port] || []) : [];
    if (lox.length && !confirm('In deinem Loxone-Projekt gibt es auf Port ' + port + ' schon den UDP-Eingang „' + lox.join('“, „') + '“. Nur fortfahren, wenn er zu diesem Shelly gehört.')) return back();
    const r = await act('udp_set', {dev: id, type: on ? 'on' : 'off', host: host, port: port}, 'Trage die Adresse im Shelly ein …');
    if (r.ok && r.restart && confirm('Damit es wirkt, muss der Shelly neu starten. Dabei können Ausgänge kurz schalten. Jetzt neu starten?')) await act('send', {dev: id, cmd: 'reboot', payload: ''}, 'Shelly startet neu …');
    if (!r.ok) back();
    if (box) box.disabled = false;
    if (r.ok) { await udpLoad(true); }
}
function renderLoxone() {
    const items = allItems();
    if (!items.length) { $('sh-root').innerHTML = '<div class="card empty"><div class="ico">🏠</div><h2>Noch keine Geräte</h2><p class="mut">Füge zuerst Geräte hinzu, dann kannst du sie hier in Loxone übernehmen.</p><a class="btn pri big" style="color:#fff;text-decoration:none" href="index.php?tab=devices&amp;sub=scan">Geräte suchen</a></div>'; return; }
    if (items.some(t => t.id === LX.dev)) { if (!LX.init) { LX.what = 'in'; LX.link = !!LX.flt; } } else LX.dev = items[0].id;      // "In Loxone verwenden" opens this device
    LX.init = true;
    const c = conn();
    const setup = c === 'shelly' ? '<p class="mut" style="margin:0">Jeder Shelly spricht selbst mit dem Miniserver: Werte per UDP, Befehle per HTTP. Das läuft auch, wenn der LoxBerry aus ist.</p><div id="msbox">' + msPick() + portCheck() + '</div>'
        : '<div id="mqset">' + mqSetup() + '</div>';
    $('sh-root').innerHTML =
        '<div class="card"><div class="step"><div class="n">1</div><div class="c"><h2>Anbindung wählen</h2>' + seg([['shelly', '⚡ Direkt (UDP + HTTP)'], ['mqtt', '🔁 MQTT']], c, 'setConn') + setup + '</div></div></div>' +
        '<div class="card"><div class="step"><div class="n">2</div><div class="c"><h2>' + 'In Loxone übernehmen</h2>' + seg([['tpl', '📄 Vorlagen'], ['in', '➕ Einzeln ergänzen und testen']], LX.what, 'lxWhat') + filterBar() + '<div id="lxb"></div></div></div></div>' + refCard();
    drawLx();
    udpLoad();
    if (c === 'mqtt') { mqInd(); mqSubsLoad(); }
}
// Miniserver: taken from the LoxBerry, or any other address
function msPick() {
    if (!UDPL) return '<p class="mut" style="margin:10px 0 0">Frage die Geräte und Ports ab …</p>';
    const cur = String(CFG.udp_ms || '1'), known = UDPL.miniservers.some(m => m.id === cur);
    return '<div class="row" style="margin-top:12px"><label for="mssel" style="margin:0"><b>Miniserver</b></label><select class="in auto" data-role="none" id="mssel" onchange="msSet(this)">' + UDPL.miniservers.map(m => '<option value="' + esc(m.id) + '"' + (m.id === cur ? ' selected' : '') + '>' + esc(m.name) + ' (' + esc(m.ip || 'Adresse unbekannt') + ')</option>').join('') +
        (known ? '' : '<option selected value="' + esc(cur) + '">' + esc(UDPL.ms || cur) + '</option>') + '<option value="__other">Andere IP …</option></select><span class="mut">' + (known ? 'vom LoxBerry übernommen' : 'eigene Adresse') + '</span></div>';
}
function askIp(old) { const v = prompt('IP-Adresse des Miniservers', old || ''); if (!v) return ''; if (!/^\d{1,3}(\.\d{1,3}){3}$/.test(v.trim())) { msg('Bitte eine gültige IP-Adresse eingeben.', false); return ''; } return v.trim(); }
async function msSet(sel) {
    const v = sel.value === '__other' ? askIp(UDPL.ms) : sel.value;
    if (v && await saveCfg({general: {udp_ms: v}}, 'Miniserver übernommen')) await udpLoad(true);
    renderLoxone();
}
// no UDP port twice per Miniserver
function portCheck() {
    if (!UDPL) return '';
    const n = Object.values(UDPL.loxone).reduce((s, p) => s + Object.keys(p).length, 0);
    return '<div style="margin-top:10px">' + (UDPL.duplicates.length ? UDPL.duplicates.map(d => '<div class="upd dup">⚠ <span>Port <b>' + esc(d.port) + '</b> an ' + esc(d.ms) + ' ist ' + (d.loxone ? 'in Loxone' : '') + ' doppelt: ' + esc(d.names.join(', ')) + '</span></div>').join('') : '<span class="chip ok">✓ Keine doppelten UDP-Ports</span>') + '</div>' +
        knownTable() +
        details('lxports', 'Loxone-Projekt mitprüfen' + (n ? ' (' + n + ' UDP-Ports eingelesen)' : ''), '<p class="mut">Wähle deine gespeicherte Projektdatei (.Loxone). Sie wird nur hier im Browser gelesen; gespeichert werden lediglich Ports und Namen der UDP-Eingänge sowie die Namen der virtuellen Eingänge, Räume und Kategorien. Diese Ports werden dann nicht mehr vorgeschlagen.</p><input type="file" data-role="none" accept=".Loxone,.loxone,.xml" aria-label="Loxone-Projektdatei" onchange="loxFile(this.files[0])">' + (n ? '<div style="margin-top:8px">' + btn('Eingelesene Projektdaten vergessen', 'loxSave({__clear:1})', 'sm') + '</div>' : ''));
}
// every UDP port known on this LoxBerry: Loxone, MQTT gateway, other plugins, the Shellys, the Loxone project
function knownOf(ip) { return ((UDPL && UDPL.known) || []).filter(k => k.side === 'miniserver' && (!k.ms || !ip || k.ms === ip)); }
function knownTable() {
    const l = (UDPL && UDPL.known) || [];
    if (!l.length) return '';
    const dup = new Set((UDPL.duplicates || []).map(d => d.ms + ':' + d.port));
    return details('lxknown', 'Bekannte UDP-Ports auf diesem LoxBerry (' + l.length + ')', '<div class="tblw"><table class="ptab"><thead><tr><th>Port</th><th>Von</th><th>Wofür</th><th>Ziel</th></tr></thead><tbody>' +
        l.map(k => '<tr' + (dup.has(k.ms + ':' + k.port) ? ' class="hit"' : '') + '><td>' + esc(k.port) + '</td><td>' + esc(k.source) + '</td><td>' + esc(k.what) + '</td><td>' + (k.side === 'loxberry' ? 'LoxBerry' : k.side === 'ref' ? 'nur Verweis' : esc(k.ms || 'Miniserver')) + '</td></tr>').join('') + '</tbody></table></div>' +
        '<p class="mut">Quellen: Loxone-Standardports, MQTT-Gateway, die Shellys, das eingelesene Loxone-Projekt und die Einstellungen aller anderen Plugins (Einträge mit „udp“ und „port“, z. B. Abfallkalender, Stellantis). Was ein Plugin nicht in seinen Einstellungen speichert oder nur in Loxone eingestellt ist, kann hier nicht erkannt werden. Ports mit Ziel „LoxBerry“ empfangen auf dem LoxBerry, „nur Verweis“ nennt nur den Port des MQTT-Gateways (z. B. für eine Loxone-Vorlage) – beides stört die Ports am Miniserver nicht.</p>');
}
let LXIN = {}, LXRC = {rooms: [], cats: []};
function loxParse(text) {
    const doc = new DOMParser().parseFromString(text, 'text/xml'), out = {}, inputs = {};
    const titles = type => [...new Set([...doc.querySelectorAll('C[Type="' + type + '"]')].map(c => c.getAttribute('Title') || '').filter(x => x))].sort((a, b) => a.localeCompare(b));
    LXIN = inputs; LXRC = {rooms: titles('Place'), cats: titles('Category')};
    if (doc.querySelector('parsererror')) throw new Error('Das ist keine lesbare Loxone-Projektdatei.');
    const all = [...doc.querySelectorAll('C[Type="VirtualUdpIn"]')];
    if (!doc.querySelector('C[Type="LoxLIVE"]')) throw new Error('In der Datei wurde kein Miniserver gefunden.');
    const ipOf = c => { const ms = c.closest('C[Type="LoxLIVE"]'), ip = ms ? (ms.getAttribute('IntAddr') || '').split(':')[0] : ''; return /^\d{1,3}(\.\d{1,3}){3}$/.test(ip) ? ip : (UDPL || {}).ms || ''; };
    doc.querySelectorAll('C[Type="VirtualIn"],C[Type="VirtualTextIn"]').forEach(c => { const n = c.getAttribute('Title'), ip = ipOf(c); if (n && ip) (inputs[ip] = inputs[ip] || []).push(n); });
    all.forEach(c => {
        const ms = c.closest('C[Type="LoxLIVE"]'), port = c.getAttribute('Port');
        let ip = ms ? (ms.getAttribute('IntAddr') || '').split(':')[0] : '';
        if (!/^\d{1,3}(\.\d{1,3}){3}$/.test(ip)) ip = (UDPL || {}).ms || '';
        // an input limited to one sender may share its port
        if (ip && port && !c.getAttribute('Address')) ((out[ip] = out[ip] || {})[port] = out[ip][port] || []).push(c.getAttribute('Title') || '?');
        else if (ip && port) (out[ip] = out[ip] || {})[port] = out[ip][port] || [c.getAttribute('Title') || '?'];
    });
    return out;
}
async function loxFile(f) {
    if (!f) return;
    try { const p = loxParse((await f.text()).replace(/^\uFEFF/, '')); await loxSave(p); } catch (e) { msg(e.message, false); }
}
async function loxSave(p) { if (await saveCfg({general: {loxone_ports: p.__clear ? {} : p, loxone_inputs: !p.__clear ? LXIN : {}, lox_rooms: p.__clear ? [] : LXRC.rooms, lox_cats: p.__clear ? [] : LXRC.cats}}, p.__clear ? 'Gelöscht' : 'Projekt eingelesen: ' + LXRC.rooms.length + ' Räume, ' + LXRC.cats.length + ' Kategorien') && TAB === 'loxone') await udpLoad(true); }
function freePort(ip, skip) {
    const bad = new Set([...(UDPL.used[ip] || []), ...UDPL.taken, ...knownOf(ip).filter(k => k.source !== 'Shelly Manager').map(k => k.port), ...(skip || [])]);
    for (let p = 7061; p < 8000; p++) if (!bad.has(p)) return p;
    return '';
}
// UDP ports used twice on one Miniserver: red, also while typing
function portConflict(id, ip, port) {
    if (!UDPL || !ip || !port) return '';
    const key = ip + ':' + port, who = [];
    for (const [d, x] of Object.entries(UDPL.devices)) if (d !== id && x.dst === key) who.push((CFG.devices.find(v => v.id === d) || {name: d}).name);
    document.querySelectorAll('input[id^=upt_]').forEach(e => {
        const o = e.id.slice(4), sel = $('uip_' + o), n = (CFG.devices.find(v => v.id === o) || {name: o}).name;
        if (o !== id && sel && sel.value === ip && +e.value === +port && !who.includes(n)) who.push(n);
    });
    knownOf(ip).filter(k => +k.port === +port && !['Shelly Manager', 'Loxone-Projekt'].includes(k.source)).forEach(k => { const n = k.source === 'Loxone' || k.source === 'MQTT-Gateway' ? k.source : k.source + ' (' + k.what.replace(/ \(.*$/, '') + ')'; if (!who.includes(n)) who.push(n); });
    if (+port === 11883 && !who.includes('MQTT-Gateway')) who.push('MQTT-Gateway');
    const lox = ((UDPL.loxone || {})[ip] || {})[port] || [];
    if (lox.length > 1) who.push('Loxone: ' + lox.join(', '));
    return who.join(', ');
}
function markPorts() {
    document.querySelectorAll('input[id^=upt_]').forEach(e => {
        const id = e.id.slice(4), w = portConflict(id, ($('uip_' + id) || {}).value, +e.value), n = $('updup_' + id);
        e.classList.toggle('dup', !!w);
        e.setAttribute('aria-invalid', w ? 'true' : 'false');
        if (n) n.textContent = w ? '⚠ Port doppelt: ' + w : '';
    });
}
function rowMs(sel, id, active) {       // other Miniserver: other free ports
    if (sel.value === '__other') {
        const ip = askIp();
        if (ip) sel.add(new Option(ip, ip), 0);
        sel.value = ip || UDPL.ms;
    }
    if (!active) $('upt_' + id).value = freePort(sel.value, [...document.querySelectorAll('input[id^=upt_]')].filter(e => e.id !== 'upt_' + id && ($('uip_' + e.id.slice(4)) || {}).value === sel.value).map(e => +e.value));
    markPorts();
}
function lxSingle(id) {        // Bluetooth: the receiving Shelly, filtered by the name of the sensor
    const t = allItems().find(x => x.id === id), d = t && conn() === 'shelly' ? bleRx(t) : null;
    LX.dev = d ? d.id : id; LX.flt = d ? t.name : ''; LX.what = 'in';
    renderLoxone();
}
function lxWhat(w) { LX.what = w; renderLoxone(); lxFollow(); }
function drawLx() {
    if (!$('lxb')) return;
    if (conn() === 'mqtt' && LX.what === 'tpl') { $('lxb').innerHTML = mqTplHtml(); applyF(); $('lxb').querySelectorAll('[data-ind]').forEach(e => { e.indeterminate = true; }); if (!TSL) { TSL = true; tsLoad(); } return; }
    if (LX.what === 'tpl') { $('lxb').innerHTML = templateHtml(); markPorts(); applyF(); return; }
    const items = allItems(), t = items.find(x => x.id === LX.dev), c = conn(), nat = natIn(t), port = nat && UDPL && UDPL.devices[t.id] ? dstSplit(UDPL.devices[t.id].dst)[1] : '';
    const how = nat ? 'Im virtuellen <b>UDP-Eingang</b> mit Port <b>' + esc(port || '…') + '</b> einen neuen Befehl anlegen und bei <b>Befehlserkennung</b> einfügen.' + (UDPL && !port ? ' <span class="err">Der Port ist in diesem Shelly noch nicht freigegeben (unter „Vorlagen“).</span>' : '')
        : c === 'mqtt' ? (gwWay() === 'udp' ? 'Virtueller <b>UDP-Eingang</b> (Port meist 11883) → neuer Befehl → bei <b>Befehlserkennung</b> einfügen.' : '<b>Virtuellen Eingang</b> anlegen und als <b>Bezeichnung</b> einfügen (nichts daran ändern). „Als Digitaleingang verwenden“ ausschalten. Bei Text: Virtueller Texteingang.')
        : '';
    $('lxb').innerHTML = '<div class="row" style="margin-bottom:12px"><select class="in auto" data-role="none" id="lxdev" aria-label="Gerät" style="min-width:240px" onchange="LX.dev=this.value;LX.flt=\'\';drawLx()">' + lxOpts() + '</select>' +
        '<input class="in auto" data-role="none" placeholder="Wert suchen" value="' + esc(LX.flt) + '" oninput="LX.flt=this.value;drawVals()">' + btn('↻ Aktualisieren', 'lxRefresh()', 'sm') + '</div>' +
        '<h3 class="dirh dirin">Eingänge in Loxone <small>Shelly → Loxone · Zustände und Messwerte</small></h3><p class="mut">' + how + '</p><div id="lxv"></div><div id="lxo">' + (mqNative(t) ? '' : outHtml(t)) + '</div><div data-dev="' + esc(t.id) + '">' + (mqNative(t) && !MROWS[t.id] ? '' : tpOwn(t)) + '</div>';
    applyF();
    drawVals();
}
function addrPick(t) { const d = outDev(t); return natOut(t) && localUrl(d) && (((STATE.devices || {})[d.id] || {}).ip || d.ip) ? seg([['local', '.local-Name'], ['ip', 'IP-Adresse']], store('addr') === 'ip' ? 'ip' : 'local', 'setAddr') : ''; }
function outHtml(t) {
    const rows = outRows(t), od = outDev(t), title = '<h3 class="dirh dirout" style="margin-top:20px">Ausgänge in Loxone <small>Loxone → Shelly · Befehle</small></h3>';
    // Loxone colours, 0 = open and Zigbee: only with MQTT
    const extra = conn() === 'mqtt' ? '' : t.grp === 'Zigbee' ? '<p class="mut">Zigbee-Geräte haben keine eigene Adresse und werden über MQTT geschaltet.</p>' : commandRows(t).some(r => /loxcolor|loxposition/.test(r.on)) ? '<p class="mut">Loxone-Farben und „0 = offen“ bei Rollläden gibt es nur über MQTT.</p>' : '';
    if (!rows.length) return title + (extra || '<p class="mut">Dieses Gerät hat nichts zum Schalten (oder hat sich noch nicht gemeldet).</p>');
    return title + '<p class="mut">Im <b>virtuellen Ausgang</b> mit dieser Adresse je Zeile einen Befehl anlegen. Steht nur ein Feld da, „Als Digitalausgang verwenden“ ausschalten.</p>' + addrPick(t) +
        '<div class="row"><code>' + esc(outAddr(t)) + '</code>' + cp(outAddr(t)) + '</div>' + (conn() !== 'mqtt' && od && (od.password || CFG.default_password) ? '<p class="err">Für dieses Gerät ist ein Passwort hinterlegt. Ohne Anmeldung lehnt es die Befehle ab – dann MQTT verwenden.</p>' : '') +
        cmdLines(rows.map(r => ({label: r.label, on: outText(t, r.on), off: outText(t, r.off), key: r.on})), outAddr(t), conn() !== 'mqtt' ? r => isNew(t, 'out', r.key) : null) + '<p class="mut">▶ sendet den Befehl sofort und zeigt Befehl und Antwort.</p>' + extra;
}
async function natRows(t, again) {
    if (NAT[t.id] && !again) return NAT[t.id];
    const r = await api('udp_values', {dev: t.id});
    if (!r.ok) throw new Error(friendly(r.error));
    return NAT[t.id] = r.rows;
}
async function drawNative(t) {
    if (!NAT[t.id]) {
        $('lxv').innerHTML = '<p class="mut">Frage das Gerät ab …</p>';
        try { await natRows(t); } catch (e) { if ($('lxv') && LX.dev === t.id) $('lxv').innerHTML = '<p class="err">' + esc(e.message) + '</p>'; return; }
        if (LX.dev !== t.id || !$('lxv') || !natIn(t)) return;
    }
    const keys = NAT[t.id].map(r => r.k), main = [], more = [], bleOf = r => r.addr ? allItems().find(x => x.grp === 'Bluetooth' && x.st.addr === r.addr) : null, own = r => r.addr ? mnames('b_' + r.addr)[r.k] : '', edit = r => { const x = r.addr ? bleOf(r) : t; return !x || r.k.startsWith('button') && r.addr ? esc(txt(r)) : nmc(x, r.k, txt(r)); }, txt = r => own(r) ? (r.name ? r.name + ' – ' : '') + own(r) : (r.name ? r.name + ' – ' : '') + (r.k.startsWith('button') ? 'Taste ' + r.k.replace(/^button(\d)\//, '$1 ').replace('single_push', 'kurz').replace('double_push', 'doppelt').replace('triple_push', 'dreifach').replace('long_push', 'lang') : label(r.k, keys, t.names));
    const hit = f => NAT[t.id].some(r => (txt(r) + ' ' + r.k).toLowerCase().includes(f));
    let f = LX.flt.toLowerCase();
    if (f && LX.link && !hit(f)) { f = LX.flt = ''; }        // opened from a Bluetooth device whose name is unknown to the Shelly
    LX.link = false;
    NAT[t.id].forEach((r, i) => {
        if (f && !(txt(r) + ' ' + r.k).toLowerCase().includes(f)) return;
        const neu = isNew(t, 'in', r.check);
        (!neu && (r.more || /(temperature\/tC|device_temp|freq|pf|rssi|reactive_power|apparent_power)$/.test(r.k) && !/^temperature\//.test(r.k)) ? more : main).push('<div class="line row"><div class="t" style="min-width:170px">' + edit(r) + (neu ? NEW : '') + '<small>' + (r.bool ? '0 / 1 mit Korrektur 102 → 0, 116 → 1' : r.v === null ? 'Tastendruck: Impuls' : 'Zahl') + (expert() ? ' · ' + esc(r.comp) : '') + '</small></div><b>' + (r.bool ? (r.v ? 1 : 0) : r.v === null ? '' : withUnit(r.k.split('/').pop(), r.v)) + '</b>' + btn('Kopieren', 'copyMsg(NAT[' + Q(t.id) + '][' + i + '].check,this)', 'sm pri') + '</div>');
    });
    $('lxv').innerHTML = (main.join('') || '<p class="mut">Nichts gefunden.</p>') + (more.length ? (f ? more.join('') : details('lxmore', 'Weitere Werte (' + more.length + ')', more.join(''))) : '') + '<p class="mut"><b>Ein/Aus einzeln:</b> beim Befehl Eingangswert 1 = 102 → Zielwert 1 = 0 und Eingangswert 2 = 116 → Zielwert 2 = 1 eintragen (in der Vorlage steht das schon). Neu angelernte Bluetooth-Geräte erscheinen nach „Aktualisieren“.</p>';
}
async function drawMqNative(t) {
    if (!MROWS[t.id]) $('lxv').innerHTML = '<p class="mut">Frage das Gerät ab …</p>';
    let vals, cmds;
    try { vals = await mqIn(t); cmds = await mqOut(t); } catch (e) { if ($('lxv') && LX.dev === t.id) $('lxv').innerHTML = '<p class="err">' + esc(e.message) + '</p>'; return; }
    if (!$('lxv') || LX.dev !== t.id || !mqNative(t)) return;
    const f = LX.flt.toLowerCase(), way = gwWay();
    $('lxv').innerHTML = '<p class="mut">Topic dieses Geräts: <code>' + esc(MROWS[t.id].prefix) + '</code></p>' + vals.filter(r => !f || (r.title + ' ' + r.k).toLowerCase().includes(f)).map(r => '<div class="line row"><div class="t" style="min-width:170px">' + esc(r.title) + (way === 'http' && r.http ? '<small>Virtueller Eingang: <code>' + esc(r.http) + '</code></small>' : '') + '</div>' + subBox(t, r.k) + '<b>' + (typeof r.v === 'boolean' ? (r.v ? 1 : 0) : withUnit(r.k.split('/').pop(), r.v)) + '</b>' + (r[way] ? btn(way === 'http' ? '📋 Virtueller Eingang' : '📋 Erkennung', 'copyMsg(' + Q(r[way]) + ',this)', 'sm pri') + (way === 'udp' ? btn('Name', 'copyMsg(' + Q(t.name + ' ' + r.title) + ',this)', 'sm') : '') : '<span class="mut">nur über UDP</span>') + '</div>').join('');
    $('lxo').innerHTML = '<h3 class="dirh dirout" style="margin-top:20px">Ausgänge in Loxone <small>Loxone → Shelly · Befehle</small></h3>' + (cmds.length ? '<div class="row"><code>' + esc(outAddr(t)) + '</code>' + cp(outAddr(t)) + '</div>' + cmdLines(cmds, outAddr(t)) : '<p class="mut">Dieses Gerät hat nichts zum Schalten.</p>');
    const ow = $('lxo').nextElementSibling;
    if (ow && !ow.innerHTML) ow.innerHTML = tpOwn(t);
}
function cmdLines(l, addr, mark) {
    const run = (x, title) => x ? '<button type="button" class="btn sm" data-role="none" title="' + title + '" aria-label="' + title + '" onclick="' + esc('testCmd(' + Q(x) + ',' + Q(addr) + ',this)') + '">▶</button>' : '';
    return l.map(r => '<div class="line row"><div class="t" style="min-width:150px">' + esc(r.label) + (mark && mark(r) ? NEW : '') + '<small class="x">' + esc(r.on) + '</small></div>' + btn(r.off ? 'Befehl bei EIN' : 'Befehl', 'tpTake(' + Q(r.on) + ',this)', 'sm') + run(r.on, r.off ? 'EIN jetzt senden' : 'Jetzt senden') + (r.off ? btn('Befehl bei AUS', 'tpTake(' + Q(r.off) + ',this)', 'sm') + run(r.off, 'AUS jetzt senden') : '') + '</div>').join('');
}
function drawVals() {
    const t = allItems().find(x => x.id === LX.dev), way = lxWay(), f = LX.flt.toLowerCase();
    if (natIn(t)) { drawNative(t); return; }
    if (conn() !== 'mqtt') { $('lxv').innerHTML = '<p class="mut">' + esc(t.name) + ': ' + viaText(t) + '.</p>'; return; }
    if (mqNative(t)) { drawMqNative(t); return; }
    const all = valueRows(t).filter(r => !f || (r.label + ' ' + r.k).toLowerCase().includes(f)).map(r => Object.assign(r, {f: copyForms(t, r)}));
    ROWS = all.filter(r => r.f[way]);
    const neu = r => conn() !== 'mqtt' && isNew(t, 'in', r.k);
    const line = (r, i) => '<div class="line row"><div class="t" style="min-width:170px">' + nmc(t, r.k, r.label) + (neu(r) ? NEW : '') + '<small>' + ({digital: '0 / 1', analog: 'Zahl', text: 'Text', impuls: 'Tastendruck: kurz 1, dann 0'})[r.type] + (expert() ? ' · ' + esc(r.k) : '') + '</small>' + (way === 'http' && r.f.http ? '<small>Virtueller Eingang: <code>' + esc(r.f.http) + '</code></small>' : '') + '</div>' + subBox(t, r.k) + '<b>' + (r.type === 'impuls' ? '' : r.type === 'digital' ? (r.v ? 1 : 0) : withUnit(r.k.split('/').pop(), r.v)) + '</b>' + btn(way === 'http' ? '📋 Virtueller Eingang' : '📋 Erkennung', 'copyMsg(ROWS[' + i + '].f.' + way + ',this)', 'sm pri') + (way === 'udp' ? btn('Name', 'copyMsg(' + Q(t.name + ' ' + r.label) + ',this)', 'sm') : '') + (expert() ? btn('Topic', 'copyMsg(ROWS[' + i + '].f.topic,this)', 'sm') : '') + '</div>';
    const main = [], more = [];
    ROWS.forEach((r, i) => (!neu(r) && (/^(sys|wifi|zigbee)\//.test(r.k) || /(device_temp|freq|pf|reactive_power|apparent_power|overpower|overtemperature|errors|direction|stop_reason|illumination|effect|mode)$/.test(r.k)) ? more : main).push(line(r, i)));
    $('lxv').innerHTML = (main.join('') || '<p class="mut">Nichts gefunden.</p>') + (more.length ? (f ? more.join('') : details('lxmore', 'Weitere Werte (' + more.length + ')', more.join(''))) : '') +
        (ROWS.length > 1 && (conn() === 'mqtt' || expert()) ? '<div class="row" style="margin-top:10px">' + btn('Alle ' + ROWS.length + ' kopieren', 'copyAll(' + Q(way) + ',this)', 'sm') + (expert() ? btn('Alle Topics', 'copyAll("topic",this)', 'sm') : '') + '</div>' : '') + (all.some(r => r.type === 'text') && way !== 'http' ? '<p class="mut">Texte lassen sich über UDP nicht übertragen – dafür MQTT mit HTTP wählen.</p>' : '') +
        (t.grp !== 'Shelly' ? '<p class="mut">Tastendrücke erscheinen hier, sobald die Taste einmal gedrückt wurde.</p>' : '');
}
function copyAll(k, el) { const l = ROWS.map(r => r.f[k]).filter(x => x); if (l.length) copyMsg(l.join('\n'), el); }
async function lxRefresh() { NAT = {}; MROWS = {}; const r = await api('state'); if (r.ok) { STATE = r.state || {}; drawLx(); msg('Aktualisiert', true); } }
// templates: per device one file with all inputs and one with all outputs
function templateHtml() {
    const list = allItems(), given = {};
    const row = t => {
        const x = UDPL && t.dev ? UDPL.devices[t.id] : null, nat = natIn(t), id = esc(t.id), outs = outRows(t).length;
        let state = esc(t.kind), port = '';
        if (!nat) state += ' · ' + viaText(t) + (x && x.error === 'gen1' && x.dst ? ' (CoIoT an ' + (UDPL.duplicates.some(d => d.ms + ':' + d.port === x.dst) ? '<span class="err">⚠ ' + esc(x.dst) + ' – Port doppelt</span>' : esc(x.dst)) + ')' : '');
        if (nat && !x) state += ' · Frage das Gerät ab …';
        else if (nat && x.error) state += ' · <span class="err">' + esc(friendly(x.error)) + '</span>';
        else if (nat) {
            const [ip, p] = dstSplit(x.dst);
            state += x.dst ? UDPL.duplicates.some(d => d.ms + ':' + d.port === x.dst) ? ' · <span class="err">⚠ sendet an ' + esc(x.dst) + ' – Port doppelt</span>' : ' · ✓ sendet an ' + esc(x.dst) : ' · UDP noch nicht freigegeben';
            if (x.asleep) state += ' · 🔋 schläft, zum Eintragen aufwecken';
            if (x.listen) state += ' · Empfangsport ' + esc(x.listen);
            port = '<div class="row" style="width:100%"><select class="in auto" data-role="none" id="uip_' + id + '" aria-label="Miniserver" onchange="' + esc('rowMs(this,' + Q(t.id) + ',' + !!x.dst + ')') + '">' + [...new Set([ip || UDPL.ms, UDPL.ms].concat(UDPL.miniservers.map(m => m.ip)))].filter(a => a).map(a => '<option value="' + esc(a) + '"' + (a === (ip || UDPL.ms) ? ' selected' : '') + '>' + esc(((UDPL.miniservers.find(m => m.ip === a) || {}).name || 'IP') + ' (' + a + ')') + '</option>').join('') + '<option value="__other">Andere IP …</option></select><input class="in" style="width:90px" data-role="none" type="number" min="1" max="65535" id="upt_' + id + '" aria-label="UDP-Port" oninput="markPorts()" value="' + esc(p || (g => { const f = freePort(UDPL.ms, g); g.push(f); return f; })(given[UDPL.ms] = given[UDPL.ms] || [])) + '">' +
                (x.dst ? btn('Ändern', 'udpSet(' + Q(t.id) + ',null)', 'sm') : '') + '<label class="row" style="gap:7px;margin:0;cursor:pointer"><input type="checkbox" data-role="none" ' + (x.dst ? 'checked' : '') + ' onchange="' + esc('udpSet(' + Q(t.id) + ',this)') + '"> UDP aktiv</label><span class="err" id="updup_' + id + '" role="status"></span></div>';
        }
        return fItem(t, '<div class="line row"><div class="t" style="min-width:170px">' + esc(t.name) + (assignText(t) ? '<small>' + assignText(t) + '</small>' : '') + '<small>' + state + '</small>' + tsChip(t) + '</div>' +
            lxActs([nat ? dirBtn('in', '⬇ Eingänge', 'tplIn(' + Q(t.id) + ')', 'Virtueller UDP-Eingang: Werte vom Shelly zum Miniserver') : '', outs ? dirBtn('out', '⬇ Ausgänge', 'tplOut(' + Q(t.id) + ')', 'Virtueller HTTP-Ausgang: Befehle vom Miniserver zum Shelly') : '', outs || (t.dev && devAddr(t) && !t.dev.sleepy) ? btn('🧪 Testen', 'tpOpen(' + Q(t.id) + ',this)', 'sm') : '', btn('➕ Einzeln', 'lxSingle(' + Q(t.id) + ')', 'sm')]) + port + '</div>');
    };
    const some = list.find(t => t.dev && natOut(t) && localUrl(t.dev));
    return dirLegend('Werte über UDP', 'Befehle über HTTP') + (some ? '<p class="mut" style="margin-bottom:4px">Adresse des Shelly in den Ausgängen:</p>' + addrPick(some) : '') + list.map(row).join('') +
        '<div class="row" style="margin-top:14px">' + btn('↻ Geräte neu abfragen', 'udpLoad(true)', 'sm') + '</div>' +
        '<p class="mut" style="margin-top:10px">In Loxone Config: <b>Virtuelle Eingänge bzw. Ausgänge → Vordefinierte Geräte → Vorlage importieren</b>. ' + ('Erst „UDP aktiv“ anhaken (trägt IP und Port im Shelly ein), dann die Vorlage laden. Vorgeschlagene Ports bitte mit deinen UDP-Eingängen in Loxone abgleichen. ') + 'Kommt später etwas dazu, findest du es unter „Einzeln“ mit dem Hinweis „neu“.</p>';
}
async function tplIn(id) {
    const t = allItems().find(x => x.id === id);
    if (await tplFile('in_shelly', id)) tsMark(t, 'in');
    else return;
    try { seenSet(t, 'in', (await natRows(t, true)).map(r => r.check)); } catch (e) { /* only the "new" mark is missing */ }
}
async function tplOut(id) {
    const t = plainItem(allItems().find(x => x.id === id)), rows = outRows(t), od = outDev(t);
    if (od && (od.password || CFG.default_password)) msg('Achtung: Für das Gerät ist ein Passwort hinterlegt. Ohne Anmeldung lehnt es die Befehle ab.', false);
    if (!natOut(t)) { msg('Für dieses Gerät gibt es keine eigene Adresse.', false); return; }
    const a = s => '"' + esc(s).replace(/&#39;/g, "'") + '"';
    const xml = ['<?xml version="1.0" encoding="utf-8"?>', '<VirtualOut Title=' + a('Shelly ' + t.name + ' direkt') + ' Comment="LoxBerry Shelly Manager" Address=' + a(devAddr(t)) + ' CmdInit="" CloseAfterSend="true" CmdSep="">']
        .concat(rows.map(r => '\t<VirtualOutCmd Title=' + a(t.name + ' ' + r.label) + ' Comment="" CmdOnMethod="GET" CmdOn=' + a(r.on) + ' CmdOnHTTP="" CmdOnPost="" CmdOffMethod="GET" CmdOff=' + a(r.off) + ' CmdOffHTTP="" CmdOffPost="" Analog="' + (r.on.includes('<v>') ? 'true' : 'false') + '" Repeat="0" RepeatRate="0"/>'), ['</VirtualOut>', '']).join('\r\n');
    saveBlob(new Blob([xml], {type: 'application/xml'}), 'VO_Shelly_direkt_' + slug(t.id) + '.xml');
    seenSet(t, 'out', rows.map(r => r.on));
    tsMark(itemOf(id), 'out');
    tplRedraw();
}
async function tplFile(type, dev) {
    try {
        const r = await fetch('ajax.php?a=template', {method: 'POST', body: new URLSearchParams({type: type, dev: dev})});
        if (!(r.headers.get('Content-Type') || '').includes('xml')) { msg((await r.text()).replace(/^Fehler: /, ''), false); return false; }
        saveBlob(await r.blob(), ((r.headers.get('Content-Disposition') || '').match(/filename="([^"]+)"/) || [])[1] || 'Shelly.xml');
        return true;
    } catch (e) { msg(String(e), false); return false; }
}
function refCard() {
    const T = esc(CFG.topic || 'shelly'), ex = esc(LX.dev), tr = (a, b) => '<tr><td>' + a + '</td><td>' + b + '</td></tr>';
    const u = q => '<code>' + esc(apiPath()) + '?key=…&amp;dev=' + ex + '&amp;' + q + '</code>';
    return '<div class="x">' + details('lxref', 'Referenz für Fortgeschrittene', '<div class="scroll"><table class="tbl"><tr><th>Zweck</th><th>MQTT: <code>' + T + '/cmd/' + ex + '/…</code></th>' + (apiOn() ? '<th>HTTP (api.php)</th>' : '') + '</tr>' +
        [['Ein / Aus / Umschalten', '<code>switch/0</code> mit 1, 0, toggle', 'action=switch/0/on'], ['Ein für 60 s', '<code>switch/0</code> mit <code>1;60</code>', 'action=switch/0&amp;value=1&amp;timer=60'], ['Erster Ausgang', '<code>power</code> mit 1/0', 'power=&lt;v&gt;'], ['Dimmen', '<code>light/0/brightness</code>', 'action=light/0/brightness&amp;value=&lt;v&gt;'],
            ['Farbe', '<code>rgb/0/loxcolor</code> oder <code>color</code> (FF8800)', 'action=rgb/0/loxcolor&amp;value=&lt;v&gt;'], ['Licht als JSON', '<code>light/0</code> mit <code>{"on":true,"brightness":50,"transition":2000}</code>', ''], ['Rollladen', '<code>cover/0</code> mit open/close/stop', 'action=cover/0/open'], ['Position', '<code>cover/0/loxposition</code> (0 = offen), <code>position</code> (100 = offen)', 'action=cover/0/loxposition&amp;value=&lt;v&gt;'],
            ['Heizung', '<code>target</code>; BLU TRV auch <code>boost</code>, <code>valve</code>, <code>ext_temp</code>', 'target=&lt;v&gt;'], ['Zigbee', '<code>switch/2</code> (2. Kanal), <code>set/&lt;Eigenschaft&gt;</code>, <code>raw</code> (JSON)', 'action=switch/2&amp;value=1'], ['Virtuell', '<code>boolean/200</code>, <code>number/200</code>, <code>text/200</code>, <code>enum/200</code>, <code>button/200</code>', 'action=boolean/200&amp;value=1'], ['Neustart / Update', '<code>reboot</code>, <code>update</code>', 'reboot=1'],
            ['Wert lesen', '–', 'get=switch/0/power'], ['Alle Geräte', '<code>' + T + '/cmd/all/off</code> (on, off, open, close, stop, reboot, update)', '']].map(r => '<tr><td>' + r[0] + '</td><td>' + r[1] + '</td>' + (apiOn() ? '<td>' + (r[2] ? u(r[2]) : '') + '</td>' : '') + '</tr>').join('') + '</table></div>' +
        '<h3 style="margin:14px 0 6px">Status-Topics</h3><div class="scroll"><table class="tbl">' + tr('<code>' + T + '/&lt;ID&gt;/online</code>', '1/0 (Batteriegeräte: in den letzten 26 h gemeldet)') + tr('<code>…/switch/0/output</code>, <code>power</code>, <code>energy</code>', 'Zustand, W, Wh') + tr('<code>…/input/0/single_push</code> …', 'Impuls 1 → 0, nicht retained; Text in <code>…/input/0/event</code>') + tr('<code>' + T + '/ble_&lt;id&gt;/…</code>, <code>' + T + '/zb_&lt;id&gt;/…</code>', 'Bluetooth, Zigbee') + '</table></div><p class="mut">Quelle: <a href="https://shelly-api-docs.shelly.cloud/gen2/" target="_blank" rel="noopener">Shelly API-Dokumentation (Gen2+)</a></p>', 'card') + '</div>';
}

/* ------------------------------------------------------------------ Einstellungen */
function renderSettings() {
    const s = ['backup', 'log', 'updates', 'mqtt'].includes(SUB) ? SUB : 'general';
    $('sh-root').innerHTML = seg([['general', 'Allgemein'], ['updates', 'Updates' + (STATE.catalog_new ? ' (' + STATE.catalog_new + ')' : '')], ['mqtt', 'MQTT der Shellys'], ['backup', 'Sicherung'], ['log', 'Protokoll']], s, 'setTab') + '<div id="setb"></div>';
    ({general: drawGeneral, updates: renderUpdates, mqtt: renderMqtt, backup: renderBackup, log: renderLog})[s]();
}
function setTab(t) { SUB = t; renderSettings(); }
function drawGeneral() {
    const c = Object.assign({topic: 'shelly', poll_gen1_s: 10, poll_gen2_s: 60, autoscan_h: 24, ws_port: 8098, coiot: true, loglevel: 'INFO'}, CFG);
    const f = (k, ph = '', type = 'text') => '<input class="in" data-role="none" id="g_' + k + '" type="' + type + '" autocomplete="' + (type === 'password' ? 'new-password' : 'off') + '" value="' + esc(c[k] === undefined ? '' : c[k]) + '" placeholder="' + esc(ph) + '">';
    const cb = (k, on, t, js) => '<div class="row">' + sw(on, js || 'void 0', t).replace('<input', '<input id="g_' + k + '"') + '<span class="mut" style="flex:1;min-width:160px">' + t + '</span></div>';
    $('setb').innerHTML = '<div class="card"><h2>Allgemein</h2><div class="form" style="margin-top:10px">' +
        '<label>Passwort der Geräte</label><div>' + f('default_password', 'leer, wenn keines gesetzt ist', 'password') + '<div class="mut">Nur nötig, wenn deine Shellys mit einem Passwort geschützt sind.</div></div>' +
        '<label>Neue Geräte automatisch suchen</label>' + cb('autoscan', +c.autoscan_h > 0, 'Einmal am Tag, und wenn ein Gerät verschwindet') +
        '<label>Weitere Netze durchsuchen</label><div>' + f('scan_networks', 'z. B. 192.168.20.0/24') + '<div class="mut">Nur nötig, wenn Geräte in einem anderen Netz sind als der LoxBerry.</div></div>' +
        '<label>Friendly Names verwenden</label>' + cb('friendly_names', c.friendly_names, 'Statt der festen ID steht der Name in MQTT-Topics und MQTT-Befehlen, z. B. <code>' + esc(c.topic) + '/kueche_licht/…</code>').replace(/aria-label="[^"]*"/, 'aria-label="Friendly Names"') +
        '<label>Stil</label><div class="styles">' + STYLES.map(s => '<button type="button" data-role="none" class="sty s-' + (s[0] || 'std') + ((c.style || '') === s[0] ? ' on' : '') + '" aria-pressed="' + ((c.style || '') === s[0]) + '" onclick="setStyle(' + esc(Q(s[0])) + ')"><i><b></b><u></u></i><span>' + s[1] + '<small>' + s[2] + '</small></span></button>').join('') + '</div>' +
        '<label>Bilder des Herstellers</label>' + cb('pics', picsOn(), 'Produktbilder von shelly.cloud anzeigen. Sie werden nur verlinkt; dein Browser ruft sie dort ab und übermittelt dabei deine Internet-Adresse an Shelly. Aus (Standard) = eigene Symbole, keine Verbindung ins Internet.', "store('pics',this.checked?'1':'0')") +
        '<label>Expertenmodus</label>' + cb('expert', expert(), 'Zeigt technische Einstellungen und Details an', 'setExpert(this.checked)') + '</div>' +
        '<div class="x"><h3 style="margin:22px 0 10px">Experteneinstellungen</h3><div class="form"><label>HTTP-Schnittstelle (api.php)</label>' + cb('api_enabled', apiOn(), 'Befehle und Werte per HTTP mit API-Schlüssel', 'apiToggle()') + '<label class="apirow">API-Schlüssel</label><div class="row apirow">' + f('api_key') + btn('Neu erzeugen', "if(confirm('Mit einem neuen Schlüssel funktionieren bestehende Befehle erst nach Anpassung wieder. Fortfahren?'))$('g_api_key').value=Array.from(crypto.getRandomValues(new Uint8Array(12))).map(b=>b.toString(16).padStart(2,'0')).join('')", 'sm') + '</div><label>MQTT-Basis-Topic</label>' + f('topic', 'shelly') + '<label>Automatische Suche alle (h)</label>' + f('autoscan_h', '24', 'number') + '<label>Abfrage Gen1 alle (s)</label>' + f('poll_gen1_s', '10', 'number') + '<label>Vollabgleich ab Gen2 alle (s)</label>' + f('poll_gen2_s', '60', 'number') +
        '<label>CoIoT (Gen1)</label>' + cb('coiot', c.coiot, 'UDP 5683, Änderungen sofort übernehmen') + '<label>WebSocket-Port</label><div>' + f('ws_port', '8098 (0 = aus)', 'number') + '<div class="mut">Wirkt nach Neustart des Dienstes.</div></div><label>RPC-Befehle</label>' + cb('allow_rpc', c.allow_rpc, 'rpc/<Methode> über MQTT und api.php erlauben').replace('rpc/<Methode>', 'rpc/&lt;Methode&gt;') +
        '<label>Log-Level</label><select class="in" data-role="none" id="g_loglevel">' + ['DEBUG', 'INFO', 'WARNING', 'ERROR'].map(l => '<option' + (c.loglevel === l ? ' selected' : '') + '>' + l + '</option>').join('') + '</select>' +
        '<label>Eigener MQTT-Broker <span class="mut">(leer = LoxBerry)</span></label><div class="row">' + f('mqtt_host', 'Host') + f('mqtt_port', 'Port', 'number') + f('mqtt_user', 'Benutzer') + f('mqtt_pass', 'Passwort', 'password') + '</div></div></div>' +
        '<div class="row" style="margin-top:18px">' + btn('Speichern', 'saveGeneral()', 'pri') + '<span class="x">' + btn('Dienst neu starten', 'daemon("restart")') + '</span><span class="sp"></span><span class="mut">Version ' + esc(PLUGIN_VERSION) + '</span></div></div>';
    apiToggle();
}
function apiToggle() {
    document.querySelectorAll('.apirow').forEach(e => { e.style.display = $('g_api_enabled').checked ? '' : 'none'; }); }
async function saveGeneral() {
    const o = {};
    ['topic', 'default_password', 'scan_networks', 'autoscan_h', 'poll_gen1_s', 'poll_gen2_s', 'ws_port', 'loglevel', 'api_key', 'mqtt_host', 'mqtt_port', 'mqtt_user', 'mqtt_pass'].forEach(k => o[k] = $('g_' + k).value);
    ['friendly_names', 'api_enabled', 'coiot', 'allow_rpc'].forEach(k => o[k] = $('g_' + k).checked);
    o.autoscan_h = $('g_autoscan').checked ? Math.max(1, +o.autoscan_h || 24) : 0;
    if (o.friendly_names !== !!CFG.friendly_names && CFG.devices.length && !confirm('Damit ändern sich die MQTT-Topics und MQTT-Befehle deiner Geräte. Vorhandene Eingänge und Vorlagen in Loxone müssen neu eingerichtet werden. Fortfahren?')) return;
    if (await saveCfg({general: o})) { drawGeneral(); setTimeout(async () => { const r = await api('state'); if (r.ok) STATE = r.state || {}; }, 4500); }
}

/* ------------------------------------------------------------------ MQTT settings of all Shellys */
let MQ = null, MQSEL = {};
async function renderMqtt(again) {
    if (!MQ || again === true) {
        $('setb').innerHTML = '<div class="card">Frage alle Shellys ab …</div>';
        const r = await api('mqtt_list');
        if (SUB !== 'mqtt') return;
        if (!r.ok) { $('setb').innerHTML = '<div class="card err">' + esc(r.error) + '</div>'; return; }
        MQ = r;
        CFG.devices.forEach(d => { if (MQSEL[d.id] === undefined) MQSEL[d.id] = true; });
    }
    const b = MQ.broker, base = MQ.base || 'shellies', list = CFG.devices.filter(d => d.enabled), sub = base + '/#', g1 = list.some(d => d.gen === 1) && base !== 'shellies';
    const row = d => {
        const x = MQ.devices[d.id] || {error: 'keine Antwort'}, own = (x.prefix || '').startsWith(base + '/');
        return '<label class="line row" style="margin:0;cursor:pointer"><input type="checkbox" data-role="none" class="mqs" data-id="' + esc(d.id) + '" ' + (MQSEL[d.id] ? 'checked' : '') + ' onchange="MQSEL[this.dataset.id]=this.checked"><span class="t" style="min-width:190px">' + esc(d.name) + '<small>' +
            (x.error ? x.asleep ? '🔋 schläft – zum Ändern aufwecken' : '<span class="err">' + esc(friendly(x.error)) + '</span>' : x.enable ? esc(x.server) + ' · <code>' + esc(x.prefix) + '/…</code>' + (own ? '' : ' <span class="err">anderes Topic</span>') + (x.status ? '' : ' · <span class="err">Status aus</span>') : 'MQTT aus') + '</small></span>' +
            (x.error ? '' : '<span class="chip ' + (!x.enable ? '' : x.connected ? 'ok' : 'bad') + '">' + (!x.enable ? 'aus' : x.connected ? '✓ verbunden' : 'nicht verbunden') + '</span>') + '</label>';
    };
    const up = list.filter(d => (MQ.devices[d.id] || {}).connected).length;
    $('setb').innerHTML = '<div class="card"><div class="row"><div style="flex:1;min-width:220px"><h2>MQTT der Shellys</h2><div class="mut">Die Shellys senden dann selbst an den Broker. Hier stellst du alle gemeinsam ein.</div></div>' + btn('↻ Neu abfragen', 'renderMqtt(true)', 'sm') + '</div>' +
        '<div class="info" style="margin-top:12px"><b>Eine gemeinsame Subscription für alle:</b> <code>' + esc(sub) + '</code> ' + cp(sub) + ' <a class="btn sm" style="text-decoration:none" href="/admin/system/mqtt-gateway.cgi?form=subscriptions" target="_blank">Abonnements öffnen</a>' + (g1 ? '<div class="err">Gen1-Geräte senden immer unter <code>shellies/…</code>. Für sie zusätzlich <code>shellies/#</code> eintragen oder unten „shellies“ als Topic nehmen.</div>' : '') + '</div>' +
        '<h3 style="margin:14px 0 4px">Geräte (' + up + ' von ' + list.length + ' verbunden)</h3><label class="row" style="gap:8px;margin:0"><input type="checkbox" data-role="none" onchange="mqAll(this.checked)" ' + (list.every(d => MQSEL[d.id]) ? 'checked' : '') + '> alle anhaken</label>' + list.map(row).join('') + '</div>' +
        '<div class="card"><h2>Einstellungen für die angehakten Geräte</h2><div class="form" style="margin-top:10px"><label for="mq_server">Broker</label><input class="in" data-role="none" id="mq_server" value="' + esc((b.host || LB_IP || '') + ':' + (b.port || 1883)) + '">' +
        '<label>Anmeldung</label><div><label class="row" style="gap:8px;margin:0"><input type="checkbox" data-role="none" id="mq_lb" checked onchange="$(\'mq_own\').style.display=this.checked?\'none\':\'\'"> Zugangsdaten des LoxBerry verwenden' + (b.user ? ' (' + esc(b.user) + ')' : '') + '</label><div class="row" id="mq_own" style="display:none;margin-top:8px"><input class="in auto" data-role="none" id="mq_user" autocomplete="off" placeholder="Benutzer"><input class="in auto" data-role="none" id="mq_pass" type="password" autocomplete="new-password" placeholder="Passwort"></div></div>' +
        '<label for="mq_base">Gemeinsames Topic</label><div><input class="in" data-role="none" id="mq_base" value="' + esc(base) + '"><div class="mut">Gen2 und neuer. Daraus ergibt sich die gemeinsame Subscription.</div></div>' +
        '<label for="mq_naming">Name im Topic</label><select class="in" data-role="none" id="mq_naming"><option value="id">Gerätekennung, z. B. shellies/shelly1g3-a0b1c2d3e4f5</option><option value="name">Name, z. B. shellies/kueche_licht</option><option value="keep">unverändert lassen</option></select>' +
        '<label>Befehle über MQTT</label><div class="row">' + sw(true, 'void 0', 'Befehle über MQTT').replace('<input', '<input id="mq_control"') + '<span class="mut">Schalten per MQTT erlauben</span></div>' +
        '<label>Neustart</label><div class="row">' + sw(false, 'void 0', 'Neustart').replace('<input', '<input id="mq_reboot"') + '<span class="mut" style="flex:1">Geräte gleich neu starten, damit es wirkt (Ausgänge können kurz schalten)</span></div></div>' +
        '<div class="row" style="margin-top:16px">' + btn('Auf Geräte übertragen', 'mqApply(true)', 'pri') + btn('MQTT ausschalten', 'mqApply(false)', 'red') + '</div><p class="mut" style="margin-top:10px">Die Zugangsdaten werden im Shelly gespeichert. Gen1: MQTT und Shelly-Cloud gehen nicht gleichzeitig. Das Plugin selbst braucht diese Einstellungen nicht, es fragt die Geräte direkt ab.</p></div>';
}
function mqAll(on) { document.querySelectorAll('.mqs').forEach(c => { c.checked = on; MQSEL[c.dataset.id] = on; }); }
async function mqApply(on) {
    const ids = [...document.querySelectorAll('.mqs')].filter(c => c.checked).map(c => c.dataset.id), re = $('mq_reboot').checked;
    if (!ids.length) { msg('Bitte mindestens ein Gerät anhaken.', false); return; }
    if (!confirm((on ? 'MQTT-Einstellungen auf ' + ids.length + ' Gerät(e) übertragen? Vorhandene MQTT-Einstellungen dieser Geräte (z. B. für Home Assistant) werden ersetzt.' : 'MQTT bei ' + ids.length + ' Gerät(en) ausschalten?') + (re ? ' Die Geräte starten danach neu.' : '') + ' Fortfahren?')) return;
    const base = $('mq_base').value.trim().replace(/^\/+|\/+$/g, '') || 'shellies';
    msg('Übertrage …', true);
    const r = await api('mqtt_set', {}, {devices: ids, enable: on, reboot: re, server: $('mq_server').value.trim(), lbauth: $('mq_lb').checked, user: $('mq_user').value.trim(), password: $('mq_pass').value, base: base, naming: $('mq_naming').value, control: $('mq_control').checked});
    if (!r.ok) { msg(friendly(r.error), false); return; }
    const res = Object.entries(r.results), bad = res.filter(e => !e[1].ok), rs = res.filter(e => e[1].ok && e[1].restart);
    const name = id => (CFG.devices.find(d => d.id === id) || {name: id}).name;
    if (on) await saveCfg({general: {mq_base: base}});
    msg((res.length - bad.length) + ' Gerät(e) eingestellt' + (bad.length ? ', nicht möglich: ' + bad.map(e => name(e[0]) + ' (' + friendly(e[1].error) + ')').join(', ') : '') + (rs.length ? '. Neustart nötig: ' + rs.map(e => name(e[0])).join(', ') : ''), !bad.length);
    if (rs.length && confirm('Damit es wirkt, müssen ' + rs.length + ' Gerät(e) neu starten. Jetzt neu starten?')) for (const e of rs) await api('send', {__post: 1, dev: e[0], cmd: 'reboot', payload: ''});
    setTimeout(() => { if (SUB === 'mqtt') renderMqtt(true); }, 2500);
}

/* ------------------------------------------------------------------ Updates: new devices and API of the manufacturer */
let CATA = null;
async function renderUpdates() {
    $('setb').innerHTML = '<div class="card">Lade …</div>';
    const r = await api('catalog');
    if (SUB !== 'updates') return;
    if (!r.ok) { $('setb').innerHTML = '<div class="card err">' + esc(r.error) + '</div>'; return; }
    CATA = r.catalog;
    drawUpdates();
}
function drawUpdates() {
    const c = CATA, n = c.new, dv = Object.entries(n.devices), bl = Object.entries(n.blu), co = Object.entries(n.components), any = dv.length + bl.length + co.length || n.api;
    const link = p => p ? ' <a href="https://shelly-api-docs.shelly.cloud' + esc(p) + '" target="_blank" rel="noopener noreferrer">Beschreibung ↗</a>' : '';
    const days = CFG.catalog_days === undefined ? 0 : +CFG.catalog_days;
    $('setb').innerHTML = '<div class="card"><div class="row"><div style="flex:1;min-width:220px"><h2>Neue Geräte und API</h2><div class="mut">Vergleicht den Gerätekatalog des Plugins mit der Dokumentation des Herstellers.</div></div>' + btn('🔍 Jetzt prüfen', 'cataCheck()', 'pri big') + '</div>' +
        '<div class="vals" style="margin-top:12px">' + val('API-Stand', esc(c.api || '–')) + val('Geräte im Katalog', c.devices) + val('API-Komponenten', c.components) + val('Letzte Prüfung', c.checked ? 'vor ' + ago(c.checked) : 'noch nie') + '</div>' +
        (c.error ? '<p class="err">Letzter Versuch: ' + esc(c.error) + '</p>' : '') +
        (any ? '<div class="info" style="margin-top:12px"><b>Neu beim Hersteller</b>' + (n.api ? '<div>API-Version ' + esc(n.api) + ' (bisher ' + esc(c.api || '–') + ') <a href="https://shelly-api-docs.shelly.cloud/gen2/changelog" target="_blank" rel="noopener noreferrer">Änderungen ↗</a></div>' : '') +
            dv.concat(bl).map(e => '<div>' + (e[1].battery ? '🔋 ' : '📶 ') + esc(e[1].title) + (e[1].gen ? ' · Generation ' + esc(e[1].gen) : '') + link(e[1].path) + '</div>').join('') + co.map(e => '<div>🧩 Komponente ' + esc(e[0]) + '</div>').join('') +
            '<div class="row" style="margin-top:10px">' + btn('Übernehmen', 'cataApply()', 'pri') + '<span class="mut" style="flex:1;min-width:200px">Neue Geräte werden danach richtig benannt, Batteriegeräte erkannt und neue Komponenten schaltbar.</span></div></div>' : c.checked ? '<p><span class="chip ok">✓ Alles aktuell</span></p>' : '') +
        (c.added.length ? '<p class="mut">Per Update ergänzt: ' + esc(c.added.join(', ')) + '</p>' : '') +
        '<div class="form" style="margin-top:16px"><label for="cdays">Regelmäßig prüfen</label><select class="in auto" data-role="none" id="cdays" onchange="saveCfg({general:{catalog_days:+this.value}})">' + [[0, 'Aus (nur mit „Jetzt prüfen“)'], [1, 'Täglich'], [7, 'Wöchentlich'], [30, 'Monatlich']].map(o => '<option value="' + o[0] + '"' + (o[0] === days ? ' selected' : '') + '>' + o[1] + '</option>').join('') + '</select>' +
        '<label>Automatisch übernehmen</label><div class="row">' + sw(!!CFG.catalog_auto, 'saveCfg({general:{catalog_auto:this.checked}})', 'Automatisch übernehmen') + '<span class="mut" style="flex:1">Neues ohne Nachfrage in den Katalog aufnehmen</span></div></div>' +
        '<p class="mut" style="margin-top:12px">Abgefragt wird nur shelly-api-docs.shelly.cloud, und nur wenn du „Jetzt prüfen“ klickst oder oben eine regelmäßige Prüfung einschaltest. Dabei sieht der Hersteller wie bei jedem Seitenabruf die Internet-Adresse deines LoxBerry; Daten über dich oder deine Geräte werden nicht gesendet. Das Programm selbst wird dadurch nicht verändert – dafür gibt es neue Plugin-Versionen.</p></div>';
}
async function cataRun(a, wait, done) {
    msg(wait, true);
    const r = await api(a, {__post: 1});
    if (!r.ok) { msg(friendly(r.error), false); return; }
    CATA = r.catalog; msg(done(CATA), true);
    STATE.catalog_new = ['devices', 'blu', 'components'].reduce((s, g) => s + Object.keys(CATA.new[g]).length, 0) + (CATA.new.api ? 1 : 0);
    if (SUB === 'updates') renderSettings();
}
function cataCheck() { return cataRun('catalog_check', 'Frage den Hersteller …', () => 'Prüfung fertig'); }
function cataApply() { return cataRun('catalog_apply', 'Übernehme …', () => 'Katalog aktualisiert'); }

/* ------------------------------------------------------------------ Backup */
function fmtSize(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB'; }
function fmtTs(ts) { return ts ? new Date(ts * 1000).toLocaleString() : '–'; }
function renderBackup() {
    $('setb').innerHTML =
        '<div class="card"><h2>Backup erstellen</h2><div class="row">' +
        '<button class="btn pri" data-role="none" onclick="location.href=\'ajax.php?a=backup&type=config\'">Einstellungen herunterladen</button>' +
        '<button class="btn" data-role="none" onclick="msg(\'Komplett-Backup wird erstellt (liest die Einstellungen aller erreichbaren Geräte) …\',true);location.href=\'ajax.php?a=backup&type=full\'">Komplett-Backup herunterladen</button></div>' +
        '<p class="mut"><b>Einstellungen</b>: Geräte, Bluetooth-Geräte, Passwörter, Plugin-Einstellungen. <b>Komplett</b>: zusätzlich die ausgelesene Konfiguration jedes erreichbaren Shelly (als JSON zum Nachschlagen). ' +
        'Beide enthalten den API-Schlüssel und ggf. Passwörter der Geräte – Datei sicher aufbewahren. ' +
        'Ein Einstellungs-Backup wird außerdem täglich automatisch erstellt (die letzten 14 bleiben erhalten).</p></div>' +
        '<div class="card"><h2>Wiederherstellen</h2><div class="row"><input type="file" data-role="none" id="rfile" accept=".zip">' +
        '<select class="in" data-role="none" id="rmode" style="width:auto;max-width:none"><option value="all">alles im Backup</option><option value="config">nur Einstellungen</option></select>' +
        '<button class="btn pri" data-role="none" onclick="restoreUpload()">Wiederherstellen</button></div>' +
        '<p class="mut">Die aktuellen Einstellungen werden ersetzt; der Dienst startet dabei neu.</p></div>' +
        '<div class="card"><h2>Gespeicherte Backups auf dem LoxBerry</h2><div id="blist">Lade …</div></div>' +
        '<div class="card"><h2>Sicherungsziel (PC, NAS, USB-Stick)</h2><div id="btarget">Lade …</div></div>';
    loadBackups();
}
async function loadBackups() {
    const r = await api('backups');
    if (!r.ok) { document.getElementById('blist').textContent = 'Fehler: ' + r.error; return; }
    const row = (b, src) => '<tr><td>' + esc(b.name) + '</td><td>' + fmtTs(b.ts) + '</td><td>' + fmtSize(b.size) + '</td><td>' +
        '<button class="btn sm" data-role="none" onclick="location.href=\'ajax.php?a=backup_stored&name=' + encodeURIComponent(b.name) + (src ? '&src=target' : '') + '\'">Download</button>' +
        '<button class="btn sm" data-role="none" onclick="restoreStored(\'' + esc(b.name) + '\',\'' + src + '\')">Wiederherstellen</button>' +
        (src ? '' : '<button class="btn sm red" data-role="none" onclick="delBackup(\'' + esc(b.name) + '\')">✕</button>') + '</td></tr>';
    const tbl = (list, src) => list.length ? '<table class="tbl"><tr><th>Datei</th><th>Datum</th><th>Größe</th><th></th></tr>' + list.map(b => row(b, src)).join('') + '</table>'
        : '<p class="mut">Keine Backups vorhanden.</p>';
    document.getElementById('blist').innerHTML = tbl(r.backups, '');
    const t = r.target || {}, st = t.status || {};
    document.getElementById('btarget').innerHTML =
        '<div class="form"><label>Ordner</label><div class="row" style="margin:0"><input class="in" data-role="none" id="tpath" value="' + esc(t.path) + '" placeholder="z. B. …/system/storage/smb/192.168.1.10/Backup" style="flex:1">' +
        '<button class="btn" data-role="none" onclick="findTargets()">Suchen</button></div><label></label><div id="tlist"></div>' +
        '<label>Art</label><select class="in" data-role="none" id="tkind" style="width:auto;max-width:none"><option value="config"' + (t.kind !== 'full' ? ' selected' : '') + '>Einstellungen</option><option value="full"' + (t.kind === 'full' ? ' selected' : '') + '>Komplett</option></select>' +
        '<label>Aufbewahren</label><div><input class="in" data-role="none" id="tkeep" type="number" min="1" max="365" value="' + esc(t.keep || 30) + '" style="width:80px"> Backups</div></div>' +
        '<div class="row"><button class="btn" data-role="none" onclick="targetTest()">Schreibtest</button><button class="btn pri" data-role="none" onclick="targetSave()">Speichern</button>' +
        '<button class="btn" data-role="none" onclick="targetSave(true)">Ausschalten</button>' + (t.path ? '<button class="btn" data-role="none" onclick="targetNow()">Jetzt sichern</button>' : '') + '</div>' +
        (t.path ? '<p class="mut">' + (t.error ? '<span style="color:#c62828">' + esc(t.error) + '</span>' : esc(t.info || '')) + '<br>Letzte erfolgreiche Sicherung: ' + fmtTs(st.last_ok) +
            (st.ok === false && st.error ? ' – <span style="color:#c62828">letzter Versuch fehlgeschlagen: ' + esc(st.error) + '</span>' : '') + '</p>' + tbl(t.files || [], 'target') : '') +
        '<p class="mut">Netzwerkfreigaben (PC/NAS) bindest du in LoxBerry unter <b>Netzwerkfreigaben</b> ein, USB-Sticks erscheinen automatisch. ' +
        'Das Plugin sichert einmal täglich dorthin und löscht ältere Backups über der eingestellten Anzahl. Nicht eingehängte Freigaben werden erkannt – es wird nie auf die SD-Karte geschrieben.</p>';
}
async function findTargets() {
    const r = await api('backup_targets'), el = document.getElementById('tlist');
    if (!r.ok) { el.textContent = 'Fehler: ' + r.error; return; }
    el.innerHTML = r.targets.length ? r.targets.map(t => '<div class="row" style="margin:2px 0"><button class="btn" data-role="none" ' + (t.mounted && t.writable ? '' : 'disabled') +
        ' onclick="document.getElementById(\'tpath\').value=' + esc(JSON.stringify(t.path)) + '">Übernehmen</button> ' + esc(t.label) +
        ' <span class="mut">' + esc(t.path) + (t.mounted ? '' : ' – nicht eingehängt') + (t.writable ? '' : ' – nicht beschreibbar') + '</span></div>').join('')
        : '<span class="mut">Keine Freigaben oder Datenträger gefunden (Basis: ' + esc(r.storage_dir) + ').</span>';
}
async function targetTest() {
    const r = await api('backup_target_test', {__post: 1, path: document.getElementById('tpath').value});
    msg(r.ok ? 'Schreibtest erfolgreich: ' + r.info + (r.free ? ', frei: ' + fmtSize(r.free) : '') : 'Fehler: ' + r.error, r.ok);
}
async function targetSave(off) {
    const r = await api('backup_target_save', {__post: 1, path: off ? '' : document.getElementById('tpath').value,
        kind: document.getElementById('tkind').value, keep: document.getElementById('tkeep').value});
    msg(r.ok ? (r.path ? 'Sicherungsziel gespeichert: ' + r.path : 'Sicherungsziel ausgeschaltet') : 'Fehler: ' + r.error, r.ok);
    if (r.ok) { CFG = (await api('get')).cfg || CFG; loadBackups(); }
}
async function targetNow() {
    msg('Sichere …', true);
    const r = await api('backup_target_now', {__post: 1});
    msg(r.ok ? 'Gesichert: ' + r.file : 'Fehler: ' + r.error, r.ok);
    loadBackups();
}
async function delBackup(name) {
    if (!confirm('Backup „' + name + '“ löschen?')) return;
    const r = await api('backup_delete', {__post: 1, name: name});
    msg(r.ok ? 'Gelöscht' : 'Fehler: ' + r.error, r.ok);
    loadBackups();
}
function restoreDone(r) {
    msg(r.ok ? 'Wiederhergestellt: ' + r.restored + ' Dateien (' + (r.kind === 'full' ? 'Komplett' : 'Einstellungen') + '-Backup vom ' + String(r.created || '').replace('T', ' ') + ')' : 'Fehler: ' + r.error, r.ok);
    if (r.ok) setTimeout(load, 1500);
}
async function restoreStored(name, src) {
    const mode = document.getElementById('rmode').value;
    if (!confirm('„' + name + '“ wiederherstellen (' + (mode === 'config' ? 'nur Einstellungen' : 'alles') + ')? Die aktuellen Einstellungen werden ersetzt.')) return;
    msg('Stelle wieder her …', true);
    restoreDone(await api('restore', {__post: 1, name: name, src: src, mode: mode}));
}
async function restoreUpload() {
    const f = document.getElementById('rfile').files[0], mode = document.getElementById('rmode').value;
    if (!f) { msg('Bitte eine Backup-Datei auswählen', false); return; }
    if (!confirm('„' + f.name + '“ wiederherstellen (' + (mode === 'config' ? 'nur Einstellungen' : 'alles') + ')? Die aktuellen Einstellungen werden ersetzt.')) return;
    const fd = new FormData(); fd.append('file', f); fd.append('mode', mode);
    msg('Lade hoch und stelle wieder her …', true);
    let r;
    try { r = await (await fetch('ajax.php?a=restore', {method: 'POST', body: fd})).json(); } catch (e) { r = {ok: false, error: String(e)}; }
    restoreDone(r);
}

/* ------------------------------------------------------------------ Protokoll */
async function renderLog() {
    const run = DAEMON === 'running';
    $('setb').innerHTML = '<div class="card"><div class="row" style="margin-bottom:10px"><span class="chip ' + (run ? 'ok' : 'bad') + '">' + (run ? 'Dienst läuft' : 'Dienst gestoppt') + '</span><span class="sp"></span>' + btn('Aktualisieren', 'renderLog()', 'sm') + (run ? btn('Neu starten', 'daemon("restart")', 'sm') + btn('Stoppen', 'if(confirm("Dienst stoppen? Es werden dann keine Werte mehr übertragen."))daemon("stop")', 'sm red') : btn('Starten', 'daemon("start")', 'sm pri')) + '</div><pre class="log" id="logp">Lade …</pre></div>';
    const r = await api('log'), p = $('logp');
    if (!p) return;
    p.textContent = r.ok ? r.log : r.error;
    p.scrollTop = p.scrollHeight;
}

load();
if (TAB === 'overview') setInterval(refreshState, 5000);
