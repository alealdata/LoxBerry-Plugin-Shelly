<?php
// AJAX backend of the Shelly Manager web UI (LoxBerry admin area, protected by LoxBerry login)
require_once "common.php";
header('Content-Type: application/json; charset=utf-8');

@set_time_limit(330);   // slow CLI calls on small Raspberry models

function out($a) {
    echo json_encode($a, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

function req($k, $def = '') {
    return isset($_REQUEST[$k]) && is_string($_REQUEST[$k]) ? $_REQUEST[$k] : $def;
}

function sh_download_file($path, $name, $delete = false) {
    if ($delete) ignore_user_abort(true);   // delete the temp file even if the browser cancels the download
    header('Content-Type: application/zip');
    header('Content-Disposition: attachment; filename="' . basename($name) . '"');
    header('Content-Length: ' . filesize($path));
    readfile($path);
    if ($delete) @unlink($path);
    exit;
}

$a = req('a');
$cfg = sh_config();
$state = sh_state();

// everything that changes something must be a POST request (no cross-site GET)
$readonly = array('get', 'state', 'scan_status', 'raw', 'ble_script_status', 'zigbee_status', 'template', 'backup', 'backup_stored',
                  'backups', 'backup_targets', 'miniservers', 'udp_list', 'udp_values', 'catalog', 'action_list', 'fw_list', 'mqtt_list', 'mqtt_rows', 'mqtt_subs', 'mqtt_stamp', 'fw_check_all', 'log', 'mqttinfo');
if (!in_array($a, $readonly, true) && $_SERVER['REQUEST_METHOD'] !== 'POST') out(array('ok' => false, 'error' => 'POST erforderlich'));

switch ($a) {
case 'get':
    $hb = LBPLOGDIR . '/heartbeat';         // written every 10 s by the daemon: no shell needed while it is fresh
    $st = is_file($hb) && time() - (int)@filemtime($hb) < 30 ? 'running' : sh_daemon('status');
    // self-healing: containers without cron/boot scripts -> start the daemon when the UI is opened
    // (at most once per minute; a manual stop in the log tab sets a marker that prevents this)
    $mark = LBPLOGDIR . '/autostart.ts';
    if ($st !== 'running' && !file_exists(LBPLOGDIR . '/stopped_by_user') && time() - (int)@filemtime($mark) > 60) {
        @touch($mark);
        sh_daemon('start');
        $st = sh_daemon('status');
    }
    out(array('ok' => true, 'cfg' => $cfg, 'state' => $state, 'daemon' => $st,
              'stale' => empty($state['ts']) || time() - $state['ts'] > 60));

case 'state':
    out(array('ok' => true, 'state' => $state, 'cfg' => $cfg));     // names may have been taken over from the devices

case 'save':
    // body: {"devices":[...]} and/or {"ble":[...]} and/or {"general":{...}}
    $in = json_decode(file_get_contents('php://input'), true);
    if (!is_array($in)) out(array('ok' => false, 'error' => 'Ungültige Daten'));
    // unreadable configuration: never overwrite it with the defaults
    if (file_exists(SH_CFG) && filesize(SH_CFG) > 0 && !is_array(json_decode((string)@file_get_contents(SH_CFG), true)))
        out(array('ok' => false, 'error' => 'Die Konfigurationsdatei ist beschädigt. Bitte unter Einstellungen → Sicherung eine Sicherung zurückspielen.'));
    if (isset($in['devices']) && is_array($in['devices'])) {
        $devs = array(); $ids = array(); $macs = array();
        foreach ($in['devices'] as $d) {
            if (!is_array($d)) continue;
            $d = array_merge(array('id' => '', 'name' => '', 'ip' => '', 'mac' => '', 'gen' => 0, 'model' => '', 'app' => '', 'product' => '', 'host' => '', 'channels' => array(),
                                   'user' => 'admin', 'password' => '', 'sleepy' => false, 'enabled' => true), $d);
            $id = sh_slug($d['id'] !== '' ? $d['id'] : $d['name']);
            if ($id === '' || in_array($id, array('all', 'cmd', 'plugin', 'zigbee')) || preg_match('/^(ble|zb)_/', $id) || isset($ids[$id]))
                out(array('ok' => false, 'error' => 'Doppelte, leere oder reservierte ID: ' . $id));
            $ids[$id] = 1;
            $mac = preg_replace('/[^0-9A-F]/', '', strtoupper((string)$d['mac']));
            if ($mac !== '' && isset($macs[$mac])) out(array('ok' => false, 'error' => 'Gerät doppelt: ' . $mac));
            if ($mac !== '') $macs[$mac] = 1;
            $ip = trim((string)$d['ip']);
            if ($ip !== '' && !preg_match('/^[A-Za-z0-9.-]{1,100}(:\d{1,5})?$/', $ip)) out(array('ok' => false, 'error' => 'Ungültige Adresse: ' . $ip));
            $ch = array();
            foreach (is_array($d['channels']) ? $d['channels'] : array() as $k => $v)
                if (preg_match('#^[a-z0-9]+/\d+$#', (string)$k) && is_string($v) && trim($v) !== '') $ch[$k] = trim($v);
            $devs[] = array('channels' => $ch, 'id' => $id, 'name' => trim((string)$d['name']) ?: $id, 'ip' => $ip, 'mac' => $mac, 'gen' => intval($d['gen']),
                'model' => (string)$d['model'], 'app' => (string)$d['app'], 'product' => (string)$d['product'], 'host' => preg_replace('/[^a-z0-9-]/', '', strtolower((string)$d['host'])),
                'user' => trim((string)$d['user']) ?: 'admin', 'password' => (string)$d['password'],
                'sleepy' => !empty($d['sleepy']), 'enabled' => !empty($d['enabled']));
        }
        $cfg['devices'] = $devs;
    }
    if (isset($in['ble']) && is_array($in['ble'])) {
        $ble = array();
        foreach ($in['ble'] as $b) {
            if (!is_array($b)) continue;
            $addr = preg_replace('/[^0-9a-f]/', '', strtolower((string)(isset($b['addr']) ? $b['addr'] : '')));
            $key = preg_replace('/[^0-9a-f]/', '', strtolower((string)(isset($b['key']) ? $b['key'] : '')));
            if (strlen($addr) !== 12) out(array('ok' => false, 'error' => 'Ungültige Bluetooth-Adresse'));
            if ($key !== '' && strlen($key) !== 32) out(array('ok' => false, 'error' => 'Der Schlüssel muss 32 Hex-Zeichen haben'));
            $ble[$addr] = array('addr' => $addr, 'id' => sh_slug(isset($b['id']) ? $b['id'] : ''), 'name' => trim((string)(isset($b['name']) ? $b['name'] : '')),
                                'key' => $key, 'enabled' => !empty($b['enabled']));
        }
        $cfg['ble'] = array_values($ble);
    }
    if (isset($in['general']) && is_array($in['general'])) {
        $g = $in['general'];
        foreach (array('topic', 'loglevel', 'mqtt_host', 'mqtt_user', 'mqtt_pass', 'api_key', 'default_password', 'scan_networks', 'z2m_base', 'z2m_filter', 'udp_ms', 'style', 'mq_base', 'lox_user', 'lox_pass') as $k)
            if (isset($g[$k])) $cfg[$k] = $k === 'default_password' || $k === 'lox_pass' ? (string)$g[$k] : trim((string)$g[$k]);
        foreach (array('poll_gen1_s', 'poll_gen2_s', 'mqtt_port', 'ws_port', 'autoscan_h', 'catalog_days') as $k)
            if (isset($g[$k])) $cfg[$k] = max(0, intval($g[$k]));
        foreach (array('friendly_names', 'api_enabled', 'catalog_auto', 'coiot', 'allow_rpc', 'z2m_enabled') as $k)
            if (isset($g[$k])) $cfg[$k] = !empty($g[$k]);
        if (isset($g['loxone_ports']) && is_array($g['loxone_ports'])) {      // {ip: {port: [titles]}} read from a Loxone project by the browser
            $lp = array();
            foreach ($g['loxone_ports'] as $ip => $ports) {
                if (!filter_var($ip, FILTER_VALIDATE_IP) || !is_array($ports)) continue;
                foreach ($ports as $port => $titles) {
                    if (intval($port) < 1 || intval($port) > 65535 || !is_array($titles)) continue;
                    $lp[$ip][(string)intval($port)] = array_slice(array_map(function ($t) { return substr(is_string($t) ? $t : '', 0, 120); }, array_values($titles)), 0, 30);
                }
            }
            foreach ($lp as $ip => $ports) $lp[$ip] = (object)$ports;
            $cfg['loxone_ports'] = (object)$lp;
        }
        if (isset($g['loxone_inputs']) && is_array($g['loxone_inputs'])) {    // {ip: [names of the virtual inputs]}
            $li = array();
            foreach ($g['loxone_inputs'] as $ip => $names) {
                if (!filter_var($ip, FILTER_VALIDATE_IP) || !is_array($names)) continue;
                $li[$ip] = array_slice(array_values(array_filter(array_map(function ($t) { return is_string($t) ? substr($t, 0, 120) : ''; }, $names))), 0, 1000);
            }
            $cfg['loxone_inputs'] = (object)$li;
        }
        foreach (array('lox_rooms', 'lox_cats') as $k)
            if (isset($g[$k]) && is_array($g[$k]))
                $cfg[$k] = array_slice(array_values(array_filter(array_map(function ($t) { return is_string($t) ? substr($t, 0, 120) : ''; }, $g[$k]))), 0, 500);
        if (isset($g['meta']) && is_array($g['meta'])) {          // room, category, own name per device
            $mt = array();
            foreach ($g['meta'] as $k => $m) {
                if (!preg_match('/^[sbz]_[A-Za-z0-9_-]{1,60}$/', (string)$k) || !is_array($m)) continue;
                $e = array();
                if (isset($m['model']) && is_string($m['model']) && preg_match('/^[A-Z0-9-]{4,30}$/', $m['model'])) $e['model'] = $m['model'];
                if (!empty($m['nomodel'])) $e['nomodel'] = true;
                foreach (array('room', 'cat', 'alias') as $f) if (isset($m[$f]) && is_string($m[$f]) && $m[$f] !== '') $e[$f] = substr($m[$f], 0, 120);
                if (isset($m['oname']) && is_string($m['oname'])) $e['oname'] = substr($m['oname'], 0, 120);     // "" = the device had no name
                if (!empty($m['orig'])) $e['orig'] = true;
                foreach (array('names', 'nalias') as $f) {          // names of channels and values
                    if (!isset($m[$f]) || !is_array($m[$f])) continue;
                    foreach ($m[$f] as $nk => $nv)
                        if (preg_match('#^[A-Za-z0-9_/-]{1,80}$#', (string)$nk) && is_string($nv) && trim($nv) !== '') $e[$f][$nk] = substr(trim($nv), 0, 120);
                }
                if ($e) $mt[$k] = $e;
            }
            $cfg['meta'] = (object)$mt;
        }
        if (isset($g['mq_subs']) && is_array($g['mq_subs'])) {         // which values the MQTT gateway subscribes to
            $ms = $g['mq_subs'];
            $sub = array('mode' => isset($ms['mode']) && $ms['mode'] === 'pick' ? 'pick' : 'all', 'src' => isset($ms['src']) && $ms['src'] === 'shelly' ? 'shelly' : 'plugin', 'v' => 2, 'sel' => array());
            foreach (array('plugin', 'shelly') as $s) {
                $sub['sel'][$s] = array();
                foreach (isset($ms['sel'][$s]) && is_array($ms['sel'][$s]) ? $ms['sel'][$s] : array() as $id => $vals) {
                    if (!preg_match('/^[A-Za-z0-9_-]{1,80}$/', (string)$id) || !is_array($vals)) continue;
                    $l = array();
                    foreach ($vals as $k => $t)
                        if (preg_match('#^[^\s\#+]{1,400}$#u', (string)$k) && is_string($t) && preg_match('#^[^\s\#+]{0,400}$#u', $t)) $l[(string)$k] = $t;
                    if ($l) $sub['sel'][$s][(string)$id] = (object)$l;
                }
                $sub['sel'][$s] = (object)$sub['sel'][$s];
            }
            $cfg['mq_subs'] = $sub;
        }
        if (isset($cfg['udp_ms']) && !preg_match('/^[A-Za-z0-9.-]{1,100}$/', $cfg['udp_ms'])) $cfg['udp_ms'] = '1';
        if (isset($cfg['style']) && !in_array($cfg['style'], array('', 'loxone', 'shelly'), true)) $cfg['style'] = '';
        if (isset($cfg['mq_base']) && !preg_match('#^[A-Za-z0-9_/-]{1,60}$#', $cfg['mq_base'])) $cfg['mq_base'] = 'shellies';
        $cfg['topic'] = sh_slug($cfg['topic']) ?: 'shelly';
        if (isset($cfg['z2m_base']) && preg_match('/[#+\s]/', $cfg['z2m_base'])) out(array('ok' => false, 'error' => 'Ungültiges Zigbee2MQTT-Topic'));
        if (!empty($cfg['z2m_enabled']) && isset($cfg['z2m_base']) && trim($cfg['z2m_base'], '/') === $cfg['topic'])
            out(array('ok' => false, 'error' => 'Zigbee2MQTT- und Plugin-Topic müssen verschieden sein'));
    }
    if (empty($cfg['api_key'])) $cfg['api_key'] = bin2hex(random_bytes(12));
    if (!sh_save_config($cfg)) out(array('ok' => false, 'error' => 'Konfiguration konnte nicht gespeichert werden'));
    out(array('ok' => true, 'cfg' => $cfg));

case 'send':
    $cmd = req('cmd');
    if (!preg_match('#^[A-Za-z0-9_/.]+$#', $cmd)) out(array('ok' => false, 'error' => 'Ungültiger Befehl'));
    out(sh_cli('send', array('dev' => req('dev'), 'cmd' => $cmd, 'payload' => req('payload'))));

case 'raw':
    $t = req('type');
    out(sh_cli('raw', array('dev' => req('dev'), 'type' => in_array($t, array('status', 'settings', 'info', 'methods')) ? $t : 'status')));

/* ---- search ---- */
case 'scan':
    $s = json_decode((string)@file_get_contents(LBPLOGDIR . '/scan.json'), true);
    if (is_array($s) && !empty($s['running']) && time() - $s['ts'] < 15) out(array('ok' => true, 'already' => true));
    @file_put_contents(LBPLOGDIR . '/scan.json', json_encode(array('running' => true, 'done' => 0, 'total' => 0, 'found' => array(), 'ts' => time())));
    exec('LBHOMEDIR=' . escapeshellarg(LBHOMEDIR) . ' nohup python3 ' . escapeshellarg(SH_PY) . ' scan ' .
         escapeshellarg('--filter=' . req('net')) . ' > /dev/null 2>&1 &');
    out(array('ok' => true));

case 'longscan':        // battery devices: keep listening for up to 36 h (done by the daemon)
    out(sh_cli('longscan', array('key' => (string)max(0, min(36, intval(req('hours')))))));

case 'scan_status':
    $s = json_decode((string)@file_get_contents(LBPLOGDIR . '/scan.json'), true);
    if (is_array($s) && !empty($s['running']) && time() - $s['ts'] > 60) { $s['running'] = false; $s['error'] = 'Suche abgebrochen'; }
    out(array('ok' => true, 'scan' => is_array($s) ? $s : null));

case 'probe':
    out(sh_cli('probe', array('filter' => req('ip'))));

case 'connect':
    out(sh_cli('connect', array('dev' => req('dev'), 'filter' => req('host'), 'type' => req('force') === '1' ? 'force' : '')));

/* ---- Bluetooth / BTHome ---- */
case 'ble_discover':
    out(sh_cli('ble-discover', array('dev' => req('dev'), 'seconds' => max(10, min(90, intval(req('seconds', '30')))))));

case 'ble_add':
    out(sh_cli('ble-add', array('dev' => req('dev'), 'addr' => req('addr'), 'name' => req('name'), 'key' => req('key'))));

case 'ble_sensors':
    out(sh_cli('ble-sensors', array('dev' => req('dev'), 'addr' => req('addr'), 'key' => req('key'))));

case 'ble_remove':
    out(sh_cli('ble-remove', array('dev' => req('dev'), 'addr' => req('addr'), 'key' => req('key'))));

case 'ble_trv_pair':
    out(sh_cli('ble-trv-pair', array('dev' => req('dev'))));

case 'ble_script':
    out(sh_cli('ble-script', array('dev' => req('dev'), 'type' => req('type') === 'remove' ? 'remove' : 'install')));

case 'ble_script_status':
    out(sh_cli('ble-script', array('dev' => req('dev'), 'type' => 'status')));

/* ---- Zigbee ---- */
case 'zigbee_status':
    out(sh_cli('zigbee', array('dev' => req('dev'), 'type' => 'status')));

case 'zigbee':
    $t = req('type');
    out(sh_cli('zigbee', array('dev' => req('dev'), 'type' => in_array($t, array('on', 'off', 'join')) ? $t : 'status')));

/* ---- Loxone templates ---- */
case 'template':
    $host = preg_replace('/:\d+$/', '', isset($_SERVER['HTTP_HOST']) ? $_SERVER['HTTP_HOST'] : 'loxberry');
    if (!preg_match('/^[A-Za-z0-9.-]+$/', $host)) $host = 'loxberry';
    $r = sh_cli('template', array('type' => req('type'), 'dev' => req('dev', 'all'), 'host' => $host));
    if (empty($r['ok'])) {
        header('Content-Type: text/plain; charset=utf-8');
        echo 'Fehler: ' . (isset($r['error']) ? $r['error'] : 'unbekannt');
        exit;
    }
    header('Content-Type: application/xml; charset=utf-8');
    header('Content-Disposition: attachment; filename="' . preg_replace('/[^A-Za-z0-9_.-]/', '_', $r['name']) . '"');
    echo $r['content'];
    exit;

/* ---- backup / restore ---- */
case 'backup':                      // GET: download a new backup (type=config|full)
    $r = sh_cli('backup', array('type' => req('type') === 'full' ? 'full' : 'config'));
    if (empty($r['ok']) || !is_file($r['path'])) {
        header('Content-Type: text/plain; charset=utf-8');
        http_response_code(500);
        echo 'Fehler: ' . (isset($r['error']) ? $r['error'] : 'Backup konnte nicht erstellt werden');
        exit;
    }
    sh_download_file($r['path'], $r['name'], true);

case 'backup_stored':               // GET: download a stored backup (name, src=target for the PC/NAS folder)
    $r = sh_cli('backup-path', array('name' => req('name'), 'src' => req('src') === 'target' ? 'target' : ''));
    if (empty($r['ok'])) {
        header('Content-Type: text/plain; charset=utf-8');
        http_response_code(404);
        echo 'Fehler: ' . (isset($r['error']) ? $r['error'] : 'nicht gefunden');
        exit;
    }
    sh_download_file($r['path'], basename($r['path']));

case 'backups':
    out(sh_cli('backups'));

case 'backup_delete':
    out(sh_cli('backup-delete', array('name' => req('name'))));

case 'backup_targets':
    out(sh_cli('backup-targets'));

case 'backup_target_test':
    out(sh_cli('backup-target-test', array('file' => trim(req('path')))));

case 'backup_target_save':          // path "" = off; otherwise tested before it is stored
    $path = trim(req('path'));
    if ($path !== '') {
        $t = sh_cli('backup-target-test', array('file' => $path));
        if (empty($t['ok'])) out($t);
        $path = $t['path'];
    }
    if (file_exists(SH_CFG) && !is_array(json_decode((string)@file_get_contents(SH_CFG), true))) out(array('ok' => false, 'error' => 'Die Konfigurationsdatei ist beschädigt'));
    $cfg['backup_target'] = $path;
    $cfg['backup_target_kind'] = req('kind') === 'full' ? 'full' : 'config';
    $cfg['backup_target_keep'] = max(1, min(365, intval(req('keep', '30'))));
    if (!sh_save_config($cfg)) out(array('ok' => false, 'error' => 'Konfiguration konnte nicht gespeichert werden'));
    out(array('ok' => true, 'path' => $path));

case 'backup_target_now':
    out(sh_cli('backup-target-now'));

case 'restore':                     // upload (multipart) or stored backup name
    $mode = req('mode') === 'config' ? 'config' : 'all';
    if (!empty($_FILES['file']['tmp_name']) && is_uploaded_file($_FILES['file']['tmp_name'])) {
        if ($_FILES['file']['size'] > 50 * 1024 * 1024) out(array('ok' => false, 'error' => 'Datei zu groß'));
        $tmp = LBPDATADIR . '/restore_upload_' . getmypid() . '.zip';
        move_uploaded_file($_FILES['file']['tmp_name'], $tmp);
        $insp = sh_cli('backup-inspect', array('file' => $tmp));
        if (empty($insp['ok'])) { @unlink($tmp); out($insp); }
        sh_daemon('stop');
        $r = sh_cli('restore', array('file' => $tmp, 'type' => $mode));
        @unlink($tmp);
    } elseif (req('name') !== '') {
        sh_daemon('stop');
        $r = sh_cli('restore', array('name' => req('name'), 'type' => $mode, 'src' => req('src') === 'target' ? 'target' : ''));
    } else {
        out(array('ok' => false, 'error' => 'Keine Datei ausgewählt'));
    }
    @unlink(LBPLOGDIR . '/stopped_by_user');
    sh_daemon('start');
    out($r);

case 'daemon':
    $w = req('w', 'status');
    if (!in_array($w, array('start', 'stop', 'restart', 'status'))) $w = 'status';
    if ($w === 'stop') @touch(LBPLOGDIR . '/stopped_by_user');
    elseif ($w !== 'status') @unlink(LBPLOGDIR . '/stopped_by_user');
    out(array('ok' => true, 'result' => sh_daemon($w)));

case 'name_set':                    // friendly name -> device name of the Shelly (taken from the saved configuration)
    out(sh_cli('name-set', array('dev' => req('dev'))));

case 'names_write':
    out(sh_cli('names-write', array('dev' => req('dev'))));

/* ---- Actions stored in the Shelly ---- */
case 'action_list':
    out(sh_cli('action-list', array('dev' => req('dev'))));

case 'action_set':
    out(sh_cli('action-set', array('dev' => req('dev'), 'key' => req('hook'), 'type' => req('type'))));

case 'fw_list':
    out(sh_cli('fw-list', array('dev' => req('dev'))));

case 'fw_check_all':                // which Shellys have a newer stable firmware (asks every device)
    out(sh_cli('fw-check-all'));

case 'mqtt_list':
    out(sh_cli('mqtt-list'));

case 'mqtt_subs':
    out(sh_cli('mqtt-subs'));

case 'mqtt_stamp':                  // cheap: has anything changed for the subscriptions? (no Python start)
    $m = array();
    foreach (array(SH_CFG, LBHOMEDIR . '/config/system/mqttgateway.json', LBHOMEDIR . '/config/system/subscriptions.json', LBHOMEDIR . '/config/system/general.json') as $f) { clearstatcache(true, $f); $m[] = @filemtime($f) . ':' . @filesize($f); }
    out(array('ok' => true, 'stamp' => md5(implode('|', $m))));

case 'mqtt_subs_set':
    out(sh_cli('mqtt-subs-set'));

case 'mqtt_rows':
    out(sh_cli('mqtt-rows', array('dev' => req('dev'))));

case 'mqtt_set':
case 'mqtt_test':
case 'fw_install':
case 'fw_all':
case 'action_add':
case 'action_test':                 // the URL may contain a password: handed over in a private file, never on the command line
    $in = json_decode(file_get_contents('php://input'), true);
    if (!is_array($in)) out(array('ok' => false, 'error' => 'Ungültige Daten'));
    $tmp = tempnam(LBPLOGDIR, 'act');
    if ($tmp === false) out(array('ok' => false, 'error' => 'Zwischenspeicher nicht beschreibbar'));
    chmod($tmp, 0600);
    file_put_contents($tmp, json_encode($in, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES));
    $r = sh_cli(str_replace('_', '-', $a), array('dev' => isset($in['dev']) && is_string($in['dev']) ? $in['dev'] : '', 'file' => $tmp));
    @unlink($tmp);
    out($r);

/* ---- new devices / API versions of the manufacturer ---- */
case 'catalog':
    out(sh_cli('catalog-get'));

case 'catalog_check':
    @set_time_limit(300);
    out(sh_cli('catalog-check'));

case 'catalog_apply':
    out(sh_cli('catalog-apply'));

case 'udp_list':
    out(sh_cli('udp-list'));

case 'udp_values':
    out(sh_cli('udp-values', array('dev' => req('dev'))));

case 'udp_set':
    out(sh_cli('udp-set', array('dev' => req('dev'), 'type' => req('type') === 'on' ? 'on' : 'off', 'key' => (string)intval(req('port')), 'host' => req('host'))));

case 'miniservers':
    out(sh_cli('miniservers'));

case 'log':
    $lines = @file(SH_LOG, FILE_IGNORE_NEW_LINES);
    out(array('ok' => true, 'log' => $lines ? implode("\n", array_slice($lines, -400)) : '(leer)'));

case 'mqttinfo':
    $r = sh_cli('mqtt-info');
    $r['lbip'] = isset($_SERVER['SERVER_ADDR']) ? $_SERVER['SERVER_ADDR'] : '';
    // Docker bridge networks (172.16.0.0/12): battery devices cannot reach the container address
    $r['docker_hint'] = (bool)preg_match('/^172\.(1[6-9]|2\d|3[01])\./', $r['lbip']);
    out($r);

default:
    out(array('ok' => false, 'error' => 'Unbekannte Aktion'));
}
