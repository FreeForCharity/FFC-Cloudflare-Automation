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
 *   - a small script that tells the two kinds of address in the help text
 *     apart. A freeforcharity.org / ffcadmin.org address becomes an "Open the
 *     guide for this question" button on its own line that opens in a new tab,
 *     so the applicant keeps the form. Any other address is a made-up sample
 *     (such as facebook.com/yourcharity): it is shown in a dashed box with an
 *     "Example" label and is never a link.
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
/* A live link to the FFC guide: its own line, looks like a button. */
.field-help-text a.ffc-guide-link {
    display: inline-block;
    margin-top: 6px;
    padding: 4px 12px;
    border: 1px solid #0b5cad;
    border-radius: 999px;
    background: #eef5fc;
    text-decoration: none !important;
}
.field-help-text a.ffc-guide-link:hover,
.field-help-text a.ffc-guide-link:focus {
    background: #0b5cad;
    color: #ffffff !important;
}
.field-help-text .ffc-guide-row {
    display: block;
}
/* A made-up sample address: labelled, monospace, not a link. */
.field-help-text .ffc-example {
    display: inline-block;
    padding: 1px 8px 1px 0;
    border: 1px dashed #6b7280;
    border-radius: 4px;
    background: #f3f4f6;
    color: #1f2937;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 13px;
    word-break: break-all;
}
.field-help-text .ffc-example::before {
    content: "Example";
    display: inline-block;
    margin-right: 8px;
    padding: 1px 6px;
    border-radius: 3px 0 0 3px;
    background: #4b5563;
    color: #ffffff;
    font-family: inherit;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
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
                var before = text.slice(last, match.index);
                var isGuide = /^https?:\/\/(www\.)?(freeforcharity\.org|ffcadmin\.org)(\/|$)/i.test(trimmed);
                if (isGuide) {
                    // The button says what it is, so a leading "Help:" is noise.
                    before = before.replace(/\s*Help:\s*$/i, '');
                }
                frag.appendChild(document.createTextNode(before));
                if (isGuide) {
                    // FFC's own guide: a live link on its own line.
                    var row = document.createElement('span');
                    row.className = 'ffc-guide-row';
                    var a = document.createElement('a');
                    a.className = 'ffc-guide-link';
                    a.href = trimmed;
                    a.textContent = 'Open the guide for this question \u2197';
                    a.title = trimmed;
                    a.target = '_blank';
                    a.rel = 'noopener noreferrer';
                    row.appendChild(a);
                    frag.appendChild(row);
                } else {
                    // Any other address is a made-up sample: labelled, never a
                    // link, so nobody clicks into a dead page.
                    var ex = document.createElement('span');
                    ex.className = 'ffc-example';
                    ex.textContent = trimmed;
                    frag.appendChild(ex);
                }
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
