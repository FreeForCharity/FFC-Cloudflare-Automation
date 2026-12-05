<?php
/**
 * Which IP sent this request, and is it allowed?
 *
 * freeforcharity.org sits behind Cloudflare, so REMOTE_ADDR is normally a Cloudflare
 * edge. CF-Connecting-IP is trusted ONLY when REMOTE_ADDR is inside Cloudflare's
 * published ranges; a request that reaches the origin directly cannot spoof it.
 * This mirrors WHMCS's own "Proxy IP Header = CF-Connecting-IP" + trusted-proxy
 * setup (docs/whmcs-apim-routing.md) without depending on WHMCS internals.
 *
 * Ranges: https://www.cloudflare.com/ips-v4 and /ips-v6, copied 2026-12-05.
 * The allowlist is APIM's static egress IP (apim-ffc-gateway-prod). Changing
 * either list is a reviewed PR.
 */

namespace FfcAdminApi;

final class ClientIp
{
    public const ALLOWED = ['20.231.116.111'];

    public const CLOUDFLARE = [
        '173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22',
        '141.101.64.0/18', '108.162.192.0/18', '190.93.240.0/20', '188.114.96.0/20',
        '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
        '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22',
        '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32', '2405:b500::/32',
        '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32',
    ];

    /** @param array<string,mixed> $server a $_SERVER-shaped array */
    public static function resolve(array $server): string
    {
        $remote = (string) ($server['REMOTE_ADDR'] ?? '');
        $cf = (string) ($server['HTTP_CF_CONNECTING_IP'] ?? '');
        if ($cf !== '' && self::inAny($remote, self::CLOUDFLARE) && filter_var($cf, FILTER_VALIDATE_IP)) {
            return $cf;
        }
        return $remote;
    }

    /** @param list<string> $allowed */
    public static function isAllowed(string $ip, array $allowed = self::ALLOWED): bool
    {
        return filter_var($ip, FILTER_VALIDATE_IP) !== false && in_array($ip, $allowed, true);
    }

    /** @param list<string> $cidrs */
    public static function inAny(string $ip, array $cidrs): bool
    {
        foreach ($cidrs as $cidr) {
            if (self::inCidr($ip, $cidr)) {
                return true;
            }
        }
        return false;
    }

    public static function inCidr(string $ip, string $cidr): bool
    {
        [$net, $bits] = explode('/', $cidr, 2);
        $ipBin = @inet_pton($ip);
        $netBin = @inet_pton($net);
        if ($ipBin === false || $netBin === false || strlen($ipBin) !== strlen($netBin)) {
            return false;
        }
        $bits = (int) $bits;
        $bytes = intdiv($bits, 8);
        if (substr($ipBin, 0, $bytes) !== substr($netBin, 0, $bytes)) {
            return false;
        }
        $rem = $bits % 8;
        if ($rem === 0) {
            return true;
        }
        $mask = chr((0xFF << (8 - $rem)) & 0xFF);
        return (($ipBin[$bytes] & $mask) === ($netBin[$bytes] & $mask));
    }
}
