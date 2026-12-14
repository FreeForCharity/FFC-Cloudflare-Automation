<?php

declare(strict_types=1);

namespace FfcLinkedInVerify;

/** The small public pages officers see. Every value is escaped. */
final class Page
{
    public static function e(string $s): string
    {
        return htmlspecialchars($s, ENT_QUOTES, 'UTF-8');
    }

    public static function send(int $status, string $title, string $bodyHtml): void
    {
        http_response_code($status);
        header('Content-Type: text/html; charset=utf-8');
        header('Cache-Control: no-store');
        header('X-Content-Type-Options: nosniff');
        header('X-Frame-Options: DENY');
        header('Referrer-Policy: no-referrer');
        header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; form-action 'self' https://www.linkedin.com; frame-ancestors 'none'");
        echo '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            . '<meta name="robots" content="noindex,nofollow"><title>' . self::e($title) . ' | Free For Charity</title>'
            . '<style>body{font-family:system-ui,Segoe UI,Arial,sans-serif;background:#f6f7f9;color:#1f2937;margin:0}'
            . 'main{max-width:560px;margin:8vh auto;background:#fff;border-radius:12px;padding:32px;box-shadow:0 2px 12px rgba(0,0,0,.08)}'
            . 'h1{font-size:1.4rem;margin-top:0}.btn{display:inline-block;background:#0a66c2;color:#fff;border:0;border-radius:24px;'
            . 'padding:12px 24px;font-size:1rem;cursor:pointer;text-decoration:none}small{color:#6b7280}</style></head><body><main>'
            . '<h1>' . self::e($title) . '</h1>' . $bodyHtml
            . '<p><small>Free For Charity, a 501(c)(3) nonprofit. <a href="https://freeforcharity.org/privacy-policy/">Privacy policy</a>.</small></p>'
            . '</main></body></html>';
    }

    /** Problems map to plain words; the reason codes never reach the page. */
    public static function problem(string $code): void
    {
        $msg = [
            'used' => 'This link was already used, so your LinkedIn sign-in is on file. Nothing more is needed.',
            'expired' => 'This link has expired. Please reply to your Free For Charity ticket and we will send a new one.',
            'state_expired' => 'The sign-in took too long. Please open the link from your ticket again.',
            'cancelled' => 'The LinkedIn sign-in was cancelled. You can open the link from your ticket again at any time.',
        ][$code] ?? 'This link is not valid. Please reply to your Free For Charity ticket and we will help.';
        self::send($code === 'used' ? 200 : 400, 'Verify with LinkedIn', '<p>' . self::e($msg) . '</p>');
    }
}
