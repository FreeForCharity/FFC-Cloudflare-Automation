<?php
/**
 * Tests for the checkout hooks in whmcs/hooks/: legal-status match, Company
 * Name and the "not sent yet" notice. WHMCS is stubbed; no network needed.
 *
 *   php tests/whmcs-hooks/run.php
 */

namespace WHMCS\Database {
    /** Answers the legal-status field lookup: pid 16 -> 3, pid 33 -> 106. */
    class Capsule
    {
        public static bool $broken = false;
        private int $relid = 0;

        public static function table(string $name): self
        {
            if (self::$broken) {
                throw new \RuntimeException('database down');
            }
            return new self();
        }

        public function where(string $column, $a, $b = null): self
        {
            if ($column === 'relid') {
                $this->relid = (int) $a;
            }
            return $this;
        }

        public function first(): ?object
        {
            $ids = [16 => 3, 33 => 106];
            return isset($ids[$this->relid]) ? (object) ['id' => $ids[$this->relid]] : null;
        }

        public function value(string $column)
        {
            return '';
        }
    }
}

namespace {
    define('WHMCS', true);
    $hooks = [];
    function add_hook(string $point, int $priority, callable $fn): void
    {
        global $hooks;
        $hooks[$point][] = $fn;
    }
    /** Run every callback of a point and flatten what they return. */
    function fire(string $point, array $vars): array
    {
        global $hooks;
        $out = [];
        foreach ($hooks[$point] ?? [] as $fn) {
            $out = array_merge($out, array_filter((array) $fn($vars)));
        }
        return $out;
    }

    $dir = __DIR__ . '/../../whmcs/hooks/';
    require $dir . 'ffc_status_product_match.php';
    require $dir . 'ffc_require_company.php';
    require $dir . 'ffc_application_not_sent_notice.php';

    $failed = 0;
    $check = static function (string $name, bool $ok) use (&$failed): void {
        echo ($ok ? 'PASS ' : 'FAIL ') . $name . "\n";
        $failed += $ok ? 0 : 1;
    };

    // The form step (Continue on cart.php?a=confproduct).
    $form = static function (int $pid, int $field, $answer): array {
        $_SESSION = ['cart' => ['products' => [['pid' => 42], ['pid' => $pid]]]];
        return fire('ShoppingCartValidateProductUpdate', ['i' => '1', 'customfield' => [$field => $answer]]);
    };
    $check('form: pre form refuses the approved answer', count($form(16, 3, '501c(3) Nonprofit')) === 1);
    foreach (['pre-501c(3) Nonprofit', 'US State Recognized Nonprofit', 'US Not-For-Profit', 'Other Charitable Organization', ''] as $a) {
        $check("form: pre form allows '{$a}'", $form(16, 3, $a) === []);
    }
    $check('form: 501(c)(3) form refuses a pre answer', count($form(33, 106, 'pre-501(c)(3)')) === 1);
    foreach (['501(c)(3) Food⸲ Water⸲ or Shelter Organization', '501(c)(19) Veterans Organization', 'Other Veterans Organization', 'Other 501(c)(3) Organization'] as $a) {
        $check("form: 501(c)(3) form allows '{$a}'", $form(33, 106, $a) === []);
    }
    $check('form: other products are never checked', $form(40, 3, '501c(3) Nonprofit') === []);
    $check('form: array answer is allowed', $form(16, 3, ['x']) === []);
    $_SESSION = [];
    $check('form: empty session is allowed', fire('ShoppingCartValidateProductUpdate', ['i' => '0', 'customfield' => [3 => '501c(3)']]) === []);
    $check('form: missing index is allowed', fire('ShoppingCartValidateProductUpdate', []) === []);

    // Checkout.
    $checkout = static function (array $products, array $vars = ['custtype' => 'new', 'companyname' => 'Org']): array {
        $_SESSION = ['cart' => ['products' => $products]];
        return fire('ShoppingCartValidateCheckout', $vars);
    };
    $check('checkout: mismatch refused', count($checkout([['pid' => 16, 'customfields' => [3 => '501c(3) Nonprofit']]])) === 1);
    $check('checkout: match allowed', $checkout([['pid' => 16, 'customfields' => [3 => 'pre-501c(3) Nonprofit']]]) === []);
    $check('checkout: no answers allowed', $checkout([['pid' => 16]]) === []);
    $check('checkout: blank Company Name refused', count($checkout([['pid' => 33]], ['custtype' => 'new', 'companyname' => ' '])) === 1);

    // Page scripts.
    $page = static function (string $script, ?string $a, array $products): string {
        $_SERVER['SCRIPT_NAME'] = $script;
        $_REQUEST = $a === null ? [] : ['a' => $a];
        $_SESSION = ['cart' => ['products' => $products]];
        return implode('', fire('ClientAreaFooterOutput', []));
    };
    $app = [['pid' => 16]];
    $check('notice on the cart page', str_contains($page('/hub/cart.php', 'view', $app), 'not sent yet'));
    $check('notice on the checkout page', str_contains($page('/hub/cart.php', 'checkout', $app), 'Last step'));
    $check('no notice on the form', !str_contains($page('/hub/cart.php', 'confproduct', $app), 'ffc-application-not-sent'));
    $check('no notice without an application', !str_contains($page('/hub/cart.php', 'view', [['pid' => 42]]), 'ffc-application-not-sent'));
    $check('Company Name label on cart and register', str_contains($page('/hub/cart.php', 'checkout', []), 'ffc-company-name-required')
        && str_contains($page('/hub/register.php', null, []), 'ffc-company-name-required'));
    $check('nothing on other pages', $page('/hub/index.php', 'view', $app) === '');

    // Fail open. The field lookup is cached per request, so ask for a new pid.
    \WHMCS\Database\Capsule::$broken = true;
    $check('database error: lookup gives null', ffc_status_match_field_id(99) === null);

    echo $failed === 0 ? "all passed\n" : "{$failed} failed\n";
    exit($failed === 0 ? 0 : 1);
}
