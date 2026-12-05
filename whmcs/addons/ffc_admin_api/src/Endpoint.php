<?php
/**
 * HTTP gatekeeping for endpoint.php. Order matters: the cheapest checks that do
 * not touch secrets run first, and nothing reaches Api until all have passed.
 *
 *   1. POST only, body at most 2 MB
 *   2. add-on activated in WHMCS (deactivating it is the off switch)
 *   3. caller IP is the APIM gateway (Cloudflare-aware, see ClientIp)
 *   4. HMAC signature valid for the named key, inside the time window
 *   5. nonce never seen before (replay protection)
 *
 * process() is pure apart from the Store, so tests drive it with fake $_SERVER data.
 */

namespace FfcAdminApi;

final class Endpoint
{
    public const MAX_BODY = 2097152;

    private const STATUS = [
        'bad_request' => 400, 'unauthorized' => 401, 'forbidden' => 403, 'not_found' => 404,
        'method' => 405, 'conflict' => 409, 'no_change' => 409, 'too_large' => 413, 'policy' => 422,
        'schema' => 503, 'read_only' => 423, 'disabled' => 503,
    ];

    /**
     * @param array<string,mixed> $server $_SERVER
     * @param array<string,string> $keys key id => secret
     * @return array{0:int,1:array<string,mixed>}
     */
    public static function process(array $server, string $body, Store $store, array $keys, int $now, ?callable $clock = null): array
    {
        if (($server['REQUEST_METHOD'] ?? '') !== 'POST') {
            return self::fail('method', 'POST only');
        }
        if (strlen($body) > self::MAX_BODY) {
            return self::fail('too_large', 'body over 2 MB');
        }
        if (!$store->addonActive()) {
            return self::fail('disabled', 'the FFC Admin API add-on is not activated in WHMCS');
        }
        $ip = ClientIp::resolve($server);
        if (!ClientIp::isAllowed($ip)) {
            error_log('ffc_admin_api: refused caller ' . $ip);
            return self::fail('forbidden', 'caller is not the APIM gateway');
        }
        $keyId = isset($server['HTTP_X_FFC_KEY_ID']) ? (string) $server['HTTP_X_FFC_KEY_ID'] : null;
        $why = Signature::verify(
            $keys,
            $keyId,
            isset($server['HTTP_X_FFC_TIMESTAMP']) ? (string) $server['HTTP_X_FFC_TIMESTAMP'] : null,
            isset($server['HTTP_X_FFC_NONCE']) ? (string) $server['HTTP_X_FFC_NONCE'] : null,
            isset($server['HTTP_X_FFC_SIGNATURE']) ? (string) $server['HTTP_X_FFC_SIGNATURE'] : null,
            $body,
            $now
        );
        if ($why !== null) {
            return self::fail('unauthorized', $why);
        }
        if (!$store->claimNonce(strtolower((string) $server['HTTP_X_FFC_NONCE']), $now)) {
            return self::fail('unauthorized', 'nonce already used (replay) or could not be recorded');
        }
        $request = json_decode($body, true);
        if (!is_array($request)) {
            return self::fail('bad_request', 'body must be a JSON object');
        }
        $resp = (new Api($store, $clock))->handle($request, (string) $keyId);
        $status = $resp['result'] === 'success' ? 200 : (self::STATUS[$resp['error']] ?? 400);
        return [$status, $resp];
    }

    /**
     * Reads the signing keys. The file lives in the cPanel account's home, outside
     * public_html, so it is never web-served and is not inside the Softaculous
     * backup of the WHMCS directory. Written by workflow 242 from Key Vault.
     *
     * @return array<string,string>
     */
    public static function loadKeys(string $path): array
    {
        if (!is_file($path) || !is_readable($path)) {
            return [];
        }
        $data = json_decode((string) file_get_contents($path), true);
        if (!is_array($data)) {
            return [];
        }
        $keys = [];
        foreach (Signature::KEY_IDS as $id) {
            if (isset($data[$id]) && is_string($data[$id])) {
                $keys[$id] = $data[$id];
            }
        }
        return $keys;
    }

    /** Default key path: <cPanel home>/.ffc_admin_api/keys.json, from WHMCS's ROOTDIR (<home>/public_html/hub). */
    public static function defaultKeyPath(string $whmcsRoot): string
    {
        return dirname($whmcsRoot, 2) . '/.ffc_admin_api/keys.json';
    }

    /** @param array<string,mixed> $extra @return array{0:int,1:array<string,mixed>} */
    private static function fail(string $kind, string $message, array $extra = []): array
    {
        return [self::STATUS[$kind] ?? 400, ['result' => 'error', 'error' => $kind, 'message' => $message] + $extra];
    }
}
