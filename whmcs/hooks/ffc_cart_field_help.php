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
 *   - a small script that makes every http(s) address in the help text a link
 *     that opens in a new tab (so the applicant keeps the form) and tells the
 *     kinds apart by the words in front of the address:
 *       "Help: <address>"                 -> an "Open the guide for this
 *                                            question" button on its own line;
 *       "e.g." / "for example <address>"  -> a dashed box with an "Example" tag
 *                                            (the samples are FFC's real pages);
 *       anything else                     -> an ordinary underlined link.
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
/* A sample of what to paste: a real page, labelled "Example". */
.field-help-text a.ffc-example {
    display: inline-block;
    padding: 1px 8px 1px 0;
    border: 1px dashed #6b7280;
    border-radius: 4px;
    background: #f3f4f6;
    color: #1f2937 !important;
    text-decoration: underline !important;
    font-weight: 400;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 13px;
    word-break: break-all;
}
.field-help-text a.ffc-example::before {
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
            var prevKind = '';
            pattern.lastIndex = 0;
            while ((match = pattern.exec(text))) {
                var url = match[0];
                // Sentence punctuation after an address is not part of it.
                var trimmed = url.replace(/[.,;:!?)\]]+$/, '');
                var before = text.slice(last, match.index);
                // What the sentence says about the address decides how it looks.
                var kind = 'link';
                if (/Help:\s*$/i.test(before)) {
                    kind = 'guide';
                } else if (/(e\.g\.|for example|example)[^.]*$/i.test(before)) {
                    kind = 'example';
                } else if (prevKind === 'example' && /^\s*(or|and|,)\s*$/i.test(before)) {
                    kind = 'example';
                }
                prevKind = kind;
                if (kind === 'guide') {
                    // The button says what it is, so a leading "Help:" is noise.
                    before = before.replace(/\s*Help:\s*$/i, '');
                }
                frag.appendChild(document.createTextNode(before));
                var a = document.createElement('a');
                a.href = trimmed;
                a.target = '_blank';
                a.rel = 'noopener noreferrer';
                if (kind === 'guide') {
                    // The guide for this question: a button on its own line.
                    var row = document.createElement('span');
                    row.className = 'ffc-guide-row';
                    a.className = 'ffc-guide-link';
                    a.textContent = 'Open the guide for this question ↗';
                    a.title = trimmed;
                    row.appendChild(a);
                    frag.appendChild(row);
                } else {
                    // A sample of what to paste gets an "Example" tag; any
                    // other address is an ordinary link.
                    a.className = kind === 'example' ? 'ffc-example' : 'ffc-plain-link';
                    a.textContent = trimmed;
                    frag.appendChild(a);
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
