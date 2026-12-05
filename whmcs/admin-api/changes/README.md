# WHMCS Admin API changes files

Each `.json` file here is one reviewed set of WHMCS admin edits, applied by workflow **241**
(`mode=plan` to preview, then `mode=apply` with `dry_run=false`). Runbook:
[`docs/whmcs-admin-api.md`](../../../docs/whmcs-admin-api.md).

```json
{
  "description": "Point the 1 Day Site Terms of Service link at freeforcharity.org",
  "changes": [
    {
      "action": "product.set",
      "id": 41,
      "set": { "description_file": "whmcs/admin-api/text/pid-41-description.html" }
    },
    { "action": "customfield.set", "id": 390, "set": { "description": "Only if you want ..." } },
    {
      "action": "customfield.add",
      "params": {
        "type": "product",
        "relid": 33,
        "fieldtype": "text",
        "fieldname": "GitHub username"
      }
    },
    { "action": "revert", "params": { "audit_id": 12 } }
  ]
}
```

- Actions: `template.set`, `product.set`, `productgroup.set`, `customfield.set`, `customfield.add`,
  `revert`. The ids above are examples; read the live ids with workflow 241 first.
- `set` holds only the columns to change. A `<column>_file` key reads the value from a file under
  `whmcs/` (use it for template bodies and long descriptions).
- A change may pin `"expected_sha256"` from a plan run; apply then refuses if the record changed
  since.
- Apply stops at the first error. Re-running an applied file reports `already applied`.
- Applicant-facing wording needs Clarke's approval before apply.
