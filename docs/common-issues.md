# Common issues: recurring charity decisions

These are fully written GitHub issue templates for decisions that come up on almost every charity
site FFC builds or migrates. Each one explains the options, states FFC's recommendation and why, and
ends with a "done when" checklist, so a charity can decide without a meeting.

Open one from the
[new issue page](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/new/choose),
fill in the charity's domain, and record the decision in the issue. The same text can be copied into
the charity's own `FFC-EX-<domain>` repo when the work is tracked there.

| Template                                                                                                  | Decision                                  | FFC recommendation                                     |
| --------------------------------------------------------------------------------------------------------- | ----------------------------------------- | ------------------------------------------------------ |
| [10 Donation system](../.github/ISSUE_TEMPLATE/10-common-donation-system.yml)                             | Which donation platform the site links to | Zeffy                                                  |
| [11 Contact methods](../.github/ISSUE_TEMPLATE/11-common-contact-methods.yml)                             | How visitors contact the charity          | Zeffy form, plus email and phone buttons               |
| [12 Direct contact over forms](../.github/ISSUE_TEMPLATE/12-common-direct-contact-over-forms.yml)         | Why not a form built into the site        | Email and phone buttons; Zeffy is the one form we back |
| [13 Newsletter signup](../.github/ISSUE_TEMPLATE/13-common-newsletter-signup.yml)                         | Where supporters sign up for news         | Zeffy newsletters                                      |
| [14 WordPress features](../.github/ISSUE_TEMPLATE/14-common-wordpress-features-not-carried-over.yml)      | Comments, search, RSS, login, plugins     | Decide each one; most are dropped                      |
| [15 EIN and 501(c)(3) status](../.github/ISSUE_TEMPLATE/15-common-ein-and-501c3-status.yml)               | What tax status the site states           | Match the EIN by more than the name first              |
| [16 Social links and placeholders](../.github/ISSUE_TEMPLATE/16-common-social-links-and-placeholders.yml) | Icons and links that point nowhere        | Fill in or remove                                      |

## Cutover rule for contact

A site is not held back from DNS cutover because its old form became a button, **as long as the
button works and goes to a monitored email address or phone number.** The Zeffy form can follow.

## Adding a common issue

Add one when the same decision has come up on more than one site. Number it after the last
`1x-common-*.yml`, use the `documentation` label (no automation listens for it), write the full
guidance in the template's first markdown block, and add a row above.
