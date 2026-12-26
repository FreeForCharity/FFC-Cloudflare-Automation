# WHMCS Hooks (version-controlled mirror)

This folder holds FFC's custom WHMCS **hooks** under source control. It is the source of truth; the
files are deployed to production WHMCS by hand over FTPS (see **Deploy** below).

Refs: [#697](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/697),
[#678](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/678).

## What is a WHMCS hook?

A hook is a small PHP file that WHMCS auto-discovers and runs when a specific event ("action point")
fires. Drop a file that calls `add_hook('<ActionPoint>', <priority>, <callback>)` into the hooks
directory and WHMCS runs it — no registration, no restart. Remove the file and the behavior is gone.
Hooks run inside the live WHMCS request, so a misbehaving checkout hook can affect **every** order.

## Hooks in this folder

### `ffc_status_product_match.php`

**Rule.** When an applicant checks out, look at the onboarding product(s) in their cart and the
answer they gave to the "What is the legal status of your organization?" custom field, and block the
order (with a friendly steer) if the two contradict each other:

| Cart product                       | pid | Answer says…                      | Result                                  |
| ---------------------------------- | --- | --------------------------------- | --------------------------------------- |
| Pre-501(c)(3) Charity Onboarding   | 16  | already an approved 501(c)(3)     | **blocked** → use the 501(c)(3) product |
| 501(c)(3) Charity Onboarding       | 33  | not yet / pre-501(c)(3) / pending | **blocked** → use the Pre-501(c)(3) one |
| either, answer matches the product |     | consistent                        | allowed                                 |

The rule runs at two action points. `ShoppingCartValidateProductUpdate` fires when the applicant
presses Continue on the application form, so a wrong answer is reported there, with every answer
still on the page. `ShoppingCartValidateCheckout` fires during checkout completion, before the order
and invoice are created, and is the backstop. Returning a non-empty array of error strings blocks
the step and shows those strings to the applicant; returning `[]` allows it.

Until 2026-12-26 only checkout was checked, and the pre-501(c)(3) form preselected the approved
answer (its first option), so an applicant who left that question alone was refused at the last step
with no way back to edit the answer. The option order is fixed by
`whmcs/admin-api/changes/2026-12-26-pre501c3-legal-status-default.json`.

**The legal-status field id is resolved by name, not hardcoded.** On pid 16 the field happens to be
id 3 and on pid 33 it is id 106, but the hook looks the id up at runtime via a `Capsule` query on
`tblcustomfields` (`relid = <pid>`, `fieldname LIKE '%legal status%'`) and caches it per pid, so it
keeps working if the fields are ever renumbered.

### `ffc_cart_item_ids.php`

**Rule.** Each top-level item in the session cart lists (products, addons, domains, renewals,
upgrades) that has no `item_id` gets one stored.

**Why.** The WHMCS 9 Nexus Cart view-cart and checkout page talks to `/api/v2/cart`. Items added by
the classic route (`cart.php?a=add&pid=N`, which every FFC link and store button uses) are stored
without an `item_id`. On WHMCS 9.1.2 the cart API then invents a new random id on each read and
`POST /api/v2/cart/<id>/checkout` returns HTTP 500 ("Internal error. Try again later."), with
`Undefined array key "item_id"` in `Cart/CartValidation.php` in the WHMCS error log. Items added
through the API already carry an id and are left alone.

**Second rule (same file).** A product item whose billing cycle is empty gets `free` stored, only
when the product's payment type is `free`. The classic route stores the two charity applications
(free products) with an empty cycle, the cart API stores `free`, and checkout returns the same HTTP
500 on the empty one (proven in preview 2026-12-13: `cart.php?a=add&pid=33` fails,
`cart.php?a=add&pid=33&billingcycle=free` passes). Paid products and items that already carry a
cycle are never touched.

The action point is `ClientAreaPageCart`, which fires on every `cart.php` page before it renders.
The hook only adds a missing id; it never changes or removes anything else, and the classic Standard
Cart ignores the extra key. Remove it once WHMCS fixes this upstream
([#1897](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/1897)).

### `ffc_promote_charity_record.php`

**Rule.** WHMCS is FFC's charity CRM: each charity's reusable profile lives once at the **client**
level (Custom Client Fields), and orders reference it. The **order is the charity's certified
submission and the human-review gate** — an admin reviews the answers before accepting. **Acceptance
is the trigger:** this hook then copies the certified answers into the matching client custom
fields, so the CRM only ever holds reviewed data and nothing is re-entered.

It fires for two order kinds:

- **Onboarding** (pid 16 pre-501c3 / pid 33 full-501c3) → footer / identity data (EIN, mission,
  Candid ×2, public phone/email, city & state, Facebook/LinkedIn/Instagram/X/YouTube).
- **Website** (pid 40 — the charity website product whose accepted order carries the site body / SEO
  / integration answers, referred to as "Hosted by GitHub Pages" in `docs/whmcs-product-catalog.md`)
  → tagline, description, short description, SEO keywords, brand color, founding year, alternate
  names, Zeffy/Idealist/Microsoft-Form URLs.

> **Note.** The product catalog is internally inconsistent about pid 40 — the prose in
> `docs/whmcs-product-catalog.md` and `config/whmcs-catalog-products.json` call it "Hosted by GitHub
> Pages", while a JSON snippet in that same doc lists it with `pid: null`. Reconciling that mapping
> is out of scope for this PR; the hook copies from whichever product carries the website answers on
> pid 40.

Action point `AcceptOrder`. From `$vars['orderid']` it finds the service(s) (`tblhosting` where
`orderid = <id>`, `packageid IN (16,33,40)`), reads their product custom-field values
(`tblcustomfieldsvalues`, `relid = <service id>`), and writes the allowlisted ones into the client's
fields (resolved by name, `type='client'`). Also copies the account **Company Name** → **Legal
organization name** (best-effort — `companyname` is often empty, so this may be a no-op).

- **Copy-if-empty (idempotent, self-service-safe).** A client field is written **only when empty**,
  so re-accepting an order changes nothing and a value the charity later edits in their portal is
  never clobbered.
- **PII is never copied.** The onboarding form also collects board members' and the
  primary/technical contacts' individual LinkedIn / phone / email. Those are **excluded**; only the
  explicit public allowlist (EIN, mission, Candid ×2, public phone/email, city & state, and the
  charity's Facebook / LinkedIn / Instagram / X / YouTube) is ever promoted.
- **Fail-safe.** Every path is wrapped in `try/catch`; on any error it does nothing and returns — it
  never throws, so it can never disrupt order acceptance. Worst case: a field isn't pre-filled and
  is filled by hand.

## `ffc_status_product_match.php` — fail-open / fail-safe design (why it's safe on production)

A broken checkout hook can break **all** orders, so the **checkout-validation** hook
(`ffc_status_product_match.php`) is deliberately **fail-open**:

- Every path is wrapped in `try/catch`. On **any** exception, missing/unreadable session data, or an
  unresolved field id, it returns `[]` — i.e. it **allows** the order.
- It is **read-only**: no database writes, no external/network calls.
- The worst a bug here can do is fail to catch a mis-filed order. It will **never** block a
  legitimate charity because of an internal error.

Ambiguous answers also err toward allowing: a "pre" / "not yet determined" marker beats a
full-501(c)(3) match, so a fuzzy answer is not treated as a hard 501(c)(3).

(`ffc_promote_charity_record.php` has its own fail-safe design — see its section above: it runs on
`AcceptOrder`, **writes** copy-if-empty into client fields, and on any error simply does nothing.)

## `ffc_require_company.php`: Company Name is required

WHMCS has no setting to make the client Company Name required (General Settings → Other lists only
name, address and phone), and applicants often skip it, which makes their application hard to find.
This hook refuses a blank Company Name on registration and client-area profile edits
(`ClientDetailsValidation`) and at checkout (`ShoppingCartValidateCheckout`; for an existing client
it reads `tblclients.companyname`). Read-only and fail-open: any exception returns `[]` (allow). The
applications also ask a required "Organization's legal name" question (`org-name`), which triage's
org-name pattern already reads, so older accounts are still findable.

WHMCS labels that box "Company Name (Optional)" on checkout and registration. The hook also adds a
small script on those two pages that changes the placeholder to "Organization's legal name
(required)".

Manual test: register a new account with Company Name blank → refused with the message; fill it →
accepted. Check out as an existing client whose Company Name is blank → refused with the "add it
under Your Profile" hint.

### `ffc_cart_field_help.php`

**Rule.** On `cart.php` pages only, the help text under each order-form field
(`<span class="field-help-text">`) is shown in dark grey at 14px, and each address in it becomes a
link that opens in a new tab. The words in front of an address decide how it looks:

- `Help: <address>` becomes an **Open the guide for this question** button on its own line;
- `e.g.` or `for example <address>` is shown in a dashed box with an **Example** tag (the samples in
  the field text are Free For Charity's real pages);
- any other address is an ordinary underlined link.

**Why.** The order form prints the field descriptions at 12px, weight 300, in light grey
(`#9ca3af`), about 2.5:1 contrast, the guide links were plain text, and nothing separated a real
guide link from a sample address. The applications have about 70 fields that each point at a section
of the help page.

It adds a style block through `ClientAreaHeadOutput` and a script through `ClientAreaFooterOutput`.
The script builds elements with `createElement` and `textContent`, never by writing HTML. No data,
no template and no field text is changed.

### `ffc_application_not_sent_notice.php`

**Rule.** On `cart.php?a=view` and `cart.php?a=checkout`, while one of the two applications (pid 16
or 33) is in the cart, a notice under the breadcrumb says the application is not sent yet and what
is left to press. It changes no data, template, price or button.

**Why.** After the last question the applicant lands on a "Shopping Cart" page with a $0.00 item,
and nothing there says that checkout and an account form still follow. Some applicants stopped there
believing they had applied.

## Deploy (FTPS)

The hooks are deployed to the production WHMCS hooks directory:

```
public_html/hub/includes/hooks/ffc_status_product_match.php
public_html/hub/includes/hooks/ffc_promote_charity_record.php
public_html/hub/includes/hooks/ffc_require_company.php
public_html/hub/includes/hooks/ffc_cart_item_ids.php
public_html/hub/includes/hooks/ffc_cart_field_help.php
public_html/hub/includes/hooks/ffc_application_not_sent_notice.php
```

Edit the file **here**, get it reviewed via PR, run `php -l` on it, then upload it over FTPS to that
path (credentials live in the operator's secure store — never in this repo). WHMCS picks it up
immediately; no restart.

## Rollback

Delete the deployed file (per hook):

```
public_html/hub/includes/hooks/ffc_status_product_match.php
public_html/hub/includes/hooks/ffc_promote_charity_record.php
public_html/hub/includes/hooks/ffc_require_company.php
public_html/hub/includes/hooks/ffc_cart_item_ids.php
public_html/hub/includes/hooks/ffc_cart_field_help.php
public_html/hub/includes/hooks/ffc_application_not_sent_notice.php
```

Removing a file removes that behavior instantly — no config change, no restart. (The canonical
copies stay here in git.) `ffc_promote_charity_record.php` is also idempotent (copy-if-empty), so
removing it only stops future pre-fills; it never has to be "undone."

## Tests

`php tests/whmcs-hooks/run.php` runs the legal-status, Company Name and notice hooks against stubs
(no WHMCS or network needed).

## Manual test plan

Use a **$0 test order** (do not complete a real paid order):

1. Add **Pre-501(c)(3) Charity Onboarding** (pid 16) to the cart and answer the legal-status
   question with the approved **"501(c)(3) Nonprofit"** option → checkout should be **blocked** with
   the message steering you to the 501(c)(3) product.
2. Repeat with the **"pre-501(c)(3) Nonprofit"** (not-yet-determined) answer → checkout should
   **succeed**.
3. (Mirror) Add **501(c)(3) Charity Onboarding** (pid 33) and answer **"pre-501(c)(3)"** →
   **blocked** toward the Pre product; answer **"501(c)(3)"** → **succeeds**.

If anything blocks unexpectedly, delete the deployed file (see **Rollback**) — the fail-open design
means removing it can only ever relax validation, never tighten it.

### `ffc_promote_charity_record.php`

Use a **$0 test order** on an onboarding product for a test client whose client custom fields start
empty:

1. Place a **501(c)(3) Charity Onboarding** ($0, pid 33) order for the test client, filling EIN,
   mission, public phone/email, city & state, and the socials.
2. **Accept** the order (admin → Accept Order, or the API/triage runner).
3. Open the client's profile → **Custom Fields**: EIN, Brief mission, Candid links, Public phone,
   Public email, City & state, and the Facebook/LinkedIn/Instagram/X/YouTube fields should now be
   **pre-filled** from the order.
4. Confirm **no PII leaked**: the board/primary/technical contacts' individual phone/email/LinkedIn
   must **not** appear in any client field.
5. Edit one client field by hand, then re-accept (or accept a second onboarding order) → the
   hand-edited value must be **preserved** (copy-if-empty).

Verify `php -l ffc_promote_charity_record.php` is clean before uploading.
