<?php
// Public HTTP interface for Loxone virtual outputs (no LoxBerry login, protected by the API key).
//   /plugins/shellymgr/api.php?key=KEY&dev=kueche&action=switch/0/on
//   /plugins/shellymgr/api.php?key=KEY&dev=kueche&action=light/0/brightness&value=<v>
//   /plugins/shellymgr/api.php?key=KEY&dev=kueche&on=1          short forms, optional &ch=1 &timer=60
//   /plugins/shellymgr/api.php?key=KEY&dev=kueche&get=switch/0/power     plain value (virtual HTTP input)
require_once "loxberry_system.php";
header('Content-Type: application/json; charset=utf-8');

function p($k) {
    return isset($_REQUEST[$k]) && is_string($_REQUEST[$k]) ? $_REQUEST[$k] : '';
}

$cfg = json_decode((string)@file_get_contents(LBPCONFIGDIR . '/shelly.json'), true);
// off unless switched on in the settings
if (!is_array($cfg) || empty($cfg['api_enabled'])) {
    http_response_code(403);
    echo json_encode(array('ok' => false, 'error' => 'API deaktiviert'));
    exit;
}
if (empty($cfg['api_key']) || !hash_equals((string)$cfg['api_key'], p('key'))) {
    http_response_code(403);
    echo json_encode(array('ok' => false, 'error' => 'Ungültiger Schlüssel'));
    exit;
}

$dev = p('dev');
$action = p('action');
$value = p('value');

if (isset($_REQUEST['get'])) {
    $state = json_decode((string)@file_get_contents(LBPLOGDIR . '/state.json'), true);
    $entry = null;
    if (is_array($state)) {
        if (isset($state['devices'][$dev])) $entry = $state['devices'][$dev];
        foreach (isset($state['devices']) ? $state['devices'] : array() as $e) if (isset($e['tid']) && $e['tid'] === $dev) $entry = $e;   // friendly name
        foreach (array('ble', 'zigbee') as $grp)
            foreach (isset($state[$grp]) ? $state[$grp] : array() as $e) if (isset($e['id']) && $e['id'] === $dev) $entry = $e;
    }
    if (!$entry) { http_response_code(404); echo json_encode(array('ok' => false, 'error' => 'Gerät unbekannt')); exit; }
    $vals = isset($entry['values']) ? $entry['values'] : array();
    $vals['online'] = !empty($entry['online']);
    foreach ($vals as $k => $v) if (is_bool($v)) $vals[$k] = $v ? 1 : 0;
    if (p('get') === 'all' || p('get') === '') { echo json_encode($vals, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES); exit; }
    if (!array_key_exists(p('get'), $vals)) { http_response_code(404); echo json_encode(array('ok' => false, 'error' => 'Wert unbekannt')); exit; }
    header('Content-Type: text/plain; charset=utf-8');
    echo $vals[p('get')];
    exit;
}

if ($action === '') {
    foreach (array('on', 'off', 'toggle', 'power', 'brightness', 'color', 'loxcolor', 'ct', 'open', 'close', 'stop', 'position', 'loxposition',
                   'target', 'boost', 'valve', 'ext_temp', 'reboot', 'update') as $k) {
        if (isset($_REQUEST[$k])) { $action = $k; $value = p($k); break; }
    }
    if ($action !== '' && preg_match('/^\d{1,3}$/', p('ch'))) $action .= '/' . p('ch');
}
if (p('timer') !== '' && is_numeric(p('timer'))) $value .= ';' . p('timer');
$rpc = strpos($action, 'rpc/') === 0;
if (strpos($action, '__') === 0 || !preg_match('#^[A-Za-z0-9_/.]{1,80}$#', $action) || !preg_match('#^[A-Za-z0-9_*-]{1,60}$#', $dev) || ($rpc && empty($cfg['allow_rpc']))) {
    http_response_code(400);
    echo json_encode(array('ok' => false, 'error' => 'action/dev fehlt, ungültig oder nicht freigegeben'));
    exit;
}

// queue on the RAM disk (no SD card writes per Loxone command); refuse when the daemon does not consume it
$dir = LBPLOGDIR . '/queue';
if (!is_dir($dir)) @mkdir($dir, 0775, true);
$pending = glob($dir . '/*.json');
if ($pending !== false && count($pending) > 300) {
    http_response_code(503);
    echo json_encode(array('ok' => false, 'error' => 'Dienst verarbeitet keine Befehle (läuft er?)'));
    exit;
}
$name = sprintf('%s/%.6f_%d.json', $dir, microtime(true), mt_rand(1000, 9999));
$ok = file_put_contents($name . '.tmp', json_encode(array('dev' => $dev, 'action' => $action, 'payload' => $value, 'ts' => microtime(true)),
                                                   JSON_UNESCAPED_UNICODE)) !== false && rename($name . '.tmp', $name);
echo json_encode(array('ok' => $ok, 'dev' => $dev, 'action' => $action));
