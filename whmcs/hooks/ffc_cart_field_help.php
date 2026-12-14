<?php
/**
 * FFC: make the help text under order-form fields readable, and its links
 * clickable.
 *
 * Why this exists
 * ---------------
 * The charity applications (pid 16 and 33) carry about 70 custom fields, each
 * with a description that tells the applicant what to enter and links to the
 * matching section of https://freeforcharity.org/501c3/. The order form prints
 * that description in a <span class="field-help-text"> at 12px, weight 300, in
 * light grey (#9ca3af) on a light page: about 2.5:1 contrast, well under the
 * WCAG AA minimum of 4.5:1. The links in it are plain text, so an applicant
 * has to copy and paste each one. Reported by Clarke on 2026-12-13.
 *
 * What it does
 * ------------
 * On cart.php pages only, it adds:
 *   - a small style block: help text in dark grey (#374151, about 10:1 on
 *     white), 14px, normal weight; links in blue and underlined;
 *   - a small script that turns each freeforcharity.org / ffcadmin.org address
 *     inside the help text into a link that opens in a new tab, so the
 *     applicant keeps the form. Example addresses on other sites (such as
 *     facebook.com/yourcharity) stay plain text.
 *
 * It changes no data, no template file and no field text. It applies to every
 * order form (Standard Cart and the ffc_cart child) because both print the
 * same class. Removing the file removes the behaviour at once.
 */

if (!defined('WHMCS')) {
    die('This file cannot be accessed directly');
}

if (!function_exists('ffc_cart_field_help_is_cart_page')) {
    /**
     * True when the running script is the client-area cart.php.
     */
    function ffc_cart_field_help_is_cart_page(): bool
    {
        $script = isset($_SERVER['SCRIPT_NAME']) ? (string) $_SERVER['SCRIPT_NAME'] : '';
        return basename($script) === 'cart.php';
    }
}

if (!function_exists('ffc_cart_field_help_style')) {
    function ffc_cart_field_help_style(): string
    {
        return <<<'HTML'
<style id="ffc-cart-field-help">
.field-help-text {
    display: block;
    margin-top: 6px;
    color: #374151 !important;
    font-size: 14px !important;
    font-weight: 400 !important;
    line-height: 1.5;
}
.field-help-text a {
    color: #0b5cad !important;
    text-decoration: underline !important;
    font-weight: 600;
    word-break: break-word;
}
.field-help-text a:hover,
.field-help-text a:focus {
    color: #083f78 !important;
}
</style>
HTML;
    }
}

if (!function_exists('ffc_cart_field_help_script')) {
    function ffc_cart_field_help_script(): string
    {
        // The link is built with createElement and textContent, never by
        // writing HTML, so nothing in a field description can inject markup.
        return <<<'HTML'
<script id="ffc-cart-field-help-links">
(function () {
    function linkify(root) {
        var pattern = /https?:\/\/[^\s<>"']+/g;
        var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
        var nodes = [];
        var node;
        while ((node = walker.nextNode())) {
            if (node.parentNode && node.parentNode.nodeName === 'A') {
                continue;
            }
            if (node.nodeValue.indexOf('http') !== -1) {
                nodes.push(node);
            }
        }
        nodes.forEach(function (textNode) {
            var text = textNode.nodeValue;
            var frag = document.createDocumentFragment();
            var last = 0;
            var match;
            pattern.lastIndex = 0;
            while ((match = pattern.exec(text))) {
                var url = match[0];
                // Sentence punctuation after an address is not part of it.
                var trimmed = url.replace(/[.,;:!?)\]]+$/, '');
                // Only FFC's own help pages become links. The descriptions also
                // hold made-up example addresses (facebook.com/yourcharity),
                // which must stay plain text so nobody clicks into a dead page.
                if (!/^https?:\/\/(www\.)?(freeforcharity\.org|ffcadmin\.org)(\/|$)/i.test(trimmed)) {
                    continue;
                }
                frag.appendChild(document.createTextNode(text.slice(last, match.index)));
                var a = document.createElement('a');
                a.href = trimmed;
                a.textContent = trimmed;
                a.target = '_blank';
                a.rel = 'noopener noreferrer';
                frag.appendChild(a);
                last = match.index + trimmed.length;
            }
            if (last === 0) {
                return;
            }
            frag.appendChild(document.createTextNode(text.slice(last)));
            textNode.parentNode.replaceChild(frag, textNode);
        });
    }
    function run() {
        var blocks = document.querySelectorAll('.field-help-text');
        for (var i = 0; i < blocks.length; i++) {
            try {
                linkify(blocks[i]);
            } catch (e) {
                // Leave the plain text as it was.
            }
        }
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

add_hook('ClientAreaHeadOutput', 1, function ($vars) {
    return ffc_cart_field_help_is_cart_page() ? ffc_cart_field_help_style() : '';
});

add_hook('ClientAreaFooterOutput', 1, function ($vars) {
    return ffc_cart_field_help_is_cart_page() ? ffc_cart_field_help_script() : '';
});
