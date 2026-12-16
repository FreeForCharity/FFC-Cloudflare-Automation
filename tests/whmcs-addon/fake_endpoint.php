<?php
/**
 * Stand-in for endpoint.php under `php -S`, for the Python client's end-to-end test
 * (tests/workflow-logic/test_239_whmcs_admin_api.py). Same Endpoint::process path as
 * production; only the Store (MemoryStore, persisted to FFC_TEST_STATE) and the
 * network position (pretends to sit behind Cloudflare with APIM as the caller) differ.
 */

require __DIR__ . '/../../whmcs/addons/ffc_admin_api/src/autoload.php';
require __DIR__ . '/MemoryStore.php';

use FfcAdminApi\Endpoint;
use FfcAdminApi\Tests\MemoryStore;

$stateFile = getenv('FFC_TEST_STATE');
$store = is_file($stateFile) ? unserialize((string) file_get_contents($stateFile)) : null;
if (!$store instanceof MemoryStore) {
    $store = new MemoryStore();
    $store->seed('tblemailtemplates', ['id' => 9, 'type' => 'general', 'name' => 'Client Signup Email', 'language' => '',
        'subject' => 'Welcome', 'message' => '<p>Contact Online Impacts</p>', 'disabled' => 0, 'plaintext' => 0, 'custom' => 0]);
    $store->seed('tblproducts', ['id' => 41, 'gid' => 2, 'type' => 'other', 'name' => '1 Day Site',
        'description' => '<a href="https://onlineimpacts.org/tos">Terms</a>', 'hidden' => 0, 'welcomeemail' => 0]);
    $store->seed('tblcustomfields', ['id' => 390, 'type' => 'product', 'relid' => 41, 'fieldname' => 'Street address',
        'fieldtype' => 'text', 'description' => 'Optional', 'fieldoptions' => '', 'regexpr' => '', 'adminonly' => '',
        'required' => '', 'showorder' => 'on', 'showinvoice' => 'on', 'sortorder' => 10]);
    // A support department set to Microsoft mail but never connected (empty client settings).
    $store->seed('tblticketdepartments', ['id' => 1, 'name' => 'Support', 'mail_auth_config' => $store->encrypt(
        '{"service_provider":"microsoft","oauth2_client_id":"","oauth2_client_secret":"","oauth2_refresh_token":""}')]);
}

$server = $_SERVER;
$server['REMOTE_ADDR'] = '172.70.1.2';               // a Cloudflare edge
$server['HTTP_CF_CONNECTING_IP'] = '20.231.116.111'; // APIM's egress IP
$keys = ['read' => (string) getenv('FFC_TEST_READ_KEY'), 'write' => (string) getenv('FFC_TEST_WRITE_KEY'),
    'secrets' => (string) getenv('FFC_TEST_SECRETS_KEY')];

[$status, $payload] = Endpoint::process($server, (string) file_get_contents('php://input'), $store, $keys, time());
file_put_contents($stateFile, serialize($store));
http_response_code($status);
header('Content-Type: application/json');
echo json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE);
