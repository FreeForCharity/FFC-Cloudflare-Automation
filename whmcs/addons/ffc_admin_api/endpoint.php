<?php
/**
 * FFC Admin API endpoint. Reached only through APIM (apim-ffc-gateway-prod):
 *   POST https://apim-ffc-gateway-prod.azure-api.net/whmcs/ffc-admin
 *     -> https://freeforcharity.org/hub/modules/addons/ffc_admin_api/endpoint.php
 * Every check is in lib/Endpoint.php; this file only wires WHMCS in and prints JSON.
 */

// Boot WHMCS (hub/init.php) so Capsule, logActivity and ROOTDIR are available.
require_once __DIR__ . '/../../../init.php';
require_once __DIR__ . '/lib/autoload.php';

use FfcAdminApi\CapsuleStore;
use FfcAdminApi\Endpoint;

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');

try {
    $body = (string) file_get_contents('php://input', false, null, 0, Endpoint::MAX_BODY + 1);
    $keys = Endpoint::loadKeys(Endpoint::defaultKeyPath(ROOTDIR));
    [$status, $payload] = Endpoint::process($_SERVER, $body, new CapsuleStore(), $keys, time());
} catch (\Throwable $e) {
    // Never echo exception text: it can carry SQL or paths. The Activity Log gets a short note.
    if (function_exists('logActivity')) {
        logActivity('FFC Admin API: internal error (' . get_class($e) . ')');
    }
    $status = 500;
    $payload = ['result' => 'error', 'error' => 'internal', 'message' => 'internal error; see the WHMCS Activity Log'];
}

http_response_code($status);
echo json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
