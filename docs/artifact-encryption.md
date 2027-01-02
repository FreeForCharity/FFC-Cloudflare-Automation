# Encrypted run artifacts (client data)

This repository is **public**. Anyone signed in to GitHub can open a run and download its artifacts,
and run logs and job summaries are public too. The 2026-12-06 audit (#1919) found WHMCS and Zeffy
exports with client names, emails, addresses and phone numbers sitting in plain artifacts.

From now on, a workflow that saves client data as an artifact encrypts it first and keeps it for a
short time:

- `.github/actions/encrypt-artifact` bundles the files into one `.ffcenc` envelope and deletes the
  plaintext. The upload step that follows ships only that envelope.
- Encrypted artifacts are kept **7 days at most**. The 208 and 213 exports are kept **1 day**.
- The 7-day ceiling applies to the encrypted lane only, and `scripts/check-artifact-encryption.py`
  enforces it. Allowlisted plaintext uploads fall under a separate, looser ceiling of 30 days (90
  for the one entry in `LONG_RETENTION_OK`), which
  `tests/workflow-logic/test_whmcs_artifact_retention.py` enforces. So today the readable phase 2
  plans (14 days) are kept longer than the encrypted bundles. Moving them into the encrypted lane,
  or lowering their retention, closes that gap.
- With no public key configured, the encrypt step **fails** and nothing readable is uploaded.
- `scripts/check-artifact-encryption.py` runs in CI (722). Every WHMCS (2xx) and Zeffy (4xx) upload
  must be encrypted, or be listed in its `PLAINTEXT_OK` table with the reason it holds no client
  data.

## The scheme

`scripts/ffc-artifact-crypt.py` uses the same hybrid scheme as workflow 235's ticket threads:
AES-256-GCM under a key derived with HKDF-SHA256 from two secrets, one wrapped with RSA-OAEP-SHA256
and one from ML-KEM-768. A copy someone downloaded today stays closed even if RSA alone is broken
later. One key pair serves both 235 and artifacts, because the key file format is the same.

The workflow log prints only a file count, a byte count and the key fingerprint. File names are not
printed, because a file name can carry a client's name.

## One-time key setup

Do this on Clarke's PC. Do not do it in a cloud session, because the private key must never leave
his machine except into the backup locations below.

```powershell
cd C:\ClaudeProjects\FFC-Cloudflare-Automation
python scripts\ffc-artifact-crypt.py keygen --out "$env:USERPROFILE\OneDrive - Free For Charity\1-Backups\ffc-artifact-key\private.pem" > public-line.txt
gh variable set FFC_ARTIFACT_PUBLIC_KEY --repo FreeForCharity/FFC-Cloudflare-Automation --body (Get-Content public-line.txt -Raw).Trim()
Remove-Item public-line.txt
```

- The **private key** stays in the OneDrive backups folder. A second copy can go to Key Vault
  (`kv-ffc-admin-prod-cbm`) when the phase 2 consumers below need it.
- The **public key** (the `v2.` line) is the repository variable `FFC_ARTIFACT_PUBLIC_KEY`. It is
  not a secret.
- To rotate, make a new key pair and set the variable again. Keep the old private key until every
  artifact encrypted to it has expired (7 days).

Until the variable is set, the changed workflows fail at their encrypt step instead of uploading
client data in the clear. That failure is intended.

## Reading an artifact

1. Download the artifact zip from the run page and unzip it. It holds one `<name>.ffcenc` file.
2. Decrypt it into a folder **outside** every repository:

   ```powershell
   python scripts\ffc-artifact-crypt.py decrypt --key "<path to private.pem>" --out-dir "$env:USERPROFILE\Downloads\decrypted" whmcs_tickets.ffcenc
   ```

3. Delete the decrypted folder when you are done.

`decrypt` refuses any file in the bundle whose path would land outside the output folder.

## Not encrypted yet (phase 2)

These uploads are still plaintext, with the reason recorded in `PLAINTEXT_OK`. Some are consumed
automatically by another job or workflow, which would need the private key from Key Vault to read an
encrypted copy.

| Workflow                     | Artifact                             | Why it is still plaintext                  |
| ---------------------------- | ------------------------------------ | ------------------------------------------ |
| 201                          | `whmcs_domains`                      | 703 downloads it; no names or emails       |
| 228                          | `fraud-orders`, `whmcs_fraud_review` | masked; the tracking job downloads it      |
| 232                          | `charity-lane-verdicts`              | 753 downloads it                           |
| 236, 238, 239, 240, 245, 246 | the plan artifacts                   | the gated send or apply job downloads them |

238 and 246 plans hold reply text to clients, so they are the first to move once the key is in Key
Vault.
