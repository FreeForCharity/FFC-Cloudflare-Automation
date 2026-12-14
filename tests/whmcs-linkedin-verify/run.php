<?php
/**
 * Tests for the FFC Verify with LinkedIn add-on (whmcs/addons/ffc_linkedin_verify).
 * No WHMCS or network needed: only src/Flow.php is exercised.
 *
 *   php tests/whmcs-linkedin-verify/run.php
 */

declare(strict_types=1);

require __DIR__ . '/../../whmcs/addons/ffc_linkedin_verify/src/Flow.php';

use FfcLinkedInVerify\Flow;

$pass = 0;
$fail = [];
$check = static function (string $name, bool $ok) use (&$pass, &$fail): void {
    if ($ok) {
        $pass++;
        echo "PASS {$name}\n";
    } else {
        $fail[] = $name;
        echo "FAIL {$name}\n";
    }
};

$now = strtotime('2026-12-13 12:00:00 UTC');
$at = static fn (int $secondsAgo): string => gmdate('Y-m-d H:i:s', $now - $secondsAgo);

$s = Flow::newSecret();
$check('secret is 48 hex chars', Flow::wellFormed($s));
$check('two secrets differ', $s !== Flow::newSecret());
$check('malformed token refused', !Flow::wellFormed('abc') && !Flow::wellFormed(str_repeat('g', 48)) && !Flow::wellFormed($s . "\n"));
$check('hash is sha256 hex and not the secret', Flow::hash($s) === hash('sha256', $s) && Flow::hash($s) !== $s);

$check('unknown link', Flow::linkProblem(null, $now) === 'unknown');
$check('fresh pending link usable', Flow::linkProblem(['status' => 'pending', 'created_at' => $at(3600)], $now) === null);
$check('link expires after 21 days', Flow::linkProblem(['status' => 'pending', 'created_at' => $at(Flow::LINK_TTL + 1)], $now) === 'expired');
$check('verified link cannot be reused', Flow::linkProblem(['status' => 'verified', 'created_at' => $at(60)], $now) === 'used');
$check('revoked link refused', Flow::linkProblem(['status' => 'revoked', 'created_at' => $at(60)], $now) === 'revoked');
$check('bad created_at counts as expired', Flow::linkProblem(['status' => 'pending', 'created_at' => 'nonsense'], $now) === 'expired');

$row = ['status' => 'pending', 'created_at' => $at(3600), 'state_at' => $at(60)];
$check('fresh state usable', Flow::stateProblem($row, $now) === null);
$check('state expires after 15 minutes', Flow::stateProblem(['state_at' => $at(Flow::STATE_TTL + 1)] + $row, $now) === 'state_expired');
$check('state without start time refused', Flow::stateProblem(['state_at' => null] + $row, $now) === 'state_expired');
$check('state on a used link refused', Flow::stateProblem(['status' => 'verified'] + $row, $now) === 'used');

$u = Flow::authorizeUrl('cid', Flow::DEFAULT_REDIRECT, $s);
parse_str((string) parse_url($u, PHP_URL_QUERY), $q);
$check('authorize URL host', str_starts_with($u, 'https://www.linkedin.com/oauth/v2/authorization?'));
$check('authorize URL fields', $q['response_type'] === 'code' && $q['client_id'] === 'cid' && $q['state'] === $s
    && $q['redirect_uri'] === Flow::DEFAULT_REDIRECT && $q['scope'] === 'openid profile email');

$tr = Flow::tokenRequest('c0de', 'cid', 'sec', Flow::DEFAULT_REDIRECT);
$check('token request', $tr === ['grant_type' => 'authorization_code', 'code' => 'c0de', 'client_id' => 'cid',
    'client_secret' => 'sec', 'redirect_uri' => Flow::DEFAULT_REDIRECT]);
$check('access token parsed', Flow::accessToken('{"access_token":"AQX","expires_in":5183999}') === 'AQX');
$check('missing access token', Flow::accessToken('{"error":"invalid_request"}') === null && Flow::accessToken('nope') === null);

$info = Flow::parseUserinfo('{"sub":"abc123","name":"Jane Doe","given_name":"Jane","family_name":"Doe","email":"jane@example.org","email_verified":true,"picture":"x"}');
$check('userinfo parsed', $info === ['sub' => 'abc123', 'name' => 'Jane Doe', 'email' => 'jane@example.org', 'email_verified' => true]);
$check('userinfo name from parts', (Flow::parseUserinfo('{"sub":"a","given_name":"Jo","family_name":"Ng"}')['name'] ?? '') === 'Jo Ng');
$check('userinfo without sub refused', Flow::parseUserinfo('{"name":"Jane"}') === null);
$check('userinfo bad email refused', Flow::parseUserinfo('{"sub":"a","name":"J","email":"not-an-email"}') === null);
$check('email_verified must be literal true', Flow::parseUserinfo('{"sub":"a","name":"J","email":"j@x.org","email_verified":"true"}')['email_verified'] === false);

$dir = sys_get_temp_dir() . '/ffcli' . bin2hex(random_bytes(4));
mkdir($dir);
file_put_contents("$dir/ok.json", '{"client_id":"cid","client_secret":"0123456789"}');
file_put_contents("$dir/short.json", '{"client_id":"cid","client_secret":"x"}');
file_put_contents("$dir/http.json", '{"client_id":"cid","client_secret":"0123456789","redirect_uri":"http://evil.example/cb"}');
$check('config loads with default redirect', Flow::loadConfig("$dir/ok.json") === ['client_id' => 'cid', 'client_secret' => '0123456789', 'redirect_uri' => Flow::DEFAULT_REDIRECT]);
$check('config with short secret refused', Flow::loadConfig("$dir/short.json") === null);
$check('missing config refused', Flow::loadConfig("$dir/none.json") === null);
$check('non-https redirect ignored', (Flow::loadConfig("$dir/http.json")['redirect_uri'] ?? '') === Flow::DEFAULT_REDIRECT);
array_map('unlink', glob("$dir/*.json"));
rmdir($dir);

$check('config path is outside public_html', Flow::defaultConfigPath('/home/u/public_html/hub') === '/home/u/.ffc_linkedin_verify/config.json');
$note = Flow::orderNote('Officer 2', ['name' => 'Jane Doe', 'email' => '', 'email_verified' => false], '2026-12-13 12:00:00');
$check('order note without email', str_contains($note, '"Jane Doe"') && str_contains($note, 'email not shared'));

echo "\n{$pass} passed, " . count($fail) . " failed\n";
exit($fail === [] ? 0 : 1);
