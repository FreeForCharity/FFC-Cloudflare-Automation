<?php
/**
 * Request signing for the FFC admin API.
 *
 * A caller signs:   "<timestamp>\n<nonce>\n<key id>\n<sha256 hex of the raw body>"
 * with HMAC-SHA256 under the key named by X-FFC-Key-Id ("read", "write" or "secrets"),
 * and sends the hex digest as X-FFC-Signature.
 *
 * Pure functions only: no WHMCS, no database, so tests run without WHMCS.
 * Compatible with PHP 8.1 through 8.4.
 */

namespace FfcAdminApi;

final class Signature
{
    /** Seconds a signed request stays valid either side of the server clock. */
    public const MAX_SKEW_SECONDS = 300;

    /** Each key has its own scope of actions (Api::assertKeyMayRun). */
    public const KEY_IDS = ['read', 'write', 'secrets'];

    public static function stringToSign(string $timestamp, string $nonce, string $keyId, string $body): string
    {
        return $timestamp . "\n" . $nonce . "\n" . $keyId . "\n" . hash('sha256', $body);
    }

    public static function sign(string $key, string $timestamp, string $nonce, string $keyId, string $body): string
    {
        return hash_hmac('sha256', self::stringToSign($timestamp, $nonce, $keyId, $body), $key);
    }

    /**
     * Returns null when the request is valid, otherwise a short reason.
     * The reason is safe to return to the caller: it never contains key material.
     *
     * @param array<string,string> $keys key id => secret
     */
    public static function verify(
        array $keys,
        ?string $keyId,
        ?string $timestamp,
        ?string $nonce,
        ?string $signature,
        string $body,
        int $now
    ): ?string {
        if ($keyId === null || !in_array($keyId, self::KEY_IDS, true)) {
            return 'unknown key id';
        }
        if (!isset($keys[$keyId]) || strlen($keys[$keyId]) < 32) {
            return 'key not configured on server';
        }
        if ($timestamp === null || !preg_match('/^\d{9,11}$/', $timestamp)) {
            return 'bad timestamp';
        }
        if (abs($now - (int) $timestamp) > self::MAX_SKEW_SECONDS) {
            return 'timestamp outside the allowed window';
        }
        if ($nonce === null || !preg_match('/^[A-Fa-f0-9]{32,64}$/', $nonce)) {
            return 'bad nonce';
        }
        if ($signature === null || !preg_match('/^[a-f0-9]{64}$/', $signature)) {
            return 'bad signature format';
        }
        $expected = self::sign($keys[$keyId], $timestamp, $nonce, $keyId, $body);
        if (!hash_equals($expected, $signature)) {
            return 'signature mismatch';
        }
        return null;
    }
}
