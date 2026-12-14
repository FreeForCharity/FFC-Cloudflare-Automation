<?php
/**
 * Public entry: an officer opens start.php?t=<link token> from their ticket.
 * Shows what FFC will receive, then sends them to LinkedIn with a fresh,
 * single-use state value. All checks are in src/Flow.php.
 */

require_once __DIR__ . '/../../../init.php';
require_once __DIR__ . '/src/autoload.php';

use FfcLinkedInVerify\Flow;
use FfcLinkedInVerify\Page;
use WHMCS\Database\Capsule;

try {
    $active = Capsule::table('tbladdonmodules')->where('module', 'ffc_linkedin_verify')->where('setting', 'version')->exists();
    $config = Flow::loadConfig(Flow::defaultConfigPath(ROOTDIR));
    if (!$active || $config === null) {
        Page::send(503, 'Verify with LinkedIn', '<p>This service is not available right now. Please try again later.</p>');
        exit;
    }

    $token = is_string($_GET['t'] ?? null) ? $_GET['t'] : '';
    if (!Flow::wellFormed($token)) {
        Page::problem('unknown');
        exit;
    }
    $row = Capsule::table(Flow::TABLE)->where('token_hash', Flow::hash($token))->first();
    $row = $row ? (array) $row : null;
    $problem = Flow::linkProblem($row, time());
    if ($problem !== null) {
        Page::problem($problem);
        exit;
    }

    if (($_SERVER['REQUEST_METHOD'] ?? 'GET') === 'POST') {
        // A fresh state per attempt; only its hash is stored.
        $state = Flow::newSecret();
        Capsule::table(Flow::TABLE)->where('id', $row['id'])->update([
            'state_hash' => Flow::hash($state),
            'state_at' => gmdate('Y-m-d H:i:s'),
        ]);
        header('Cache-Control: no-store');
        header('Location: ' . Flow::authorizeUrl($config['client_id'], $config['redirect_uri'], $state), true, 303);
        exit;
    }

    Page::send(200, 'Verify with LinkedIn', '<p>Free For Charity asks each officer of an applying charity to confirm '
        . 'their identity with LinkedIn. This is for <strong>' . Page::e((string) $row['label']) . '</strong>.</p>'
        . '<p>LinkedIn will share only your <strong>name</strong> and <strong>email address</strong> with us, once. '
        . 'We do not post anything, read your connections or keep any access to your account.</p>'
        . '<form method="post"><button class="btn" type="submit">Sign in with LinkedIn</button></form>');
} catch (\Throwable $e) {
    if (function_exists('logActivity')) {
        logActivity('FFC Verify with LinkedIn: start error (' . get_class($e) . ')');
    }
    Page::send(500, 'Verify with LinkedIn', '<p>Something went wrong. Please try again later.</p>');
}
