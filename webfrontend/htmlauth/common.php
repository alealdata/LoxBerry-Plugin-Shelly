<?php
// Shared helpers for the Shelly Manager plugin web frontend
require_once "loxberry_system.php";

define('SH_CFG', LBPCONFIGDIR . '/shelly.json');
define('SH_STATE', LBPLOGDIR . '/state.json');
define('SH_PY', LBPBINDIR . '/shelly.py');
define('SH_SH', LBPBINDIR . '/shelly.sh');
define('SH_LOG', LBPLOGDIR . '/shellymgr.log');

function sh_config() {
    for ($i = 0; $i < 10; $i++) {
        $raw = @file_get_contents(SH_CFG);
        $cfg = json_decode((string)$raw, true);
        if (is_array($cfg)) return $cfg;
        if ($raw === false && !file_exists(SH_CFG)) break;
        usleep(150000);
    }
    return array('topic' => 'shelly', 'api_key' => '', 'loglevel' => 'INFO', 'devices' => array(), 'ble' => array());
}

function sh_save_config($cfg) {
    if (!is_array($cfg) || !isset($cfg['devices']) || !isset($cfg['ble'])) return false;
    $json = json_encode($cfg, JSON_PRETTY_PRINT | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    if ($json === false) return false;
    $tmp = SH_CFG . '.' . getmypid() . '.tmp';
    if (file_put_contents($tmp, $json, LOCK_EX) === false) return false;
    return rename($tmp, SH_CFG);
}

function sh_state() {
    $s = json_decode((string)@file_get_contents(SH_STATE), true);
    return is_array($s) ? $s : array();
}

function sh_cli($action, $args = array()) {
    setlocale(LC_CTYPE, 'C.UTF-8', 'de_DE.UTF-8', 'en_US.UTF-8');      // otherwise escapeshellarg() drops umlauts
    $cmd = 'PYTHONUTF8=1 LBHOMEDIR=' . escapeshellarg(LBHOMEDIR) . ' python3 ' . escapeshellarg(SH_PY) . ' ' . escapeshellarg($action);
    foreach ($args as $k => $v) {
        if ($v === null) continue;
        $cmd .= ' ' . escapeshellarg('--' . $k . '=' . (string)$v);   // "=" form: values may start with "-"
    }
    $out = shell_exec($cmd . ' 2>&1');
    $lines = array_filter(explode("\n", trim((string)$out)));
    $res = json_decode((string)end($lines), true);
    return is_array($res) ? $res : array('ok' => false, 'error' => 'Ungültige Antwort: ' . substr((string)$out, 0, 500));
}

function sh_daemon($what) {
    return trim((string)shell_exec('LBHOMEDIR=' . escapeshellarg(LBHOMEDIR) . ' bash ' . escapeshellarg(SH_SH) . ' ' . escapeshellarg($what) . ' 2>&1'));
}

function sh_slug($s) {
    $s = strtolower(trim((string)$s));
    $s = strtr($s, array('Ä' => 'ae', 'Ö' => 'oe', 'Ü' => 'ue', 'ä' => 'ae', 'ö' => 'oe', 'ü' => 'ue', 'ß' => 'ss'));
    $s = trim(preg_replace('/[^a-z0-9_-]+/', '_', $s), '_');
    return substr($s, 0, 40);
}

// command for the daemon (fast path for Loxone: no Python start)
function sh_queue($dev, $action, $payload) {
    $dir = LBPLOGDIR . '/queue';      // RAM disk on LoxBerry: no SD card writes per command
    if (!is_dir($dir)) @mkdir($dir, 0775, true);
    $name = sprintf('%s/%.6f_%d.json', $dir, microtime(true), mt_rand(1000, 9999));
    $tmp = $name . '.tmp';
    $ok = file_put_contents($tmp, json_encode(array('dev' => $dev, 'action' => $action, 'payload' => $payload, 'ts' => microtime(true)),
                                             JSON_UNESCAPED_UNICODE)) !== false;
    return $ok && rename($tmp, $name);
}

function sh_find_device($cfg, $id) {
    foreach ($cfg['devices'] as $d) if ($d['id'] === $id) return $d;
    return null;
}

function h($s) {
    return htmlspecialchars((string)$s, ENT_QUOTES, 'UTF-8');
}
