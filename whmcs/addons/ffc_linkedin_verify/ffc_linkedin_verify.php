<?php
/**
 * FFC Verify with LinkedIn — WHMCS addon module.
 *
 * Lets an applying charity's officers confirm who they are by signing in with
 * LinkedIn (OpenID Connect via FFC's "FFC Verify" LinkedIn app). Staff create a
 * one-time link per officer on the admin page (Addons > FFC Verify with
 * LinkedIn) and paste it into the order's ticket. When the officer signs in,
 * their LinkedIn name and email are stored here and added to the order's admin
 * notes. Nothing is ever posted to LinkedIn and no LinkedIn token is kept.
 *
 * Secrets: the app's client id and secret live in Azure Key Vault and reach the
 * server only as <cPanel home>/.ffc_linkedin_verify/config.json (chmod 600,
 * outside public_html), written by workflow 247. Deactivating the add-on is the
 * off switch: start.php refuses every link while it is inactive.
 *
 * Source of truth: FreeForCharity/FFC-Cloudflare-Automation, whmcs/addons/ffc_linkedin_verify/.
 */

if (!defined('WHMCS')) {
    die('This file cannot be accessed directly');
}

require_once __DIR__ . '/src/autoload.php';

use FfcLinkedInVerify\Flow;
use WHMCS\Database\Capsule;

function ffc_linkedin_verify_config()
{
    return [
        'name' => 'FFC Verify with LinkedIn',
        'description' => 'One-time links that let charity officers confirm their identity with LinkedIn sign-in.'
            . ' Managed in GitHub: FreeForCharity/FFC-Cloudflare-Automation.',
        'author' => 'Free For Charity',
        'language' => 'english',
        'version' => Flow::VERSION,
        'fields' => [],
    ];
}

function ffc_linkedin_verify_activate()
{
    try {
        $schema = Capsule::schema();
        if (!$schema->hasTable(Flow::TABLE)) {
            $schema->create(Flow::TABLE, function ($t) {
                $t->increments('id');
                $t->unsignedInteger('order_id')->default(0);
                $t->string('label', 190);
                $t->char('token_hash', 64)->unique();
                $t->char('state_hash', 64)->nullable()->index();
                $t->dateTime('state_at')->nullable();
                $t->string('status', 16)->default('pending');
                $t->string('li_sub', 64)->default('');
                $t->string('li_name', 190)->default('');
                $t->string('li_email', 190)->default('');
                $t->boolean('li_email_verified')->default(false);
                $t->dateTime('created_at');
                $t->dateTime('verified_at')->nullable();
                $t->string('created_by', 100)->default('');
                $t->index('order_id');
            });
        }
        return ['status' => 'success', 'description' => 'FFC Verify with LinkedIn activated.'];
    } catch (\Throwable $e) {
        return ['status' => 'error', 'description' => 'Could not create the table: ' . $e->getMessage()];
    }
}

function ffc_linkedin_verify_deactivate()
{
    // Keep the table: it is the record of who verified.
    return ['status' => 'success', 'description' => 'Deactivated; links now stop working. Records kept.'];
}

function ffc_linkedin_verify_output($vars)
{
    $e = static function ($s) {
        return htmlspecialchars((string) $s, ENT_QUOTES, 'UTF-8');
    };
    $link = (string) $vars['modulelink'];
    $configOk = Flow::loadConfig(Flow::defaultConfigPath(ROOTDIR)) !== null;
    $action = $_POST['ffc_action'] ?? '';
    $notice = '';

    if ($action !== '' && function_exists('check_token')) {
        check_token('WHMCS.admin.default');
    }
    if ($action === 'create') {
        $orderId = (int) ($_POST['order_id'] ?? 0);
        $label = trim((string) ($_POST['label'] ?? ''));
        if ($orderId <= 0 || !Capsule::table('tblorders')->where('id', $orderId)->exists()) {
            $notice = '<div class="alert alert-danger">Order #' . $e($orderId) . ' was not found.</div>';
        } elseif ($label === '' || mb_strlen($label) > 190) {
            $notice = '<div class="alert alert-danger">Enter who the link is for, for example "Officer 2: Jane Doe, Treasurer".</div>';
        } else {
            $token = Flow::newSecret();
            $admin = isset($_SESSION['adminid']) ? 'admin #' . (int) $_SESSION['adminid'] : '';
            Capsule::table(Flow::TABLE)->insert([
                'order_id' => $orderId,
                'label' => $label,
                'token_hash' => Flow::hash($token),
                'status' => 'pending',
                'created_at' => gmdate('Y-m-d H:i:s'),
                'created_by' => $admin,
            ]);
            $url = dirname(Flow::DEFAULT_REDIRECT) . '/start.php?t=' . $token;
            $notice = '<div class="alert alert-success">Link for order #' . $e($orderId) . ' (' . $e($label) . '). '
                . 'Copy it now; it is shown only once and works for 21 days:<br><input type="text" readonly '
                . 'class="form-control" style="margin-top:6px" onclick="this.select()" value="' . $e($url) . '"></div>';
        }
    } elseif ($action === 'revoke') {
        Capsule::table(Flow::TABLE)->where('id', (int) ($_POST['id'] ?? 0))->where('status', 'pending')
            ->update(['status' => 'revoked', 'state_hash' => null]);
        $notice = '<div class="alert alert-info">Link revoked.</div>';
    }

    $token = function_exists('generate_token') ? generate_token('form') : '';
    echo '<h2>FFC Verify with LinkedIn ' . $e(Flow::VERSION) . '</h2>';
    echo $configOk ? '' : '<div class="alert alert-warning">The LinkedIn app config is missing on the server. Run workflow 247 with mode=config.</div>';
    echo $notice;
    echo '<form method="post" action="' . $e($link) . '" class="form-inline" style="margin-bottom:16px">' . $token
        . '<input type="hidden" name="ffc_action" value="create">'
        . '<input type="number" name="order_id" min="1" class="form-control" placeholder="Order #" required> '
        . '<input type="text" name="label" maxlength="190" class="form-control" style="width:340px" '
        . 'placeholder="Officer 2: name, role" required> '
        . '<button type="submit" class="btn btn-primary">Create link</button></form>';

    $rows = Capsule::table(Flow::TABLE)->orderBy('id', 'desc')->limit(100)->get();
    echo '<table class="table table-condensed"><tr><th>#</th><th>Order</th><th>For</th><th>Status</th>'
        . '<th>LinkedIn name</th><th>LinkedIn email</th><th>Created (UTC)</th><th>Verified (UTC)</th><th></th></tr>';
    foreach ($rows as $r) {
        $r = (array) $r;
        $revoke = $r['status'] === 'pending'
            ? '<form method="post" action="' . $e($link) . '" style="margin:0">' . $token
                . '<input type="hidden" name="ffc_action" value="revoke"><input type="hidden" name="id" value="' . $e($r['id']) . '">'
                . '<button class="btn btn-default btn-xs" type="submit">Revoke</button></form>'
            : '';
        echo '<tr><td>' . $e($r['id']) . '</td><td><a href="orders.php?action=view&id=' . $e($r['order_id']) . '">#'
            . $e($r['order_id']) . '</a></td><td>' . $e($r['label']) . '</td><td>' . $e($r['status']) . '</td><td>'
            . $e($r['li_name']) . '</td><td>' . $e($r['li_email']) . ($r['li_email_verified'] ? ' (verified)' : '')
            . '</td><td>' . $e($r['created_at']) . '</td><td>' . $e($r['verified_at']) . '</td><td>' . $revoke . '</td></tr>';
    }
    echo '</table>';
    echo '<p><small>A LinkedIn match shows the person controls a LinkedIn account with that name. It is one signal for the '
        . 'application review, not proof of office. Never decline an application on this alone.</small></p>';
}
