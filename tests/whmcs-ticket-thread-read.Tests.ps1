#requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
<#
    Unit tests for scripts/whmcs-ticket-thread-read.ps1 (workflow 235).
    Dot-sourced, so NO WHMCS call is made: GetTickets / GetTicket /
    GetTicketNotes payloads are fixtures fed through -InvokeApi.

    Covers: ticket id parsing, recipient-key validation (private keys and
    weak keys refused, RSA-only keys refused, refusals never echo the input),
    thread record shape, client-id expansion, the ticket cap, and the hybrid
    RSA + ML-KEM-768 envelope contract (no plaintext, fingerprint bound in,
    decrypts back to the document, and decrypts with the Python helper).

    The ML-KEM tests need a platform that provides ML-KEM (.NET 10 with
    OpenSSL 3.5+, e.g. the ubuntu-26.04 runner). They are skipped elsewhere
    locally, but under CI ($env:CI) they run, and a runner without ML-KEM fails.

    Run: Invoke-Pester tests/whmcs-ticket-thread-read.Tests.ps1
#>

BeforeDiscovery {
    # -Skip is evaluated at discovery, before BeforeAll runs.
    $script:MLKemOk = [System.Security.Cryptography.MLKem]::IsSupported
}

BeforeAll {
    . (Join-Path $PSScriptRoot '..' 'scripts' 'whmcs-ticket-thread-read.ps1')

    $script:Rsa = [System.Security.Cryptography.RSA]::Create(3072)
    $script:PubB64 = [Convert]::ToBase64String($script:Rsa.ExportSubjectPublicKeyInfo())
    $script:MLKemOk = [System.Security.Cryptography.MLKem]::IsSupported
    if ($script:MLKemOk) {
        $script:Kem = [System.Security.Cryptography.MLKem]::GenerateKey([System.Security.Cryptography.MLKemAlgorithm]::MLKem768)
        $script:KemB64 = [Convert]::ToBase64String($script:Kem.ExportSubjectPublicKeyInfo())
        $script:BundleText = "v2.$($script:PubB64).$($script:KemB64)"
    }

    $script:Sentinel = 'SENTINEL-4417 jane.doe@example.org'
    function New-TicketFixture([string]$Id) {
        [pscustomobject]@{
            result = 'success'; ticketid = $Id; tid = "T$Id"; userid = '77'; deptname = 'Support'
            subject = "Payment Blocked $Id"; status = 'Open'; priority = 'High'; date = '2026-11-09 21:52:45'
            lastreply = '2026-11-09 22:06:00'; name = 'Jane Doe'; email = 'jane.doe@example.org'
            replies = [pscustomobject]@{ reply = @(
                    [pscustomobject]@{ replyid = '0'; date = '2026-11-09 21:52:45'; admin = ''; name = 'Jane Doe'; email = 'jane.doe@example.org'; message = $script:Sentinel; attachment = '' }
                    [pscustomobject]@{ replyid = '9'; date = '2026-11-09 23:00:00'; admin = 'Clarke Moyer'; name = ''; email = ''; message = 'We are looking'; attachment = '' }
                ) 
            }
        }
    }
    $script:Calls = [System.Collections.Generic.List[string]]::new()
    $script:Api = {
        param([hashtable]$Body)
        $script:Calls.Add("$($Body.action):$($Body.ticketid)$($Body.clientid)")
        switch ($Body.action) {
            'GetTickets' { [pscustomobject]@{ result = 'success'; totalresults = '2'; tickets = [pscustomobject]@{ ticket = @([pscustomobject]@{ id = '281' }, [pscustomobject]@{ id = '279' }) } } }
            'GetTicket' { New-TicketFixture ([string]$Body.ticketid) }
            'GetTicketNotes' { [pscustomobject]@{ result = 'success'; notes = [pscustomobject]@{ note = @([pscustomobject]@{ date = 'd'; admin = 'Clarke Moyer'; message = 'internal note' }) } } }
            default { throw "unexpected action $($Body.action)" }
        }
    }

    function Unprotect-Envelope($Envelope, [System.Security.Cryptography.RSA]$Rsa, [System.Security.Cryptography.MLKem]$Kem) {
        $wrapped = [Convert]::FromBase64String($Envelope.wrapped_key)
        $kemCt = [Convert]::FromBase64String($Envelope.kem_ciphertext)
        $rsaSecret = $Rsa.Decrypt($wrapped, [System.Security.Cryptography.RSAEncryptionPadding]::OaepSHA256)
        $kemSecret = $Kem.Decapsulate($kemCt)
        $key = Get-HybridContentKey -RsaSecret $rsaSecret -KemSecret $kemSecret -Fingerprint $Envelope.key_fingerprint -Wrapped $wrapped -KemCiphertext $kemCt
        $cipher = [Convert]::FromBase64String($Envelope.ciphertext)
        $plain = [byte[]]::new($cipher.Length)
        $aad = [System.Text.Encoding]::UTF8.GetBytes("$($Envelope.format)|$($Envelope.key_fingerprint)")
        $gcm = [System.Security.Cryptography.AesGcm]::new($key, 16)
        $gcm.Decrypt([Convert]::FromBase64String($Envelope.nonce), $cipher, [Convert]::FromBase64String($Envelope.tag), $plain, $aad)
        return [System.Text.Encoding]::UTF8.GetString($plain)
    }
}

Describe 'ConvertTo-TicketIdList' {
    It 'parses commas and spaces, dedupes' {
        (ConvertTo-TicketIdList '281, 280 279,281') -join ',' | Should -Be '281,280,279'
    }
    It 'returns empty for blank' {
        @(ConvertTo-TicketIdList '  ').Count | Should -Be 0
    }
    It 'refuses a non-numeric token without echoing it' {
        { ConvertTo-TicketIdList '281,$(evil)' } | Should -Throw -ExpectedMessage '*positive integers*'
        try { ConvertTo-TicketIdList '281,$(evil)' } catch { $_.Exception.Message | Should -Not -BeLike '*evil*' }
    }
    It 'enforces the cap' {
        { ConvertTo-TicketIdList '1,2,3' -Max 2 } | Should -Throw -ExpectedMessage '*At most 2*'
    }
}

Describe 'Split-TicketRefText' {
    It 'separates #client numbers from internal ids' {
        $r = Split-TicketRefText '281, #692991 279 #692991'
        ($r.Ids -join ',') | Should -Be '281,279'
        ($r.Numbers -join ',') | Should -Be '692991'
    }
    It 'refuses a malformed #number without echoing it' {
        { Split-TicketRefText '#69x991' } | Should -Throw -ExpectedMessage '*digits the client sees*'
        try { Split-TicketRefText '#69x991' } catch { $_.Exception.Message | Should -Not -BeLike '*69x991*' }
    }
    It 'counts numbers and ids together against the cap' {
        { Split-TicketRefText '1 #2 #3' -Max 2 } | Should -Throw -ExpectedMessage '*At most 2*'
    }
}

Describe 'Import-RecipientPublicKey' {
    It 'accepts a 3072-bit SubjectPublicKeyInfo' {
        (Import-RecipientPublicKey -Base64 $script:PubB64).KeySize | Should -Be 3072
    }
    It 'accepts PEM armour around the same key' {
        $pem = "-----BEGIN PUBLIC KEY-----`n$($script:PubB64)`n-----END PUBLIC KEY-----"
        (Import-RecipientPublicKey -Base64 $pem).KeySize | Should -Be 3072
    }
    It 'refuses a PEM private key and does not echo it' {
        $pem = $script:Rsa.ExportPkcs8PrivateKeyPem()
        { Import-RecipientPublicKey -Base64 $pem } | Should -Throw -ExpectedMessage '*PRIVATE*'
        try { Import-RecipientPublicKey -Base64 $pem } catch { $_.Exception.Message | Should -Not -BeLike '*MII*' }
    }
    It 'refuses a bare base64 DER private key (no PEM word to match)' {
        $der = [Convert]::ToBase64String($script:Rsa.ExportPkcs8PrivateKey())
        { Import-RecipientPublicKey -Base64 $der } | Should -Throw -ExpectedMessage '*PRIVATE key*'
    }
    It 'refuses a key below the minimum size' {
        $small = [System.Security.Cryptography.RSA]::Create(2048)
        { Import-RecipientPublicKey -Base64 ([Convert]::ToBase64String($small.ExportSubjectPublicKeyInfo())) } | Should -Throw -ExpectedMessage '*3072*'
    }
    It 'refuses blank and non-base64 input' {
        { Import-RecipientPublicKey -Base64 '' } | Should -Throw -ExpectedMessage '*required*'
        { Import-RecipientPublicKey -Base64 'not!base64' } | Should -Throw -ExpectedMessage '*base64*'
    }
}

Describe 'Import-RecipientKeyBundle' {
    It 'refuses an RSA-only key (v1 input) with a fixed message' {
        { Import-RecipientKeyBundle -Text $script:PubB64 } | Should -Throw -ExpectedMessage '*v2.*'
        try { Import-RecipientKeyBundle -Text $script:PubB64 } catch { $_.Exception.Message | Should -Not -BeLike '*MII*' }
    }
    It 'refuses a pasted private key before anything else' {
        { Import-RecipientKeyBundle -Text ('v2.' + $script:Rsa.ExportPkcs8PrivateKeyPem()) } | Should -Throw -ExpectedMessage '*PRIVATE*'
    }
    It 'refuses a v2 line that does not hold exactly two keys' {
        { Import-RecipientKeyBundle -Text "v2.$($script:PubB64)" } | Should -Throw -ExpectedMessage '*two base64 keys*'
        { Import-RecipientKeyBundle -Text "v2.$($script:PubB64).x.y" } | Should -Throw -ExpectedMessage '*two base64 keys*'
    }
    It 'ML-KEM is available on this runner (CI must provide it)' -Skip:(-not $env:CI) {
        [System.Security.Cryptography.MLKem]::IsSupported | Should -BeTrue -Because 'workflow 235 refuses to run without ML-KEM; the CI runner must have it (ubuntu-26.04, OpenSSL 3.5+)'
    }
    It 'accepts the v2 line, splits it, and fingerprints both keys' -Skip:(-not $script:MLKemOk) {
        $b = Import-RecipientKeyBundle -Text $script:BundleText
        $b.Rsa.KeySize | Should -Be 3072
        $b.MLKem.Algorithm.Name | Should -Be 'ML-KEM-768'
        $both = [byte[]]([Convert]::FromBase64String($script:PubB64) + [Convert]::FromBase64String($script:KemB64))
        $b.Fingerprint | Should -Be ('SHA256:' + [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($both)).ToLowerInvariant())
    }
    It 'tolerates whitespace and line breaks pasted into the line' -Skip:(-not $script:MLKemOk) {
        $wrapped = ($script:BundleText -replace '(.{80})', "`$1`n")
        (Import-RecipientKeyBundle -Text $wrapped).Fingerprint | Should -Be (Import-RecipientKeyBundle -Text $script:BundleText).Fingerprint
    }
    It 'refuses a private ML-KEM key in the second slot without echoing it' -Skip:(-not $script:MLKemOk) {
        $priv = [Convert]::ToBase64String($script:Kem.ExportPkcs8PrivateKey())
        { Import-RecipientKeyBundle -Text "v2.$($script:PubB64).$priv" } | Should -Throw -ExpectedMessage '*PRIVATE ML-KEM*'
        try { Import-RecipientKeyBundle -Text "v2.$($script:PubB64).$priv" } catch { $_.Exception.Message | Should -Not -BeLike "*$($priv.Substring(0, 20))*" }
    }
    It 'refuses ML-KEM-1024 in the second slot' -Skip:(-not $script:MLKemOk) {
        $k1024 = [System.Security.Cryptography.MLKem]::GenerateKey([System.Security.Cryptography.MLKemAlgorithm]::MLKem1024)
        { Import-RecipientKeyBundle -Text "v2.$($script:PubB64).$([Convert]::ToBase64String($k1024.ExportSubjectPublicKeyInfo()))" } | Should -Throw -ExpectedMessage '*ML-KEM-768*'
    }
}

Describe 'Get-HybridContentKey' {
    It 'matches the reference HKDF-SHA256 vector shared with the Python helper' {
        # Same fixed inputs as test_hybrid_kdf_matches_the_pwsh_vector in
        # tests/workflow-logic/test_235_ticket_thread_read.py: if either side's
        # derivation drifts, one of the two tests fails.
        $k = Get-HybridContentKey -RsaSecret ([byte[]](1..32)) -KemSecret ([byte[]](33..64)) -Fingerprint 'SHA256:abc' -Wrapped ([byte[]](1, 2, 3)) -KemCiphertext ([byte[]](4, 5, 6))
        [Convert]::ToHexString($k).ToLowerInvariant() | Should -Be 'b6596ddfea5cf3d93943afda572dadee05c39e22ccb66bdd74c95245f0ee4341'
    }
    It 'changes when either secret changes (both halves feed the key)' {
        $a = Get-HybridContentKey -RsaSecret ([byte[]](1..32)) -KemSecret ([byte[]](33..64)) -Fingerprint 'f' -Wrapped ([byte[]](1)) -KemCiphertext ([byte[]](2))
        $b = Get-HybridContentKey -RsaSecret ([byte[]](2..33)) -KemSecret ([byte[]](33..64)) -Fingerprint 'f' -Wrapped ([byte[]](1)) -KemCiphertext ([byte[]](2))
        $c = Get-HybridContentKey -RsaSecret ([byte[]](1..32)) -KemSecret ([byte[]](34..65)) -Fingerprint 'f' -Wrapped ([byte[]](1)) -KemCiphertext ([byte[]](2))
        [Convert]::ToHexString($a) | Should -Not -Be ([Convert]::ToHexString($b))
        [Convert]::ToHexString($a) | Should -Not -Be ([Convert]::ToHexString($c))
    }
}

Describe 'Invoke-TicketThreadRead' {
    BeforeEach { $script:Calls.Clear() }

    It 'reads explicit ids with replies and notes, oldest reply first' {
        $doc = Invoke-TicketThreadRead -TicketIds @(281) -InvokeApi $script:Api
        $doc.ticket_count | Should -Be 1
        $t = $doc.tickets[0]
        $t.id | Should -Be '281'
        $t.subject | Should -Be 'Payment Blocked 281'
        $t.replies.Count | Should -Be 2
        $t.replies[0].message | Should -Be $script:Sentinel
        $t.replies[0].from_admin | Should -Be ''
        $t.replies[1].from_admin | Should -Be 'Clarke Moyer'
        $t.notes[0].message | Should -Be 'internal note'
        $script:Calls | Should -Contain 'GetTicketNotes:281'
    }
    It 'expands a client id and merges with explicit ids, without duplicates' {
        $doc = Invoke-TicketThreadRead -TicketIds @(281, 300) -ClientId 77 -InvokeApi $script:Api
        ($doc.tickets.id -join ',') | Should -Be '279,281,300'
    }
    It 'uses only read actions' {
        Invoke-TicketThreadRead -ClientId 77 -InvokeApi $script:Api | Out-Null
        ($script:Calls | ForEach-Object { ($_ -split ':')[0] } | Sort-Object -Unique) -join ',' | Should -Be 'GetTicket,GetTicketNotes,GetTickets'
    }
    It 'refuses more tickets than the cap' {
        { Invoke-TicketThreadRead -TicketIds @(1, 2, 3) -InvokeApi $script:Api -MaxTickets 2 } | Should -Throw -ExpectedMessage '*at most 2*'
    }
    It 'delivers an empty thread and no notes as empty arrays, never [null]' {
        foreach ($shape in @($null, '', [pscustomobject]@{ reply = @() })) {
            $empty = {
                param([hashtable]$Body)
                switch ($Body.action) {
                    'GetTicket' { [pscustomobject]@{ result = 'success'; ticketid = '5'; replies = $shape } }
                    'GetTicketNotes' { [pscustomobject]@{ result = 'success'; notes = [pscustomobject]@{ note = @() } } }
                }
            }
            $doc = Invoke-TicketThreadRead -TicketIds @(5) -InvokeApi $empty
            $json = $doc | ConvertTo-Json -Depth 8 -Compress
            $json | Should -Not -BeLike '*null*'
            $json | Should -BeLike '*"replies":`[`]*'
            $json | Should -BeLike '*"notes":`[`]*'
            @($doc.tickets[0].replies).Count | Should -Be 0
        }
    }
    It 'stops paging GetTickets once the cap is exceeded' {
        $script:Pages = 0
        $many = {
            param([hashtable]$Body)
            if ($Body.action -ne 'GetTickets') { throw 'no thread read expected' }
            $script:Pages++
            $base = [int]$Body.limitstart
            [pscustomobject]@{ result = 'success'; totalresults = '900'; tickets = [pscustomobject]@{ ticket = @(1..100 | ForEach-Object { [pscustomobject]@{ id = [string]($base + $_) } }) } }
        }
        { Invoke-TicketThreadRead -ClientId 77 -InvokeApi $many -MaxTickets 50 } | Should -Throw -ExpectedMessage '*more than 50*'
        $script:Pages | Should -Be 1
    }
    It 'resolves a #client number to its internal id with GetTicket ticketnum' {
        $byNum = {
            param([hashtable]$Body)
            $script:Calls.Add("$($Body.action):$($Body.ticketid)$($Body.ticketnum)")
            switch ($Body.action) {
                'GetTicket' { if ($Body.ticketnum) { New-TicketFixture '412' } else { New-TicketFixture ([string]$Body.ticketid) } }
                'GetTicketNotes' { [pscustomobject]@{ result = 'success'; notes = $null } }
            }
        }
        $doc = Invoke-TicketThreadRead -TicketNumbers @('692991') -InvokeApi $byNum
        ($doc.tickets.id -join ',') | Should -Be '412'
        $script:Calls | Should -Contain 'GetTicket:692991'
    }
    It 'refuses a #client number that resolves to nothing' {
        $none = { param([hashtable]$Body) [pscustomobject]@{ result = 'success' } }
        { Invoke-TicketThreadRead -TicketNumbers @('1') -InvokeApi $none } | Should -Throw -ExpectedMessage '*did not resolve*'
    }
    It 'skips a client-listed ticket WHMCS cannot open, and reports it' {
        $gone = {
            param([hashtable]$Body)
            switch ($Body.action) {
                'GetTickets' { [pscustomobject]@{ result = 'success'; totalresults = '2'; tickets = [pscustomobject]@{ ticket = @([pscustomobject]@{ id = '281' }, [pscustomobject]@{ id = '279' }) } } }
                'GetTicket' { if ($Body.ticketid -eq 279) { throw 'WHMCS API error: Ticket ID Not Found' } else { New-TicketFixture ([string]$Body.ticketid) } }
                'GetTicketNotes' { [pscustomobject]@{ result = 'success'; notes = $null } }
            }
        }
        $doc = Invoke-TicketThreadRead -ClientId 77 -InvokeApi $gone
        ($doc.tickets.id -join ',') | Should -Be '281'
        ($doc.skipped_ids -join ',') | Should -Be '279'
    }
    It 'still fails on an explicitly named id WHMCS cannot open' {
        $gone = { param([hashtable]$Body) throw 'WHMCS API error: Ticket ID Not Found' }
        { Invoke-TicketThreadRead -TicketIds @(279) -InvokeApi $gone } | Should -Throw -ExpectedMessage '*Not Found*'
    }
    It 'refuses an empty selection' {
        { Invoke-TicketThreadRead -InvokeApi $script:Api } | Should -Throw -ExpectedMessage '*No tickets*'
    }
    It 'expands each status with GetTickets status=, merging without duplicates' {
        $seen = [System.Collections.Generic.List[string]]::new()
        $base = $script:Api
        $api = {
            param([hashtable]$Body)
            if ($Body.action -eq 'GetTickets') {
                $seen.Add([string]$Body.status)
                $Body.ContainsKey('clientid') | Should -BeFalse
                if ($Body.status -eq 'Open') { return [pscustomobject]@{ result = 'success'; totalresults = '2'; tickets = [pscustomobject]@{ ticket = @([pscustomobject]@{ id = '281' }, [pscustomobject]@{ id = '279' }) } } }
                return [pscustomobject]@{ result = 'success'; totalresults = '1'; tickets = [pscustomobject]@{ ticket = @([pscustomobject]@{ id = '281' }) } }
            }
            & $base $Body
        }.GetNewClosure()
        $doc = Invoke-TicketThreadRead -Statuses @('Open', 'Customer-Reply') -InvokeApi $api
        ($doc.tickets.id -join ',') | Should -Be '279,281'
        ($seen -join ',') | Should -Be 'Open,Customer-Reply'
        ($doc.statuses -join ',') | Should -Be 'Open,Customer-Reply'
    }
    It 'refuses a status sweep larger than the cap' {
        { Invoke-TicketThreadRead -Statuses @('Open') -InvokeApi $script:Api -MaxTickets 1 } | Should -Throw -ExpectedMessage '*at most 1*'
    }
}

Describe 'ConvertTo-TicketStatusList' {
    It 'splits, trims and dedupes status names, spaces allowed' {
        (ConvertTo-TicketStatusList -Text 'Open, Customer-Reply,On Hold,Open') -join '|' | Should -Be 'Open|Customer-Reply|On Hold'
    }
    It 'returns empty for blank' {
        (ConvertTo-TicketStatusList -Text '  ').Count | Should -Be 0
    }
    It 'refuses anything that is not a status name, without echoing it' {
        try { ConvertTo-TicketStatusList -Text 'Open,x@evil.org'; throw 'no throw' } catch { $_.Exception.Message | Should -Not -BeLike '*evil*'; $_.Exception.Message | Should -BeLike '*status names*' }
    }
}

Describe 'Protect-ThreadPayload' -Skip:(-not $script:MLKemOk) {
    It 'carries no plaintext and round-trips to the document' {
        $doc = Invoke-TicketThreadRead -TicketIds @(281) -InvokeApi $script:Api
        $json = $doc | ConvertTo-Json -Depth 8
        $r = Import-RecipientKeyBundle -Text $script:BundleText
        $env = Protect-ThreadPayload -Plain ([System.Text.Encoding]::UTF8.GetBytes($json)) -Recipient $r
        $serialized = $env | ConvertTo-Json -Depth 3
        foreach ($s in @('SENTINEL-4417', 'jane.doe', 'Jane Doe', 'Payment Blocked', 'internal note')) {
            $serialized | Should -Not -BeLike "*$s*"
        }
        $env.format | Should -Be 'ffc-whmcs-ticket-threads-v2'
        $env.alg | Should -Be 'RSA-OAEP-SHA256+ML-KEM-768+HKDF-SHA256+A256GCM'
        $env.key_fingerprint | Should -Be $r.Fingerprint
        [Convert]::FromBase64String($env.kem_ciphertext).Length | Should -Be 1088
        Unprotect-Envelope $env $script:Rsa $script:Kem | Should -Be $json
    }
    It 'fails authentication if the fingerprint is altered' {
        $r = Import-RecipientKeyBundle -Text $script:BundleText
        $env = Protect-ThreadPayload -Plain ([byte[]](1, 2, 3)) -Recipient $r
        $env.key_fingerprint = 'SHA256:00'
        { Unprotect-Envelope $env $script:Rsa $script:Kem } | Should -Throw
    }
    It 'cannot be opened with the RSA key alone' {
        # The point of the hybrid: an attacker who later breaks RSA recovers the
        # RSA-wrapped secret, but without the ML-KEM secret the key is wrong.
        $r = Import-RecipientKeyBundle -Text $script:BundleText
        $env = Protect-ThreadPayload -Plain ([byte[]](1, 2, 3)) -Recipient $r
        $other = [System.Security.Cryptography.MLKem]::GenerateKey([System.Security.Cryptography.MLKemAlgorithm]::MLKem768)
        { Unprotect-Envelope $env $script:Rsa $other } | Should -Throw
    }
    It 'decrypts with the Python helper (cross-language round trip)' -Skip:(-not $env:CI -and -not (Get-Command python3 -ErrorAction SilentlyContinue)) {
        $dir = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('n'))
        New-Item -ItemType Directory -Path $dir | Out-Null
        try {
            $helper = Join-Path $PSScriptRoot '..' 'scripts' 'whmcs-ticket-thread-decrypt.py'
            $pem = Join-Path $dir 'k.pem'
            $line = (& python3 $helper keygen --out $pem --bits 3072 2>$null | Select-Object -Last 1)
            $LASTEXITCODE | Should -Be 0
            $line | Should -BeLike 'v2.*'
            $doc = Invoke-TicketThreadRead -TicketIds @(281) -InvokeApi $script:Api
            $json = $doc | ConvertTo-Json -Depth 8
            $env = Protect-ThreadPayload -Plain ([System.Text.Encoding]::UTF8.GetBytes($json)) -Recipient (Import-RecipientKeyBundle -Text $line)
            $envPath = Join-Path $dir 'e.json'
            $env | ConvertTo-Json -Depth 3 | Out-File -FilePath $envPath -Encoding utf8
            $out = (& python3 $helper decrypt --key $pem $envPath) -join "`n"
            $LASTEXITCODE | Should -Be 0
            ($out | ConvertFrom-Json).tickets[0].replies[0].message | Should -Be $script:Sentinel
        }
        finally { Remove-Item -Recurse -Force -Path $dir }
    }
}

Describe 'Format-EnvelopeLogBlock' -Skip:(-not $script:MLKemOk) {
    It 'chunks the same ciphertext between markers, with a matching SHA-256, and no plaintext' {
        $doc = Invoke-TicketThreadRead -TicketIds @(281) -InvokeApi $script:Api
        $env = Protect-ThreadPayload -Plain ([System.Text.Encoding]::UTF8.GetBytes(($doc | ConvertTo-Json -Depth 8))) -Recipient (Import-RecipientKeyBundle -Text $script:BundleText)
        $lines = Format-EnvelopeLogBlock -Envelope $env -Width 100
        $lines[0] | Should -Match '^BEGIN-FFC-TICKET-ENVELOPE sha256=[0-9a-f]{64} chunks=\d+$'
        $lines[-1] | Should -Be 'END-FFC-TICKET-ENVELOPE'
        foreach ($l in $lines) { $l | Should -Not -BeLike '::*' }
        $all = $lines -join "`n"
        foreach ($s in @('SENTINEL-4417', 'jane.doe', 'Jane Doe', 'Payment Blocked', 'internal note')) { $all | Should -Not -BeLike "*$s*" }
        $chunks = @($lines | Where-Object { $_ -like 'FFC-ENV *' } | ForEach-Object { $_.Substring(8) })
        $lines[0] | Should -BeLike "*chunks=$($chunks.Count)"
        $b64 = $chunks -join ''
        $sha = [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData([System.Text.Encoding]::ASCII.GetBytes($b64))).ToLowerInvariant()
        $lines[0] | Should -BeLike "*sha256=$sha*"
        $back = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64)) | ConvertFrom-Json
        $back.ciphertext | Should -Be $env.ciphertext
        Unprotect-Envelope $back $script:Rsa $script:Kem | Should -Not -BeNullOrEmpty
    }
}

Describe 'Get-ThreadSafeError' {
    It 'cuts response excerpts' {
        Get-ThreadSafeError -Message 'WHMCS error. Response: {"message":"secret thread"}' | Should -Not -BeLike '*secret thread*'
    }
}
