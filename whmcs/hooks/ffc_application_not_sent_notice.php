<?php
/**
 * FFC: tell applicants on the cart and checkout pages that the application is
 * not sent yet.
 *
 * Why this exists
 * ---------------
 * A charity application is a WHMCS order. After about 70 questions the
 * applicant presses Continue and lands on a page called "Shopping Cart" with a
 * $0.00 item. Nothing there says that two steps are left (Checkout, then the
 * account form and Complete Order). In December 2026 applicants wrote that they
 * had submitted while no order existed.
 *
 * What it does
 * ------------
 * On cart.php?a=view and cart.php?a=checkout, only while one of the two
 * applications (pid 16 or 33) is in the cart, a script puts one notice under
 * the breadcrumb. It changes no data, no template file and no price or button.
 * The text is a constant and is written with textContent.
 *
 * Fail-safe: any unexpected input means no notice. Removing the file removes
 * the behaviour at once.
 */

if (!defined('WHMCS')) {
    die('This file cannot be accessed directly');
}

if (!function_exists('ffc_application_notice_text')) {
    /**
     * The notice for this page, or null when none belongs on it.
     *
     * @param mixed $action   the cart.php "a" value
     * @param mixed $products the session cart's product list
     */
    function ffc_application_notice_text(string $script, $action, $products): ?string
    {
        if (basename($script) !== 'cart.php' || !is_array($products)) {
            return null;
        }
        $hasApplication = false;
        foreach ($products as $product) {
            if (is_array($product) && in_array((int) ($product['pid'] ?? 0), [16, 33], true)) {
                $hasApplication = true;
                break;
            }
        }
        if (!$hasApplication) {
            return null;
        }
        if ($action === 'view') {
            return 'Your application is not sent yet. Press Checkout, fill in your account details, '
                . 'then press Complete Order. You are done when you see an order number.';
        }
        if ($action === 'checkout') {
            return 'Last step: your application is sent only after you press Complete Order at the '
                . 'bottom of this page and see an order number. Questions? Text 520-222-8104.';
        }
        return null;
    }
}

if (!function_exists('ffc_application_notice_script')) {
    function ffc_application_notice_script(string $text): string
    {
        $json = json_encode($text, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT);
        if ($json === false) {
            return '';
        }
        return <<<HTML
<script id="ffc-application-not-sent">
(function () {
    function run() {
        var crumb = document.querySelector('nav[aria-label="breadcrumb"]');
        if (!crumb || document.getElementById('ffc-application-notice')) {
            return;
        }
        var box = document.createElement('div');
        box.id = 'ffc-application-notice';
        box.setAttribute('role', 'status');
        box.style.cssText = 'max-width:1110px;margin:16px auto 0;padding:14px 18px;'
            + 'border:1px solid #b45309;border-left-width:6px;border-radius:6px;'
            + 'background:#fffbeb;color:#1f2937;font-size:17px;line-height:1.5;font-weight:600;';
        box.textContent = {$json};
        crumb.insertAdjacentElement('afterend', box);
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', run);
    } else {
        run();
    }
})();
</script>
HTML;
    }
}

add_hook('ClientAreaFooterOutput', 1, function ($vars) {
    try {
        $text = ffc_application_notice_text(
            (string) ($_SERVER['SCRIPT_NAME'] ?? ''),
            $_REQUEST['a'] ?? null,
            $_SESSION['cart']['products'] ?? null
        );
        return $text === null ? '' : ffc_application_notice_script($text);
    } catch (\Throwable $e) {
        return '';
    }
});
