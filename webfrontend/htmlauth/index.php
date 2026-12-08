<?php
require_once "loxberry_web.php";
require_once "common.php";

$tab = isset($_GET['tab']) ? $_GET['tab'] : 'overview';
$sub = isset($_GET['sub']) && is_string($_GET['sub']) && preg_match('/^[a-z]{1,10}$/', $_GET['sub']) ? $_GET['sub'] : '';
$tabs = array('overview' => 'Übersicht', 'devices' => 'Geräte', 'sensors' => 'Bluetooth & Zigbee', 'loxone' => 'Loxone', 'settings' => 'Einstellungen');
// tabs of versions before 0.5.0
if (is_string($tab) && in_array($tab, array('ble', 'zigbee'), true)) { $sub = $tab; $tab = 'sensors'; }
if (is_string($tab) && in_array($tab, array('backup', 'log'), true)) { $sub = $tab; $tab = 'settings'; }
if (!is_string($tab) || !isset($tabs[$tab])) $tab = 'overview';
$navbar = array();
$i = 1;
foreach ($tabs as $k => $label) {
    $navbar[$i] = array('Name' => $label, 'URL' => 'index.php?tab=' . $k);
    if ($k == $tab) $navbar[$i]['active'] = true;
    $i++;
}
LBWeb::lbheader("Shelly Manager", "doku.html", "help.html");
$cfg = sh_config();
if (empty($cfg['api_key'])) {
    $cfg['api_key'] = bin2hex(random_bytes(12));
    sh_save_config($cfg);
}
$scheme = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off') ? 'https' : 'http';
$apiBase = $scheme . '://' . $_SERVER['HTTP_HOST'] . '/plugins/' . basename(LBPHTMLDIR) . '/api.php';
$pluginVersion = '?';
if (class_exists('LBSystem') && method_exists('LBSystem', 'plugindata')) {
    $pd = LBSystem::plugindata();
    if (is_array($pd) && !empty($pd['PLUGINDB_VERSION'])) $pluginVersion = $pd['PLUGINDB_VERSION'];
}
// address the devices should report to: the one the browser used, otherwise the server address
$lbIp = preg_replace('/:\d+$/', '', $_SERVER['HTTP_HOST']);
if (!filter_var($lbIp, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4)) $lbIp = isset($_SERVER['SERVER_ADDR']) ? $_SERVER['SERVER_ADDR'] : '';
$js = JSON_HEX_TAG | JSON_HEX_AMP;
?>
<link rel="stylesheet" href="ui.css?v=<?= h(@filemtime(__DIR__ . '/ui.css')) ?>">

<div id="sh-app">
<div id="sh-status"></div>
<div id="sh-root">Lade …</div>
</div>
<div id="sh-toast" role="status"></div>
<script>
const TAB = <?= json_encode($tab, $js) ?>;
let SUB = <?= json_encode($sub, $js) ?>;
const API_BASE = <?= json_encode($apiBase, $js) ?>;
const PLUGIN_VERSION = <?= json_encode($pluginVersion, $js) ?>;
const LB_IP = <?= json_encode($lbIp, $js) ?>;
</script>
<script src="ui.js?v=<?= h(@filemtime(__DIR__ . '/ui.js')) ?>"></script>
<?php
LBWeb::lbfooter();
?>
