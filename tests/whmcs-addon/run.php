<?php
/**
 * Tests for the FFC Admin API add-on (whmcs/addons/ffc_admin_api). No WHMCS needed:
 * Api and Endpoint run against MemoryStore.
 *
 *   php tests/whmcs-addon/run.php
 *
 * Exits non-zero on any failure and prints one line per test.
 */

declare(strict_types=1);

require __DIR__ . '/../../whmcs/addons/ffc_admin_api/src/autoload.php';
require __DIR__ . '/MemoryStore.php';

use FfcAdminApi\Api;
use FfcAdminApi\ClientIp;
use FfcAdminApi\Endpoint;
use FfcAdminApi\Signature;
use FfcAdminApi\Tests\MemoryStore;

$GLOBALS['ffc_pass'] = 0;
$GLOBALS['ffc_fail'] = [];

function check(string $name, bool $ok, string $detail = ''): void
{
    if ($ok) {
        $GLOBALS['ffc_pass']++;
        echo "PASS {$name}\n";
    } else {
        $GLOBALS['ffc_fail'][] = $name;
        echo "FAIL {$name}" . ($detail !== '' ? " -- {$detail}" : '') . "\n";
    }
}

function store(): MemoryStore
{
    $s = new MemoryStore();
    $s->seed('tblemailtemplates', ['id' => 9, 'type' => 'general', 'name' => 'Client Signup Email', 'language' => '',
        'subject' => 'Welcome', 'message' => '<p>Hello {$client_first_name}</p>', 'disabled' => 0, 'plaintext' => 0, 'custom' => 0]);
    $s->seed('tblemailtemplates', ['id' => 50, 'type' => 'product', 'name' => 'Website Welcome', 'language' => '',
        'subject' => 'Your site', 'message' => '<p>Site</p>', 'disabled' => 0, 'plaintext' => 0, 'custom' => 1]);
    $s->seed('tblproducts', ['id' => 33, 'gid' => 2, 'type' => 'other', 'name' => '501(c)(3) Charity Onboarding',
        'description' => 'Apply here', 'hidden' => 0, 'welcomeemail' => 0]);
    $s->seed('tblproductgroups', ['id' => 2, 'name' => 'Charities', 'headline' => 'Old headline', 'tagline' => '', 'hidden' => 0]);
    $s->seed('tblcustomfields', ['id' => 390, 'type' => 'product', 'relid' => 33, 'fieldname' => 'Street address',
        'fieldtype' => 'text', 'description' => 'Optional', 'fieldoptions' => '', 'regexpr' => '', 'adminonly' => '',
        'required' => '', 'showorder' => 'on', 'showinvoice' => 'on', 'sortorder' => 10]);
    $s->seed('tblcustomfields', ['id' => 391, 'type' => 'support', 'relid' => 1, 'fieldname' => 'Internal',
        'fieldtype' => 'text', 'description' => '', 'fieldoptions' => '', 'regexpr' => '', 'adminonly' => 'on',
        'required' => '', 'showorder' => '', 'showinvoice' => '', 'sortorder' => 0]);
    return $s;
}

function call(MemoryStore $s, string $action, array $params = [], ?bool $dryRun = null, string $key = 'write'): array
{
    $req = ['action' => $action, 'params' => $params];
    if ($dryRun !== null) {
        $req['dry_run'] = $dryRun;
    }
    return (new Api($s, static function (): int {
        return 1764945000;
    }))->handle($req, $key);
}

function hashOf(MemoryStore $s, string $target, int $id): string
{
    return call($s, $target . '.get', ['id' => $id], null, 'read')['data']['sha256'];
}

// ---------------------------------------------------------------- Signature
$keys = ['read' => str_repeat('r', 40), 'write' => str_repeat('w', 40)];
$now = 1764945000;
$nonce = str_repeat('a1', 16);
$body = '{"action":"selftest"}';
$sig = Signature::sign($keys['write'], (string) $now, $nonce, 'write', $body);
check('signature: valid request passes', Signature::verify($keys, 'write', (string) $now, $nonce, $sig, $body, $now) === null);
check('signature: signed with the read key but labelled write fails',
    Signature::verify($keys, 'write', (string) $now, $nonce, Signature::sign($keys['read'], (string) $now, $nonce, 'write', $body), $body, $now) === 'signature mismatch');
check('signature: key id is part of what is signed',
    Signature::verify($keys, 'read', (string) $now, $nonce, Signature::sign($keys['read'], (string) $now, $nonce, 'write', $body), $body, $now) === 'signature mismatch');
check('signature: tampered body fails', Signature::verify($keys, 'write', (string) $now, $nonce, $sig, $body . ' ', $now) === 'signature mismatch');
check('signature: 6 minutes old fails', Signature::verify($keys, 'write', (string) $now, $nonce, $sig, $body, $now + 360) === 'timestamp outside the allowed window');
check('signature: unknown key id fails', Signature::verify($keys, 'admin', (string) $now, $nonce, $sig, $body, $now) === 'unknown key id');
check('signature: short server key refused', Signature::verify(['write' => 'short'], 'write', (string) $now, $nonce, $sig, $body, $now) === 'key not configured on server');
check('signature: bad nonce format fails', Signature::verify($keys, 'write', (string) $now, 'xyz', $sig, $body, $now) === 'bad nonce');
check('signature: matches the Python client vector',
    Signature::sign('k' . str_repeat('0', 39), '1764945000', str_repeat('ab', 16), 'read', '{}')
    === hash_hmac('sha256', "1764945000\n" . str_repeat('ab', 16) . "\nread\n" . hash('sha256', '{}'), 'k' . str_repeat('0', 39)));

// ---------------------------------------------------------------- ClientIp
check('ip: CF-Connecting-IP trusted from a Cloudflare edge',
    ClientIp::resolve(['REMOTE_ADDR' => '172.70.1.2', 'HTTP_CF_CONNECTING_IP' => '20.231.116.111']) === '20.231.116.111');
check('ip: CF-Connecting-IP ignored when the origin is hit directly',
    ClientIp::resolve(['REMOTE_ADDR' => '203.0.113.9', 'HTTP_CF_CONNECTING_IP' => '20.231.116.111']) === '203.0.113.9');
check('ip: IPv6 Cloudflare edge trusted',
    ClientIp::resolve(['REMOTE_ADDR' => '2606:4700:10::1', 'HTTP_CF_CONNECTING_IP' => '20.231.116.111']) === '20.231.116.111');
check('ip: /13 boundary', ClientIp::inCidr('104.23.255.255', '104.16.0.0/13') && !ClientIp::inCidr('104.24.0.0', '104.16.0.0/13'));
check('ip: only the APIM IP is allowed', ClientIp::isAllowed('20.231.116.111') && !ClientIp::isAllowed('20.231.116.112'));

// ---------------------------------------------------------------- Endpoint
function server(array $keys, string $body, string $keyId = 'write', ?string $nonce = null, ?int $ts = null, string $remote = '172.70.1.2'): array
{
    $ts = $ts ?? 1764945000;
    $nonce = $nonce ?? bin2hex(random_bytes(16));
    return [
        'REQUEST_METHOD' => 'POST', 'REMOTE_ADDR' => $remote, 'HTTP_CF_CONNECTING_IP' => '20.231.116.111',
        'HTTP_X_FFC_KEY_ID' => $keyId, 'HTTP_X_FFC_TIMESTAMP' => (string) $ts, 'HTTP_X_FFC_NONCE' => $nonce,
        'HTTP_X_FFC_SIGNATURE' => Signature::sign($keys[$keyId], (string) $ts, $nonce, $keyId, $body),
    ];
}
$s = store();
[$st] = Endpoint::process(['REQUEST_METHOD' => 'GET'] + server($keys, $body), $body, $s, $keys, $now);
check('endpoint: GET refused 405', $st === 405);
$s->active = false;
[$st] = Endpoint::process(server($keys, $body), $body, $s, $keys, $now);
check('endpoint: deactivated add-on refuses 503', $st === 503);
$s->active = true;
[$st] = Endpoint::process(server($keys, $body, 'write', null, null, '203.0.113.9'), $body, $s, $keys, $now);
check('endpoint: non-APIM caller refused 403', $st === 403);
$srv = server($keys, $body);
$srv['HTTP_X_FFC_SIGNATURE'] = str_repeat('0', 64);
[$st, $resp] = Endpoint::process($srv, $body, $s, $keys, $now);
check('endpoint: bad signature refused 401', $st === 401 && $resp['message'] === 'signature mismatch');
[$st] = Endpoint::process(server($keys, $body), $body, $s, [], $now);
check('endpoint: no keys file means nothing is accepted', $st === 401);
$srv = server($keys, $body, 'read', str_repeat('c', 32));
[$st, $resp] = Endpoint::process($srv, $body, $s, $keys, $now);
check('endpoint: signed selftest succeeds 200', $st === 200 && $resp['data']['whmcs_version'] === '8.13.1-test', json_encode($resp));
[$st, $resp] = Endpoint::process($srv, $body, $s, $keys, $now);
check('endpoint: replayed nonce refused 401', $st === 401 && strpos($resp['message'], 'nonce') !== false);
$wbody = json_encode(['action' => 'template.set', 'dry_run' => false, 'params' => ['id' => 9, 'subject' => 'x', 'expected_sha256' => str_repeat('0', 64)]]);
[$st, $resp] = Endpoint::process(server($keys, $wbody, 'read'), $wbody, $s, $keys, $now);
check('endpoint: read key cannot apply a write 403', $st === 403 && $resp['error'] === 'forbidden');
$h9 = Api::recordHash($s->tables['tblemailtemplates'][9], Api::TARGETS['template']['write']);
$pbody = json_encode(['action' => 'template.set', 'params' => ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h9]]);
[$st, $resp] = Endpoint::process(server($keys, $pbody, 'read'), $pbody, $s, $keys, $now);
check('endpoint: read key may preview a write (dry run)', $st === 200 && $resp['data']['dry_run'] === true && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome');
[$st, $resp] = Endpoint::process(server($keys, $wbody, 'write'), $wbody, $s, $keys, $now);
check('endpoint: stale hash maps to 409', $st === 409 && $resp['error'] === 'conflict');

// ---------------------------------------------------------------- Api reads
$s = store();
$r = call($s, 'template.get', ['id' => 9], null, 'read');
check('read: template.get returns record and hash', $r['result'] === 'success' && strlen($r['data']['sha256']) === 64 && $r['data']['record']['subject'] === 'Welcome');
$r = call($s, 'template.list', [], null, 'read');
check('read: template.list omits bodies', $r['data']['count'] === 2 && !array_key_exists('message', $r['data']['rows'][0]));
$r = call($s, 'customfield.list', ['type' => 'product', 'relid' => 33], null, 'read');
check('read: customfield.list filters by product', $r['data']['count'] === 1 && $r['data']['rows'][0]['id'] === 390);
check('read: missing record is not_found', call($s, 'product.get', ['id' => 999], null, 'read')['error'] === 'not_found');
check('read: unknown action refused', call($s, 'tblclients.dump', [], null, 'read')['error'] === 'bad_request');

// ---------------------------------------------------------------- Api writes
$s = store();
$h = hashOf($s, 'template', 9);
$r = call($s, 'template.set', ['id' => 9, 'subject' => 'Welcome to FFC', 'expected_sha256' => $h]);
check('write: dry run is the default and changes nothing',
    $r['result'] === 'success' && $r['data']['dry_run'] === true && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome'
    && $s->tables[Api::AUDIT_TABLE] === [] && $r['data']['diff']['subject']['after'] === 'Welcome to FFC');
$r = call($s, 'template.set', ['id' => 9, 'subject' => 'Welcome to FFC', 'expected_sha256' => $h, 'run_url' => 'x'], false);
check('write: apply changes the record, writes audit and Activity Log',
    $r['result'] === 'success' && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome to FFC'
    && count($s->tables[Api::AUDIT_TABLE]) === 1 && count($s->activity) === 1 && $r['data']['audit_id'] === 1);
$audit = $s->tables[Api::AUDIT_TABLE][1];
check('write: audit keeps full before and after', json_decode($audit['before_json'], true)['subject'] === 'Welcome'
    && json_decode($audit['after_json'], true)['message'] === '<p>Hello {$client_first_name}</p>');
check('write: new hash matches a fresh read', $r['data']['sha256_after'] === hashOf($s, 'template', 9));
$r = call($s, 'template.set', ['id' => 9, 'subject' => 'Again', 'expected_sha256' => $h], false);
check('write: stale expected_sha256 is a conflict and changes nothing',
    $r['error'] === 'conflict' && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome to FFC' && isset($r['current_sha256']));
check('write: expected_sha256 is required', call($s, 'template.set', ['id' => 9, 'subject' => 'x'], false)['error'] === 'bad_request');
$h = hashOf($s, 'template', 9);
check('write: identical values are no_change', call($s, 'template.set', ['id' => 9, 'subject' => 'Welcome to FFC', 'expected_sha256' => $h], false)['error'] === 'no_change');
$r = call($s, 'template.set', ['id' => 9, 'message' => '<p>{php}echo 1;{/php}</p>', 'expected_sha256' => $h], false);
check('write: Smarty {php} refused', $r['error'] === 'policy');
check('write: Smarty in a template subject refused', call($s, 'template.set', ['id' => 9, 'subject' => 'Hi {php}x{/php}', 'expected_sha256' => $h], false)['error'] === 'policy');
check('write: {config_load} refused', call($s, 'template.set', ['id' => 9, 'message' => '{config_load file="x"}', 'expected_sha256' => $h], false)['error'] === 'policy');
check('read: a support custom field is out of scope', call($s, 'customfield.get', ['id' => 391])['error'] === 'bad_request');
check('write: a support custom field is out of scope', call($s, 'customfield.set', ['id' => 391, 'description' => 'x', 'expected_sha256' => str_repeat('0', 64)], false)['error'] === 'bad_request');
check('write: Smarty {include} refused', call($s, 'template.set', ['id' => 9, 'message' => '{include file="x"}', 'expected_sha256' => $h], false)['error'] === 'policy');
check('write: merge fields still allowed', call($s, 'template.set', ['id' => 9, 'message' => '<p>{$client_first_name} {if $x}y{/if}</p>', 'expected_sha256' => $h])['result'] === 'success');
$r = call($s, 'template.set', ['id' => 9, 'type' => 'admin', 'expected_sha256' => $h], false);
check('write: non-writable columns are never written', $r['error'] === 'bad_request' && $s->tables['tblemailtemplates'][9]['type'] === 'general');
$hp = hashOf($s, 'product', 33);
$r = call($s, 'product.set', ['id' => 33, 'description' => 'New text', 'paytype' => 'recurring', 'expected_sha256' => $hp], false);
check('write: product description changes, unknown keys ignored', $r['result'] === 'success'
    && $s->tables['tblproducts'][33]['description'] === 'New text' && !isset($s->tables['tblproducts'][33]['paytype']));
$hp = hashOf($s, 'product', 33);
check('write: welcomeemail must be a product template', call($s, 'product.set', ['id' => 33, 'welcomeemail' => 9, 'expected_sha256' => $hp])['error'] === 'bad_request');
check('write: welcomeemail product template accepted', call($s, 'product.set', ['id' => 33, 'welcomeemail' => 50, 'expected_sha256' => $hp])['result'] === 'success');
$hg = hashOf($s, 'productgroup', 2);
check('write: product group headline', call($s, 'productgroup.set', ['id' => 2, 'headline' => 'Apply for a free website', 'expected_sha256' => $hg], false)['result'] === 'success'
    && $s->tables['tblproductgroups'][2]['headline'] === 'Apply for a free website');

// custom fields
$hf = hashOf($s, 'customfield', 390);
$r = call($s, 'customfield.set', ['id' => 390, 'showinvoice' => false, 'expected_sha256' => $hf], false);
check('policy: Show on invoice cannot be turned off', $r['error'] === 'policy' && $s->tables['tblcustomfields'][390]['showinvoice'] === 'on');
$r = call($s, 'customfield.set', ['id' => 390, 'description' => 'Only if you want a street address shown.', 'required' => false, 'adminonly' => true, 'expected_sha256' => $hf], false);
check('write: custom field help text and flags', $r['result'] === 'success'
    && $s->tables['tblcustomfields'][390]['adminonly'] === 'on' && $s->tables['tblcustomfields'][390]['description'] === 'Only if you want a street address shown.');
$hf = hashOf($s, 'customfield', 390);
check('write: invalid regex refused', call($s, 'customfield.set', ['id' => 390, 'regexpr' => '/[a-/', 'expected_sha256' => $hf])['error'] === 'bad_request');
check('write: flag must be boolean', call($s, 'customfield.set', ['id' => 390, 'required' => 'yes', 'expected_sha256' => $hf])['error'] === 'bad_request');
$r = call($s, 'customfield.add', ['type' => 'product', 'relid' => 33, 'fieldtype' => 'text', 'fieldname' => 'GitHub username', 'regexpr' => '/^[A-Za-z0-9-]+$/'], false);
$new = $s->tables['tblcustomfields'][$r['data']['id'] ?? 0] ?? [];
check('add: creates a field with Show on invoice on', $r['result'] === 'success' && ($new['showinvoice'] ?? '') === 'on' && ($new['relid'] ?? 0) === 33);
check('add: duplicate name on the same product is a conflict',
    call($s, 'customfield.add', ['type' => 'product', 'relid' => 33, 'fieldtype' => 'text', 'fieldname' => 'GitHub username'], false)['error'] === 'conflict');
check('add: unknown product refused', call($s, 'customfield.add', ['type' => 'product', 'relid' => 77, 'fieldtype' => 'text', 'fieldname' => 'X'])['error'] === 'not_found');
check('add: bad field type refused', call($s, 'customfield.add', ['type' => 'product', 'relid' => 33, 'fieldtype' => 'php', 'fieldname' => 'X'])['error'] === 'bad_request');
check('add: cannot be created with Show on invoice off', call($s, 'customfield.add', ['type' => 'client', 'fieldtype' => 'text', 'fieldname' => 'Y', 'showinvoice' => false])['error'] === 'policy');

// revert
$s = store();
$h = hashOf($s, 'template', 9);
$a = call($s, 'template.set', ['id' => 9, 'subject' => 'Broken', 'expected_sha256' => $h], false)['data']['audit_id'];
$hNow = hashOf($s, 'template', 9);
$r = call($s, 'revert', ['audit_id' => $a, 'expected_sha256' => $hNow], false);
check('revert: restores the before-image and records what it reverted', $r['result'] === 'success'
    && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome' && $s->tables[Api::AUDIT_TABLE][2]['reverts'] === $a
    && hashOf($s, 'template', 9) === $h);
check('revert: refused once the record moved on', call($s, 'revert', ['audit_id' => $a, 'expected_sha256' => $hNow], false)['error'] === 'conflict');
$add = call($s, 'customfield.add', ['type' => 'client', 'fieldtype' => 'text', 'fieldname' => 'Z'], false)['data']['audit_id'];
check('revert: an add cannot be reverted (no deletes)', call($s, 'revert', ['audit_id' => $add, 'expected_sha256' => str_repeat('0', 64)], false)['error'] === 'bad_request');

// read-only switch, schema guard, rollback
$s = store();
$s->settings['read_only'] = 'on';
$h = hashOf($s, 'template', 9);
check('read-only: dry run still allowed', call($s, 'template.set', ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h])['result'] === 'success');
check('read-only: apply refused', call($s, 'template.set', ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h], false)['error'] === 'read_only'
    && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome');
$s = store();
$s->columns['tblcustomfields'] = array_values(array_diff($s->columns['tblcustomfields'], ['showinvoice']));
check('schema: a missing column blocks every action but selftest',
    call($s, 'customfield.get', ['id' => 390], null, 'read')['error'] === 'schema'
    && in_array('missing column tblcustomfields.showinvoice', call($s, 'selftest', [], null, 'read')['data']['schema_problems'], true));
$s = store();
$h = hashOf($s, 'template', 9);
$s->failNextUpdate = true;
$threw = false;
try {
    call($s, 'template.set', ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h], false);
} catch (\RuntimeException $e) {
    $threw = true;
}
check('rollback: a failed update leaves no audit row and no change', $threw && $s->tables[Api::AUDIT_TABLE] === []
    && $s->tables['tblemailtemplates'][9]['subject'] === 'Welcome' && $s->activity === []);

// ---------------------------------------------------------------- key scopes
$s = store();
$h = hashOf($s, 'template', 9);
check('scope: read key may preview a write', call($s, 'template.set', ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h], null, 'read')['result'] === 'success');
check('scope: read key cannot apply a write', call($s, 'template.set', ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h], false, 'read')['message'] === 'the read key cannot apply writes');
check('scope: secrets key cannot read or edit templates',
    call($s, 'template.get', ['id' => 9], null, 'secrets')['error'] === 'forbidden'
    && call($s, 'template.set', ['id' => 9, 'subject' => 'x', 'expected_sha256' => $h], false, 'secrets')['error'] === 'forbidden'
    && call($s, 'audit.list', [], null, 'secrets')['error'] === 'forbidden');
check('scope: secrets key may run selftest', call($s, 'selftest', [], null, 'secrets')['result'] === 'success');
check('scope: unknown key id refused', call($s, 'selftest', [], null, 'admin')['error'] === 'forbidden');
check('signature: the secrets key is a third key id', Signature::KEY_IDS === ['read', 'write', 'secrets']);

// ---------------------------------------------------------------- department mail sign-in settings
const T_CLIENT_ID = '00000000-0000-4000-8000-00000000abcd';
const T_SECRET = 'placeholder-secret-for-tests-0001';
const T_SECRET2 = 'placeholder-secret-for-tests-0002';
function deptStore(string $config = '{"service_provider":"microsoft","oauth2_client_id":"","oauth2_client_secret":"","oauth2_refresh_token":"","other_setting":"keep me"}', bool $encrypted = true): MemoryStore
{
    $s = store();
    $s->seed(Api::DEPT_TABLE, ['id' => 1, 'name' => 'Support', 'mail_auth_config' => $encrypted ? $s->encrypt($config) : $config]);
    return $s;
}
function deptConfig(MemoryStore $s): array
{
    return json_decode($s->decrypt($s->tables[Api::DEPT_TABLE][1]['mail_auth_config']), true);
}
/** Everything a caller or a log could see: responses, audit rows, Activity Log. */
function visible(MemoryStore $s, array ...$responses): string
{
    return json_encode([$responses, $s->tables[Api::AUDIT_TABLE], $s->activity]);
}

$s = deptStore();
$g = call($s, 'department.mailauth.get', ['id' => 1], null, 'read');
check('mailauth.get: read key sees the shape, not the values', $g['result'] === 'success'
    && $g['data']['format'] === 'encrypted_json' && $g['data']['ready'] === true
    && $g['data']['config_keys'] === ['oauth2_client_id', 'oauth2_client_secret', 'oauth2_refresh_token', 'other_setting', 'service_provider']
    && $g['data']['client_secret_set'] === false && $g['data']['token_set'] === false
    && strpos(json_encode($g), 'keep me') === false, json_encode($g));
check('mailauth.get: write key may read it too', call($s, 'department.mailauth.get', ['id' => 1], null, 'write')['result'] === 'success');
check('mailauth.get: unknown department', call($s, 'department.mailauth.get', ['id' => 7], null, 'read')['error'] === 'not_found');

$set = ['id' => 1, 'client_id' => T_CLIENT_ID, 'client_secret' => T_SECRET, 'expected_sha256' => $g['data']['sha256']];
check('mailauth.set: read key refused, even as a dry run', call($s, 'department.mailauth.set', $set, null, 'read')['error'] === 'forbidden');
check('mailauth.set: write key refused', call($s, 'department.mailauth.set', $set, false, 'write')['error'] === 'forbidden');
$before = $s->tables[Api::DEPT_TABLE][1]['mail_auth_config'];
$d = call($s, 'department.mailauth.set', $set, null, 'secrets');
check('mailauth.set: dry run shows what changes and writes nothing', $d['result'] === 'success' && $d['data']['dry_run'] === true
    && $d['data']['changes'] === ['client_id' => true, 'client_secret' => true]
    && $d['data']['after']['client_secret'] === 'replaced' && $s->tables[Api::DEPT_TABLE][1]['mail_auth_config'] === $before
    && $s->tables[Api::AUDIT_TABLE] === [], json_encode($d));
$r = call($s, 'department.mailauth.set', $set + ['run_url' => 'https://github.com/x/y/actions/runs/1'], false, 'secrets');
$c = deptConfig($s);
check('mailauth.set: apply stores both values, encrypted, and keeps the rest', $r['result'] === 'success'
    && $c['oauth2_client_id'] === T_CLIENT_ID && $c['oauth2_client_secret'] === T_SECRET
    && $c['other_setting'] === 'keep me' && $c['oauth2_refresh_token'] === '' && $c['service_provider'] === 'microsoft'
    && strpos($s->tables[Api::DEPT_TABLE][1]['mail_auth_config'], T_SECRET) === false, json_encode($r));
check('mailauth.set: the secret never appears in the reply, audit or Activity Log',
    strpos(visible($s, $d, $r), T_SECRET) === false && strpos(visible($s, $d, $r), T_CLIENT_ID) === false, visible($s, $d, $r));
$audit = $s->tables[Api::AUDIT_TABLE][1];
check('mailauth.set: the audit row is redacted', $audit['target'] === 'department_mailauth'
    && json_decode($audit['before_json'], true) === ['client_id' => '', 'client_secret' => 'empty']
    && json_decode($audit['after_json'], true) === ['client_id' => '...abcd', 'client_secret' => 'replaced'], json_encode($audit));
check('mailauth.set: tells you to connect in WHMCS next', strpos($r['data']['next_step'], 'Sign in with Microsoft') !== false);
$g2 = call($s, 'department.mailauth.get', ['id' => 1], null, 'read')['data'];
check('mailauth.get: afterwards shows the secret is set, by flag only', $g2['client_secret_set'] === true
    && $g2['client_id_hint'] === '...abcd' && strpos(json_encode($g2), T_SECRET) === false);
check('mailauth.set: old hash refused after the change', call($s, 'department.mailauth.set', $set, false, 'secrets')['error'] === 'conflict');
check('mailauth.set: same values again is no_change',
    call($s, 'department.mailauth.set', ['expected_sha256' => $g2['sha256']] + $set, false, 'secrets')['error'] === 'no_change');
$rot = call($s, 'department.mailauth.set', ['client_secret' => T_SECRET2, 'expected_sha256' => $g2['sha256']] + $set, false, 'secrets');
check('mailauth.set: rotating only the secret', $rot['result'] === 'success'
    && $rot['data']['changes'] === ['client_id' => false, 'client_secret' => true] && deptConfig($s)['oauth2_client_secret'] === T_SECRET2
    && strpos(visible($s, $rot), T_SECRET2) === false);
check('mailauth.set: revert refused (secrets are rotated, not reverted)',
    call($s, 'revert', ['audit_id' => $r['data']['audit_id'], 'expected_sha256' => str_repeat('0', 64)], false, 'write')['error'] === 'bad_request');
check('mailauth: audit.get shows no secret', strpos(json_encode(call($s, 'audit.get', ['id' => $r['data']['audit_id']], null, 'read')), T_SECRET) === false);

$s = deptStore();
$h1 = call($s, 'department.mailauth.get', ['id' => 1], null, 'read')['data']['sha256'];
$bad = call($s, 'department.mailauth.set', ['id' => 1, 'client_id' => 'not-a-guid', 'client_secret' => T_SECRET, 'expected_sha256' => $h1], null, 'secrets');
check('mailauth.set: client_id must be a GUID', $bad['error'] === 'bad_request');
$bad = call($s, 'department.mailauth.set', ['id' => 1, 'client_id' => T_CLIENT_ID, 'client_secret' => 'short secret', 'expected_sha256' => $h1], null, 'secrets');
check('mailauth.set: a bad secret is refused without echoing it', $bad['error'] === 'bad_request' && strpos(json_encode($bad), 'short secret') === false);
check('mailauth.set: expected_sha256 required',
    call($s, 'department.mailauth.set', ['id' => 1, 'client_id' => T_CLIENT_ID, 'client_secret' => T_SECRET], null, 'secrets')['error'] === 'bad_request');
$s->brokenEncrypt = true;
$before = $s->tables[Api::DEPT_TABLE][1]['mail_auth_config'];
check('mailauth.set: a failed encrypt round trip writes nothing',
    call($s, 'department.mailauth.set', $set + ['expected_sha256' => $h1], false, 'secrets')['error'] === 'schema'
    && $s->tables[Api::DEPT_TABLE][1]['mail_auth_config'] === $before && $s->tables[Api::AUDIT_TABLE] === []);
$s = deptStore();
$s->settings['read_only'] = 'on';
check('mailauth.set: the read-only switch also blocks it',
    call($s, 'department.mailauth.set', $set + ['expected_sha256' => $h1], false, 'secrets')['error'] === 'read_only');

$refused = function (string $config, bool $encrypted, string $why) use ($set): void {
    $s = deptStore($config, $encrypted);
    $g = call($s, 'department.mailauth.get', ['id' => 1], null, 'read')['data'];
    $before = $s->tables[Api::DEPT_TABLE][1]['mail_auth_config'];
    $r = call($s, 'department.mailauth.set', ['expected_sha256' => $g['sha256']] + $set, false, 'secrets');
    check("mailauth.set: refused when {$why}", $g['ready'] === false && $r['error'] === 'schema'
        && $s->tables[Api::DEPT_TABLE][1]['mail_auth_config'] === $before && $s->tables[Api::AUDIT_TABLE] === [], json_encode([$g, $r]));
};
$refused('', false, 'nothing is stored yet');
$refused('not json and not encrypted', false, 'the stored format is unknown');
$refused('["a","b"]', true, 'the stored JSON is a list');
$refused('{"service_provider":"microsoft","clientId":"","secret":""}', true, 'the key names differ from the ones this add-on knows');
$refused('{"service_provider":"google","oauth2_client_id":"","oauth2_client_secret":""}', true, 'the department is not on Microsoft');

$s = deptStore('{"service_provider":"microsoft","oauth2_client_id":"","oauth2_client_secret":""}', false);
$g = call($s, 'department.mailauth.get', ['id' => 1], null, 'read')['data'];
$r = call($s, 'department.mailauth.set', ['expected_sha256' => $g['sha256']] + $set, false, 'secrets');
check('mailauth.set: plain JSON stays plain JSON', $g['format'] === 'plain_json' && $r['result'] === 'success'
    && json_decode($s->tables[Api::DEPT_TABLE][1]['mail_auth_config'], true)['oauth2_client_secret'] === T_SECRET);

$s = deptStore();
$s->columns[Api::DEPT_TABLE] = ['id', 'name'];
check('mailauth: a missing column blocks only these actions',
    call($s, 'department.mailauth.get', ['id' => 1], null, 'read')['error'] === 'schema'
    && call($s, 'template.get', ['id' => 9], null, 'read')['result'] === 'success'
    && call($s, 'selftest', [], null, 'read')['data']['mailauth_problems'] === ['missing column tblticketdepartments.mail_auth_config']
    && call($s, 'selftest', [], null, 'read')['data']['schema_problems'] === []);

// ---------------------------------------------------------------- template allow list
foreach (glob(__DIR__ . '/../../whmcs/email-templates/*.html') as $f) {
    // Placeholders such as {TRANSFER_PID} are filled in before a template is saved.
    $tpl = (string) preg_replace('/\{[A-Z][A-Z0-9_]*(\s[^{}]*)?\}/', '1', (string) file_get_contents($f));
    $why = Api::smartyProblem($tpl);
    check('allow list: repo template ' . basename($f) . ' passes', $why === null, (string) $why);
}
$ok = [
    '{$client_name|escape:"html"}', '{$date|date_format:"%B %e"}', '{if $a || $b}x{/if}', '{if count($items) > 0}y{/if}',
    '{foreach $items as $i}{$i.name|upper}{foreachelse}none{/foreach}', '{if isset($x) and not empty($y)}z{/if}',
    '{literal}{system("id")}{/literal}', '{* {$x|file_get_contents} *}', 'a { b } c', '{ldelim}', '{$amount|string_format:"%.2f"}',
];
foreach ($ok as $tpl) {
    check('allow list: accepts ' . $tpl, Api::smartyProblem($tpl) === null, (string) Api::smartyProblem($tpl));
}
$no = [
    '{$x|file_get_contents}', '{$x|@system}', '{system("id")}', '{if exec("id")}x{/if}', '{$f("id")}', '{$obj->run()}',
    '{\\Foo\\Bar::baz()}', '{math equation="1"}', '{fetch file="/etc/passwd"}', '{TRANSFER_PID}', '{$x|escape|passthru}',
    '{assign var="a" value=shell_exec("id")}',
];
foreach ($no as $tpl) {
    check('allow list: refuses ' . $tpl, Api::smartyProblem($tpl) !== null);
}
$s = store();
$h = hashOf($s, 'template', 9);
check('allow list: template.set refuses an unknown modifier with policy',
    call($s, 'template.set', ['id' => 9, 'message' => '<p>{$client_name|file_get_contents}</p>', 'expected_sha256' => $h])['error'] === 'policy');

$fails = $GLOBALS['ffc_fail'];
echo "\n{$GLOBALS['ffc_pass']} passed, " . count($fails) . " failed\n";
exit($fails === [] ? 0 : 1);
