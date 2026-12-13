<?php

declare(strict_types=1);

namespace FfcLinkedInVerify;

/**
 * Pure logic for "Verify with LinkedIn" (no WHMCS, no network): links, state,
 * the LinkedIn URLs and parsing what LinkedIn returns. Tested by
 * tests/whmcs-linkedin-verify/run.php.
 *
 * Flow: FFC staff create a one-time link for an officer of an order. The officer
 * opens start.php?t=<link token>, signs in at LinkedIn (OpenID Connect, scopes
 * openid profile email), and LinkedIn sends them to callback.php with a code.
 * callback.php swaps the code for a token using the app secret (server side
 * only), reads /v2/userinfo once, stores name + email on the row and throws the
 * token away.
 */
final class Flow
{
    public const VERSION = '1.0.0';
    public const TABLE = 'mod_ffc_linkedin_verify';
    public const AUTHORIZE_URL = 'https://www.linkedin.com/oauth/v2/authorization';
    public const TOKEN_URL = 'https://www.linkedin.com/oauth/v2/accessToken';
    public const USERINFO_URL = 'https://api.linkedin.com/v2/userinfo';
    public const SCOPES = 'openid profile email';
    public const DEFAULT_REDIRECT = 'https://freeforcharity.org/hub/modules/addons/ffc_linkedin_verify/callback.php';
    /** A link stays usable for 21 days after staff create it. */
    public const LINK_TTL = 21 * 86400;
    /** A sign-in must come back within 15 minutes of leaving start.php. */
    public const STATE_TTL = 900;

    /** 48 hex characters from the OS random source. */
    public static function newSecret(): string
    {
        return bin2hex(random_bytes(24));
    }

    /** Tokens are stored only as SHA-256 hashes, so a database read cannot replay a link. */
    public static function hash(string $secret): string
    {
        return hash('sha256', $secret);
    }

    /** Accepts only what newSecret() makes; anything else is refused before a lookup. */
    public static function wellFormed(string $secret): bool
    {
        return (bool) preg_match('/\A[0-9a-f]{48}\z/', $secret);
    }

    /**
     * @param array<string,mixed>|null $row
     * @return string|null null when usable, otherwise the reason
     */
    public static function linkProblem(?array $row, int $now): ?string
    {
        if ($row === null) {
            return 'unknown';
        }
        if (($row['status'] ?? '') === 'verified') {
            return 'used';
        }
        if (($row['status'] ?? '') === 'revoked') {
            return 'revoked';
        }
        $createdAt = (string) ($row['created_at'] ?? '');
        $created = $createdAt === '' ? false : strtotime($createdAt . ' UTC');
        if ($created === false || $now - $created > self::LINK_TTL) {
            return 'expired';
        }
        return null;
    }

    /**
     * @param array<string,mixed>|null $row
     */
    public static function stateProblem(?array $row, int $now): ?string
    {
        $problem = self::linkProblem($row, $now);
        if ($problem !== null) {
            return $problem;
        }
        $startedAt = (string) ($row['state_at'] ?? '');
        $started = $startedAt === '' ? false : strtotime($startedAt . ' UTC');
        if ($started === false || $now - $started > self::STATE_TTL) {
            return 'state_expired';
        }
        return null;
    }

    public static function authorizeUrl(string $clientId, string $redirectUri, string $state): string
    {
        return self::AUTHORIZE_URL . '?' . http_build_query([
            'response_type' => 'code',
            'client_id' => $clientId,
            'redirect_uri' => $redirectUri,
            'state' => $state,
            'scope' => self::SCOPES,
        ], '', '&', PHP_QUERY_RFC3986);
    }

    /** @return array<string,string> form fields for the token request */
    public static function tokenRequest(string $code, string $clientId, string $clientSecret, string $redirectUri): array
    {
        return [
            'grant_type' => 'authorization_code',
            'code' => $code,
            'client_id' => $clientId,
            'client_secret' => $clientSecret,
            'redirect_uri' => $redirectUri,
        ];
    }

    /** Pulls the access token out of LinkedIn's token response; null if missing. */
    public static function accessToken(string $json): ?string
    {
        $d = json_decode($json, true);
        $t = is_array($d) ? ($d['access_token'] ?? null) : null;
        return is_string($t) && $t !== '' ? $t : null;
    }

    /**
     * Keeps only the fields FFC records. Anything unexpected is refused.
     *
     * @return array{sub:string,name:string,email:string,email_verified:bool}|null
     */
    public static function parseUserinfo(string $json): ?array
    {
        $d = json_decode($json, true);
        if (!is_array($d) || !is_string($d['sub'] ?? null) || $d['sub'] === '') {
            return null;
        }
        $name = trim((string) ($d['name'] ?? trim(($d['given_name'] ?? '') . ' ' . ($d['family_name'] ?? ''))));
        $email = (string) ($d['email'] ?? '');
        if ($name === '' || ($email !== '' && filter_var($email, FILTER_VALIDATE_EMAIL) === false)) {
            return null;
        }
        return [
            'sub' => mb_substr($d['sub'], 0, 64),
            'name' => mb_substr($name, 0, 190),
            'email' => mb_substr($email, 0, 190),
            'email_verified' => ($d['email_verified'] ?? false) === true,
        ];
    }

    /**
     * Reads the config file kept OUTSIDE public_html (written by workflow 247 from Key Vault).
     *
     * @return array{client_id:string,client_secret:string,redirect_uri:string}|null
     */
    public static function loadConfig(string $path): ?array
    {
        if (!is_file($path) || !is_readable($path)) {
            return null;
        }
        $d = json_decode((string) file_get_contents($path), true);
        if (!is_array($d) || !is_string($d['client_id'] ?? null) || !is_string($d['client_secret'] ?? null)
            || $d['client_id'] === '' || strlen($d['client_secret']) < 8) {
            return null;
        }
        $redirect = is_string($d['redirect_uri'] ?? null) && str_starts_with($d['redirect_uri'], 'https://')
            ? $d['redirect_uri'] : self::DEFAULT_REDIRECT;
        return ['client_id' => $d['client_id'], 'client_secret' => $d['client_secret'], 'redirect_uri' => $redirect];
    }

    /** <cPanel home>/.ffc_linkedin_verify/config.json, next to the admin API's keys folder. */
    public static function defaultConfigPath(string $whmcsRoot): string
    {
        return dirname($whmcsRoot, 2) . '/.ffc_linkedin_verify/config.json';
    }

    /** The note appended to the order's admin notes (staff-only in WHMCS). */
    public static function orderNote(string $label, array $info, string $whenUtc): string
    {
        return sprintf(
            '[FFC Verify with LinkedIn] %s signed in as "%s" (email %s%s) on %s UTC.',
            $label,
            $info['name'],
            $info['email'] !== '' ? $info['email'] : 'not shared',
            $info['email_verified'] ? ', verified by LinkedIn' : '',
            $whenUtc
        );
    }
}
