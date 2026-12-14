<?php
/**
 * FFC: give cart items that lack one a stored item id.
 *
 * Why this exists
 * ---------------
 * The WHMCS 9 "Nexus Cart" view-cart / checkout page is a JavaScript app that
 * talks to /api/v2/cart. Items put in the cart by the classic route
 * (cart.php?a=add&pid=N, with or without the configure-product form) are stored
 * in the session WITHOUT an "item_id". On WHMCS 9.1.2 the cart API then invents
 * a different random id on every read, and POST /api/v2/cart/<id>/checkout
 * fails with HTTP 500 ("Internal error. Try again later."); the WHMCS error log
 * records: Undefined array key "item_id" in Cart/CartValidation.php.
 *
 * Every FFC entry point (store buttons, links from freeforcharity.org) uses the
 * classic route, so without this hook no applicant could reach checkout on the
 * new cart. Items added through the API already carry an id and are untouched.
 *
 * What it does
 * ------------
 * On every cart page load it walks the top-level session cart lists (products,
 * addons, domains, renewals, upgrades) and stores a random 8-character id on
 * each array item that has none. It never changes an id that is
 * already present, never removes anything, and touches nothing outside
 * $_SESSION['cart'].
 *
 * Second gap, same cause (found 2026-12-13)
 * ---------------------------------------
 * A FREE product (the charity applications) added by the classic route is
 * stored with an empty billing cycle. The cart API stores "free" for the same
 * product, and checkout fails with the same HTTP 500 when the cycle is empty.
 * So for product items whose billing cycle is empty, the hook looks up the
 * product's payment type and, only when it is "free", stores "free". Paid
 * products and items that already carry a cycle are never touched.
 *
 * It is harmless on the classic Standard Cart, which ignores the extra key
 * and already treats a free product as free whatever the stored cycle.
 * Remove the file once WHMCS fixes this upstream (tracked on issue #1897).
 */

if (!defined('WHMCS')) {
    die('This file cannot be accessed directly');
}

if (!function_exists('ffc_cart_new_item_id')) {
    /**
     * Random 8-character id of letters and digits. Ids issued by the WHMCS
     * 9.1.2 cart API were observed in that shape (for example "nsUjU6De").
     */
    function ffc_cart_new_item_id(): string
    {
        $alphabet = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';
        $max = strlen($alphabet) - 1;
        $id = '';
        for ($i = 0; $i < 8; $i++) {
            $id .= $alphabet[random_int(0, $max)];
        }
        return $id;
    }
}

if (!function_exists('ffc_cart_ensure_item_ids')) {
    /**
     * Store an item_id on each session cart item that lacks one.
     *
     * @return int number of items that were given an id
     */
    function ffc_cart_ensure_item_ids(): int
    {
        if (!isset($_SESSION['cart']) || !is_array($_SESSION['cart'])) {
            return 0;
        }
        $added = 0;
        // The item lists WHMCS keeps in the session cart.
        foreach (['products', 'addons', 'domains', 'renewals', 'upgrades'] as $list) {
            if (!isset($_SESSION['cart'][$list]) || !is_array($_SESSION['cart'][$list])) {
                continue;
            }
            foreach ($_SESSION['cart'][$list] as $key => $item) {
                if (!is_array($item)) {
                    continue;
                }
                // Anything already there is kept, whatever its type.
                if (isset($item['item_id']) && $item['item_id'] !== '') {
                    continue;
                }
                $_SESSION['cart'][$list][$key]['item_id'] = ffc_cart_new_item_id();
                $added++;
            }
        }
        return $added;
    }
}

if (!function_exists('ffc_cart_ensure_free_billing_cycle')) {
    /**
     * Store billingcycle "free" on session product items that have an empty
     * cycle and whose product is a free product.
     *
     * @param callable|null $payTypeOf maps a product id to its tblproducts
     *                                 paytype; defaults to a database lookup.
     * @return int number of items that were changed
     */
    function ffc_cart_ensure_free_billing_cycle(?callable $payTypeOf = null): int
    {
        if (!isset($_SESSION['cart']['products']) || !is_array($_SESSION['cart']['products'])) {
            return 0;
        }
        if ($payTypeOf === null) {
            $payTypeOf = function (int $pid) {
                return \WHMCS\Database\Capsule::table('tblproducts')->where('id', $pid)->value('paytype');
            };
        }
        $changed = 0;
        foreach ($_SESSION['cart']['products'] as $key => $item) {
            if (!is_array($item)) {
                continue;
            }
            // A cycle that is already there is kept, whatever it is.
            if (isset($item['billingcycle']) && $item['billingcycle'] !== '') {
                continue;
            }
            $pid = isset($item['pid']) ? (int) $item['pid'] : 0;
            if ($pid <= 0) {
                continue;
            }
            if ($payTypeOf($pid) !== 'free') {
                continue;
            }
            $_SESSION['cart']['products'][$key]['billingcycle'] = 'free';
            $changed++;
        }
        return $changed;
    }
}

// ClientAreaPageCart fires on every cart.php page (product list, configure,
// view cart, checkout) before the page is rendered, so the ids are stored
// before the Nexus Cart app makes its first API call.
add_hook('ClientAreaPageCart', 1, function ($vars) {
    try {
        ffc_cart_ensure_item_ids();
        ffc_cart_ensure_free_billing_cycle();
    } catch (\Throwable $e) {
        // Never break the cart page because of this hook, but leave a trace.
        if (function_exists('logActivity')) {
            try {
                logActivity('FFC cart item id hook failed: ' . get_class($e));
            } catch (\Throwable $ignored) {
            }
        }
    }
    return [];
});
