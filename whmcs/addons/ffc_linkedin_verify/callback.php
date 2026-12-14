<?php
/**
 * LinkedIn redirects here with ?code&state. The code is exchanged for a token
 * with the app secret (server side only), /v2/userinfo is read once, the name
 * and email are stored, and the token is discarded. The state is single-use.
 */

require_once __DIR__ . '/../../../init.php';
require_once __DIR__ . '/src/autoload.php';

use FfcLinkedInVerify\Flow;
use FfcLinkedInVerify\Page;
use WHMCS\Database\Capsule;

/** @return array{0:int,1:string} HTTP status and body */
function ffc_li_http(string $url, ?array $form, ?string $bearer): array
{
    $ch = curl_init($url);
    $headers = ['Accept: application/json'];
    if ($bearer !== null) {
        $headers[] = 'Authorization: Bearer ' . $bearer;
    }
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT => 15,
        CURLOPT_SSL_VERIFYPEER => true,
        CURLOPT_SSL_VERIFYHOST => 2,
        CURLOPT_PROTOCOLS => CURLPROTO_HTTPS,
        CURLOPT_HTTPHEADER => $headers,
    ]);
    if ($form !== null) {
        curl_setopt($ch, CURLOPT_POST, true);
        curl_setopt($ch, CURLOPT_POSTFIELDS, http_build_query($form));
    }
    $body = curl_exec($ch);
    $status = (int) curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
    curl_close($ch);
    return [$status, is_string($body) ? $body : ''];
}

try {
    $config = Flow::loadConfig(Flow::defaultConfigPath(ROOTDIR));
    if ($config === null) {
        Page::send(503, 'Verify with LinkedIn', '<p>This service is not available right now. Please try again later.</p>');
        exit;
    }
    $state = is_string($_GET['state'] ?? null) ? $_GET['state'] : '';
    if (!Flow::wellFormed($state)) {
        Page::problem('unknown');
        exit;
    }
    $row = Capsule::table(Flow::TABLE)->where('state_hash', Flow::hash($state))->first();
    $row = $row ? (array) $row : null;
    if ($row !== null) {
        // Burn the state at once, whatever happens next.
        Capsule::table(Flow::TABLE)->where('id', $row['id'])->update(['state_hash' => null]);
    }
    $problem = Flow::stateProblem($row, time());
    if ($problem !== null) {
        Page::problem($problem);
        exit;
    }
    if (isset($_GET['error'])) {
        Page::problem('cancelled');
        exit;
    }
    $code = is_string($_GET['code'] ?? null) ? $_GET['code'] : '';
    if ($code === '' || strlen($code) > 2048) {
        Page::problem('unknown');
        exit;
    }

    [$st, $body] = ffc_li_http(Flow::TOKEN_URL, Flow::tokenRequest($code, $config['client_id'], $config['client_secret'], $config['redirect_uri']), null);
    $access = $st === 200 ? Flow::accessToken($body) : null;
    if ($access === null) {
        logActivity('FFC Verify with LinkedIn: token exchange failed (HTTP ' . $st . ') for link #' . $row['id']);
        Page::send(502, 'Verify with LinkedIn', '<p>LinkedIn did not complete the sign-in. Please open the link from your ticket again.</p>');
        exit;
    }
    [$st, $body] = ffc_li_http(Flow::USERINFO_URL, null, $access);
    unset($access); // never stored
    $info = $st === 200 ? Flow::parseUserinfo($body) : null;
    if ($info === null) {
        logActivity('FFC Verify with LinkedIn: userinfo failed (HTTP ' . $st . ') for link #' . $row['id']);
        Page::send(502, 'Verify with LinkedIn', '<p>LinkedIn did not share your details. Please try again.</p>');
        exit;
    }

    $now = gmdate('Y-m-d H:i:s');
    Capsule::table(Flow::TABLE)->where('id', $row['id'])->update([
        'status' => 'verified',
        'li_sub' => $info['sub'],
        'li_name' => $info['name'],
        'li_email' => $info['email'],
        'li_email_verified' => $info['email_verified'] ? 1 : 0,
        'verified_at' => $now,
    ]);
    $orderId = (int) $row['order_id'];
    if ($orderId > 0) {
        $notes = (string) Capsule::table('tblorders')->where('id', $orderId)->value('notes');
        Capsule::table('tblorders')->where('id', $orderId)->update([
            'notes' => ltrim($notes . "\n" . Flow::orderNote((string) $row['label'], $info, $now)),
        ]);
    }
    logActivity('FFC Verify with LinkedIn: link #' . $row['id'] . ' verified for order #' . $orderId);
    Page::send(200, 'Thank you', '<p>Thank you, ' . Page::e($info['name']) . '. Your LinkedIn sign-in is recorded with '
        . 'Free For Charity. You can close this page.</p>');
} catch (\Throwable $e) {
    if (function_exists('logActivity')) {
        logActivity('FFC Verify with LinkedIn: callback error (' . get_class($e) . ')');
    }
    Page::send(500, 'Verify with LinkedIn', '<p>Something went wrong. Please try again later.</p>');
}
