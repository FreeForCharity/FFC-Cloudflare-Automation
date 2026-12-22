# Site copy review checklist

The one list every reviewer of a copied site works from. Before 2026-12-22 each review thread kept
its own, new checks travelled between threads by message, and copies called "ready" kept failing the
next round (L470, L514). The reasons are in `docs/lessons-ledger.md`; the numbers below point there.

**How to use it**

- Work on the **published preview**, beside the live site, in a real browser, at desktop width and
  at phone width. A local build or a set of screenshots is not a review.
- A round is the whole list. After the last fix has deployed, start a new round. The copy is ready
  when **one full round finds nothing**.
- A page you could not open is **not reviewed**. Say which ones, and why.
- When the same fault turns up on a second site, fix 702 or the template and sweep the other repos
  (L513). When you find a kind of fault that is not on this list, add it here in the same pull
  request.

## Pages and addresses

- [ ] Every page in the CMS inventory is in the copy, with the same words. Pages that all look alike
      mean a coming-soon screen or a bot check (L427, L509).
- [ ] Old addresses that people still use are redirected: the traffic report, date archives,
      older-post pages, `?page_id=` links (L524).
- [ ] A deep missing address answers 404 in the site's own look; `/404/` and `/_not-found/` are not
      normal pages; `/.well-known/security.txt` answers 200 (L516).
- [ ] The sitemap lists the policy pages, leaves out noindex pages, and uses addresses that do not
      redirect. Each page has one absolute canonical, and its index setting matches the live page
      (L517).

## What visitors see

- [ ] Scroll every page to the bottom, so lazy images, sliders and animations load (L470).
- [ ] No raw shortcodes (`[name ...]`) or builder code in the visible text. Start with donate,
      contact and events (L518).
- [ ] Text is readable on its background, pinch-zoom works, links have names. No HEIC, QuickTime or
      empty image files; no pictures still loaded from social media or the old host (L523, L435).
- [ ] Dead things on both sites are recovered or removed, and text that time has overtaken is
      corrected (L525).
- [ ] No claims the charity never made, no theme demo text, and no lists of children's names (L525).

## The pages FFC adds

- [ ] Open each policy page and the not-found page **on its own at phone width**: the menu opens,
      the header is visible, nothing scrolls sideways, lists keep their bullets, Home is not marked
      as the current page (L515).
- [ ] The policies name what this site really runs, the right state's law, and the right kind of
      organization. Every link in them works (L520).
- [ ] One cookie banner, FFC's. Both buttons can be pressed on a phone (L522).
- [ ] The footer of **every** page shows the charity's EIN and contact details, with no "Awaiting
      information" where the live site has the answer (L389).
- [ ] Nothing of FFC's is left as the charity's: analytics container, tab icon, app icons, share
      card, manifest, not-found page (L440).

## Things people press

- [ ] Every menu item, button, accordion, search box, map, video and download, on both widths.
- [ ] Every form, on **every page that holds it**, with an empty field too. No form posts to the old
      CMS. The answer arrives somewhere a person reads (L393, L526).
- [ ] Donations: the live form is checked for test mode and for recurring donors, and the new one is
      taken as far as the payment step (L468, L521).
- [ ] Every phone and email link goes where its text says, and call buttons match the footer (L519).

## Before you call it ready

- [ ] The repo's deploy, smoke run and open alert issues have been read after the last merge (L496).
- [ ] The smoke test is the current one and has passed on the preview (L467).
- [ ] The restore pull request (domain file, site URL, both `security.txt` files) is open and merged
      up with main (L485).
- [ ] Superseded copy and refill pull requests are closed (L512).
- [ ] Each question only the charity can answer is its own issue on the site repo (L527).
- [ ] The last full round found nothing, and the report gives both addresses.
