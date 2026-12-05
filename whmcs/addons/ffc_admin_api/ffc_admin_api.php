<?php
/**
 * FFC Admin API — WHMCS addon module.
 *
 * Lets FFC's GitHub workflows edit a fixed set of WHMCS admin settings that the
 * stock API cannot reach (email templates, product text, custom field
 * definitions, product group headings) without a signed-in browser.
 *
 * - Requests arrive at endpoint.php in this folder, only through APIM, signed with
 *   a key from Azure Key Vault. See src/Endpoint.php for every check.
 * - Activating the add-on creates its two tables. Deactivating it is the off
 *   switch: endpoint.php refuses every request while it is inactive. Deactivation
 *   keeps the audit table, so history survives.
 * - The admin page (Addons > FFC Admin API) shows the self-test and the audit log.
 *
 * Source of truth: FreeForCharity/FFC-Cloudflare-Automation, whmcs/addons/ffc_admin_api/.
 * Deployed by workflow 240. Compatible with WHMCS 8.13 and 9.x, PHP 8.2 through 8.4.
 */

if (!defined('WHMCS')) {
    die('This file cannot be accessed directly');
}

require_once __DIR__ . '/src/autoload.php';

use FfcAdminApi\Api;
use FfcAdminApi\CapsuleStore;
use WHMCS\Database\Capsule;

function ffc_admin_api_config()
{
    return [
        'name' => 'FFC Admin API',
        'description' => 'Signed, audited edits of email templates, product text and custom fields for FFC automation.'
            . ' Managed in GitHub: FreeForCharity/FFC-Cloudflare-Automation.',
        'author' => 'Free For Charity',
        'language' => 'english',
        'version' => Api::VERSION,
        'fields' => [
            'read_only' => [
                'FriendlyName' => 'Read-only',
                'Type' => 'yesno',
                'Description' => 'Tick to refuse every write while still allowing reads and the self-test.',
            ],
        ],
    ];
}

function ffc_admin_api_activate()
{
    try {
        $schema = Capsule::schema();
        if (!$schema->hasTable(Api::AUDIT_TABLE)) {
            $schema->create(Api::AUDIT_TABLE, function ($t) {
                $t->increments('id');
                $t->dateTime('created_at');
                $t->string('action', 32);
                $t->string('target', 32);
                $t->unsignedInteger('target_id');
                $t->mediumText('before_json');
                $t->mediumText('after_json');
                $t->string('sha256_before', 64);
                $t->string('sha256_after', 64);
                $t->unsignedInteger('reverts')->default(0);
                $t->string('run_url', 500)->default('');
                $t->index(['target', 'target_id']);
            });
        }
        if (!$schema->hasTable(Api::NONCE_TABLE)) {
            $schema->create(Api::NONCE_TABLE, function ($t) {
                $t->string('nonce', 64)->primary();
                $t->dateTime('created_at');
                $t->index('created_at');
            });
        }
        return ['status' => 'success', 'description' => 'FFC Admin API activated. Run the self-test from workflow 239.'];
    } catch (\Throwable $e) {
        return ['status' => 'error', 'description' => 'Could not create the FFC Admin API tables: ' . $e->getMessage()];
    }
}

function ffc_admin_api_deactivate()
{
    // Keep both tables: the audit log is the record of every change this add-on made.
    return ['status' => 'success', 'description' => 'FFC Admin API deactivated; the endpoint now refuses all requests. Audit history kept.'];
}

function ffc_admin_api_output($vars)
{
    $e = static function ($s) {
        return htmlspecialchars((string) $s, ENT_QUOTES, 'UTF-8');
    };
    $store = new CapsuleStore();
    $api = new Api($store);
    $problems = $api->schemaProblems();

    echo '<h2>FFC Admin API ' . $e(Api::VERSION) . '</h2>';
    echo '<p>Edits arrive from GitHub workflow 239 through the APIM gateway. Read-only setting: <strong>'
        . ($store->addonSetting('read_only') === 'on' ? 'ON (writes refused)' : 'off') . '</strong>.'
        . ' To stop everything, deactivate this add-on under System Settings &gt; Addon Modules.</p>';
    echo '<h3>Self-test</h3>';
    if ($problems === []) {
        echo '<p style="color:#15803d">All tables and columns this add-on edits are present.</p>';
    } else {
        echo '<ul style="color:#b91c1c">';
        foreach ($problems as $p) {
            echo '<li>' . $e($p) . '</li>';
        }
        echo '</ul>';
    }

    echo '<h3>Last 50 changes</h3>';
    if (!$store->hasTable(Api::AUDIT_TABLE)) {
        echo '<p>No audit table yet.</p>';
        return;
    }
    $rows = $store->select(Api::AUDIT_TABLE, [], ['id', 'created_at', 'action', 'target', 'target_id', 'reverts', 'run_url'], 50);
    echo '<table class="table table-condensed"><tr><th>#</th><th>When (UTC)</th><th>Action</th><th>Target</th>'
        . '<th>Reverts</th><th>GitHub run</th></tr>';
    foreach ($rows as $r) {
        $run = (string) $r['run_url'];
        $runCell = preg_match('#^https://github\.com/FreeForCharity/[A-Za-z0-9._-]+/actions/runs/\d+#', $run)
            ? '<a href="' . $e($run) . '" target="_blank" rel="noopener">run</a>' : $e($run);
        echo '<tr><td>' . $e($r['id']) . '</td><td>' . $e($r['created_at']) . '</td><td>' . $e($r['action'])
            . '</td><td>' . $e($r['target']) . ' #' . $e($r['target_id']) . '</td><td>'
            . ($r['reverts'] ? '#' . $e($r['reverts']) : '') . '</td><td>' . $runCell . '</td></tr>';
    }
    echo '</table>';
}
