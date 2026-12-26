<?php

/**
 * ffc_status_product_match.php  —  FFC checkout-validation hook
 * =============================================================================
 *
 * PURPOSE
 *   Steers applicants who selected the WRONG onboarding product for their IRS
 *   status to the correct one, BEFORE an order is placed. Two onboarding
 *   products exist:
 *       pid 16  = Pre-501(c)(3) Charity Onboarding   (not yet IRS-approved)
 *       pid 33  = 501(c)(3) Charity Onboarding       (IRS-approved 501(c)(3))
 *   Each product asks a "What is the legal status of your organization?"
 *   custom field. If the answer contradicts the product chosen, checkout is
 *   blocked with a friendly message pointing at the right product. This keeps
 *   us collecting the right onboarding information for each applicant.
 *
 * FAIL-OPEN GUARANTEE (safety is paramount — this hook runs on EVERY order)
 *   A checkout hook that throws or misbehaves can break ALL orders for ALL
 *   applicants. Therefore this hook is deliberately fail-OPEN: every code path
 *   is wrapped in try/catch, and on ANY exception, missing session data,
 *   unreadable custom field, or unresolved field id it returns [] (an empty
 *   array), which allows the order to proceed. It is read-only: no writes, no
 *   external/network calls. The worst a bug here can do is fail to catch a
 *   mis-filed order — never block a legitimate charity.
 *
 * HOW TO DISABLE / ROLL BACK
 *   Delete this single file:
 *       public_html/hub/includes/hooks/ffc_status_product_match.php
 *   WHMCS auto-discovers hooks by presence in that directory; removing the file
 *   removes the behavior instantly, with no config change or restart.
 *
 * SOURCE OF TRUTH / DEPLOYMENT
 *   Version-controlled here (canonical):
 *       whmcs/hooks/ffc_status_product_match.php
 *     in FreeForCharity/FFC-Cloudflare-Automation.
 *   Deployed to production WHMCS at:
 *       public_html/hub/includes/hooks/ffc_status_product_match.php
 *   Edit here, review via PR, then redeploy over FTPS. Never edit on the server.
 *
 * WHMCS API NOTES (verified against WHMCS 8.x developer docs)
 *   - Action point: ShoppingCartValidateCheckout. Fires server-side during
 *     checkout completion, before order/invoice creation. Returning a non-empty
 *     array of error strings (or a single string) blocks checkout and displays
 *     those messages to the applicant. Returning [] allows the order.
 *   - Cart shape: the products in the cart are read from
 *     $_SESSION['cart']['products']. Each entry is an associative array with a
 *     'pid' (product id) and a 'customfields' map. ASSUMPTION (documented per
 *     WHMCS 8.x behavior): 'customfields' is keyed by the custom field's
 *     numeric id => submitted value. If that shape is ever absent or different,
 *     the guarded reads below simply skip and the hook falls through to [].
 *   - Field ids differ per product (on pid 16 the legal-status field is id 3;
 *     on pid 33 it is id 106). We do NOT hardcode these: we resolve the id by
 *     NAME via a Capsule query on tblcustomfields (relid = pid, fieldname LIKE
 *     '%legal status%'), so the hook survives field renumbering. Result cached
 *     per pid for the duration of the request.
 *
 *   - Second action point: ShoppingCartValidateProductUpdate. Fires when the
 *     applicant presses Continue on the application form (cart.php?a=confproduct).
 *     It receives the request variables: 'i' is the cart index of the product
 *     and 'customfield' maps field id => submitted value. Returned errors are
 *     shown on the form itself, with the answers still in place.
 *
 * TWO CHECKS, SAME RULE (2026-12-26)
 *   Checking only at checkout told applicants about a wrong answer after they
 *   had left the form, and the WHMCS 9 cart page has no way back to edit an
 *   answer, so the whole application had to be filled in again. The rule now
 *   runs first on the form step; the checkout check stays as the backstop.
 *
 * @refs FreeForCharity/FFC-Cloudflare-Automation#697 #678
 */

use WHMCS\Database\Capsule;

if (!defined('WHMCS')) {
    die('This file cannot be accessed directly');
}

if (!function_exists('ffc_status_match_field_id')) {
    /**
     * Resolve the numeric custom-field id for the "legal status" question on a
     * given product, by NAME (survives field renumbering). Returns null if it
     * cannot be resolved; callers treat null as "cannot validate, allow".
     */
    function ffc_status_match_field_id(int $pid): ?int
    {
        // Per-request cache, keyed by pid.
        static $cache = [];
        if (array_key_exists($pid, $cache)) {
            return $cache[$pid];
        }
        $fieldId = null;
        try {
            $row = Capsule::table('tblcustomfields')
                ->where('type', 'product')
                ->where('relid', $pid)
                ->where('fieldname', 'like', '%legal status%')
                ->first();
            if ($row !== null && isset($row->id)) {
                $fieldId = (int) $row->id;
            }
        } catch (\Throwable $e) {
            // Fail open: unresolved field id means no validation here.
            $fieldId = null;
        }
        $cache[$pid] = $fieldId;
        return $fieldId;
    }
}

if (!function_exists('ffc_status_match_error')) {
    /**
     * The error for a legal-status answer that contradicts the product, or null
     * when the two agree, the answer is blank or the product is not one of the
     * two onboarding products.
     *
     * @param mixed $answer the submitted answer
     */
    function ffc_status_match_error(int $pid, $answer): ?string
    {
        $PRE_501C3_PID = 16;
        $FULL_501C3_PID = 33;

        if ($pid !== $PRE_501C3_PID && $pid !== $FULL_501C3_PID) {
            return null;
        }
        if (!is_scalar($answer)) {
            return null; // unexpected shape: fail open
        }
        $status = strtolower(trim((string) $answer));
        if ($status === '') {
            return null; // Blank answer: allow (WHMCS checks required fields).
        }

        // Classify the answer. "pre" / "not yet determined" markers win over
        // a full-501c3 match, so an ambiguous answer errs toward allowing.
        $isPre =
            strpos($status, 'pre') !== false ||
            strpos($status, 'not yet') !== false ||
            strpos($status, 'not-yet') !== false ||
            strpos($status, 'determined') !== false ||
            strpos($status, 'pending') !== false ||
            strpos($status, 'applying') !== false;

        $mentions501 = strpos($status, '501') !== false;
        $mentionsC3 =
            strpos($status, '(3)') !== false ||
            strpos($status, 'c3') !== false ||
            strpos($status, 'c(3)') !== false;
        $isFull = $mentions501 && $mentionsC3 && !$isPre;

        if ($pid === $PRE_501C3_PID && $isFull) {
            // On the Pre-501(c)(3) form but says they ARE an approved 501(c)(3).
            return 'This is the Pre-501(c)(3) application, but your answer to "What is the legal '
                . 'status of your organization?" is an approved 501(c)(3). If the IRS has not '
                . 'approved you yet, change that answer to pre-501c(3). If you are approved, please '
                . 'use the 501(c)(3) application instead: https://freeforcharity.org/501c3/';
        }
        if ($pid === $FULL_501C3_PID && $isPre) {
            // On the 501(c)(3) form but says they are NOT yet approved.
            return 'This is the 501(c)(3) application, but your answer to "What is the legal status '
                . 'of your organization?" says you are not yet approved. Please use the '
                . 'Pre-501(c)(3) application instead: https://freeforcharity.org/pre501c3/';
        }
        return null;
    }
}

// The application form: checked when the applicant presses Continue, while the
// answers are still on the page.
add_hook('ShoppingCartValidateProductUpdate', 1, function ($vars) {
    try {
        if (!is_array($vars) || !isset($vars['i']) || !is_scalar($vars['i'])) {
            return [];
        }
        $product = $_SESSION['cart']['products'][(int) $vars['i']] ?? null;
        if (!is_array($product) || !isset($product['pid'])) {
            return [];
        }
        $pid = (int) $product['pid'];
        $fieldId = ffc_status_match_field_id($pid);
        $answers = $vars['customfield'] ?? null;
        if ($fieldId === null || !is_array($answers) || !array_key_exists($fieldId, $answers)) {
            return [];
        }
        $error = ffc_status_match_error($pid, $answers[$fieldId]);
        return $error === null ? [] : [$error];
    } catch (\Throwable $e) {
        // FAIL OPEN: never let a hook error block a legitimate charity.
        return [];
    }
});

// Checkout: the backstop.
add_hook('ShoppingCartValidateCheckout', 1, function ($vars) {
    try {
        // No cart / unexpected shape: nothing to validate, allow the order.
        if (
            empty($_SESSION['cart']['products']) ||
            !is_array($_SESSION['cart']['products'])
        ) {
            return [];
        }
        $errors = [];
        foreach ($_SESSION['cart']['products'] as $product) {
            if (!is_array($product) || !isset($product['pid'])) {
                continue;
            }
            $pid = (int) $product['pid'];
            $fieldId = ffc_status_match_field_id($pid);
            // customfields is assumed keyed by fieldid => value (WHMCS 8.x).
            $answers = $product['customfields'] ?? null;
            if ($fieldId === null || !is_array($answers) || !array_key_exists($fieldId, $answers)) {
                continue; // Cannot check, allow.
            }
            $error = ffc_status_match_error($pid, $answers[$fieldId]);
            if ($error !== null) {
                $errors[] = $error;
            }
        }
        return $errors;
    } catch (\Throwable $e) {
        // FAIL OPEN: never let a hook error block a legitimate charity's order.
        return [];
    }
});
