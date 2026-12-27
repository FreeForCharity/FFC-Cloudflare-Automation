<#
.SYNOPSIS
    Pester (v5/v6) tests: whmcs-domain-nameservers-update.ps1 must push nameservers to
    the REGISTRAR, not only to WHMCS's own domain record.

.DESCRIPTION
    Regression cover for 2026-12-06 (cortesdesignworks.com). Workflow 102's
    nameserver step called only UpdateClientDomain, which edits the WHMCS database
    and never reaches the registrar. The run printed "Updated WHMCS nameservers" and
    exited 0 while the .com registry kept the old nameservers, so mail stayed down.

    The script now (a) asks the registrar what it holds (DomainGetNameservers),
    (b) pushes with DomainUpdateNameservers when the registrar differs, even when the
    WHMCS record already matches, and (c) re-reads the registrar and fails on a
    mismatch. RDAP is read last and only warns unless -RequireRegistryMatch.

    The WHMCS API and RDAP are faked by a global Invoke-RestMethod function, which
    PowerShell resolves ahead of the cmdlet, so the real script runs end to end with
    no network.

    Run locally: Invoke-Pester -Path scripts/tests -Output Detailed
#>

BeforeAll {
    $script:Target = Join-Path $PSScriptRoot '..' 'whmcs-domain-nameservers-update.ps1'

    function Invoke-Target {
        param([hashtable]$Extra = @{})
        $env:WHMCS_API_IDENTIFIER = 'test-id'
        $env:WHMCS_API_SECRET = 'test-secret'
        # The script reports failure by throwing. In-process, a throw surfaces
        # here as an exception, so map it to the exit code pwsh -File would give.
        $exit = 0
        try {
            $out = & $script:Target -Domain 'example.com' -NameServer1 'ns1.freeforcharity.org' -NameServer2 'ns2.freeforcharity.org' -ApiUrl 'https://freeforcharity.org/hub/includes/api.php' @Extra *>&1 | Out-String
        }
        catch {
            $exit = 1
            $out = $_.Exception.Message
        }
        return [pscustomobject]@{ Output = $out; Exit = $exit }
    }

    function global:Invoke-RestMethod {
        param($Method, $Uri, $Headers, $Body, $ContentType, $TimeoutSec, $ErrorAction)
        if ([string]$Uri -like 'https://rdap*') {
            return [pscustomobject]@{ nameservers = @($global:FakeRdap | ForEach-Object { [pscustomobject]@{ ldhName = $_ } }) }
        }
        $global:FakeCalls += , $Body.action
        if ($Body.domainid) { $global:FakeDomainIds += , [string]$Body.domainid }
        switch ($Body.action) {
            'GetClientsDomains' {
                $live = [pscustomobject]@{ id = '42'; domainname = 'example.com'; registrar = 'enom'; status = 'Active'; ns1 = $global:FakeDb[0]; ns2 = $global:FakeDb[1] }
                $all = @($global:FakeOtherRecords) + $live
                return [pscustomobject]@{ result = 'success'; totalresults = $all.Count; domains = [pscustomobject]@{ domain = $all } }
            }
            'DomainGetNameservers' { return [pscustomobject]@{ result = 'success'; ns1 = $global:FakeReg[0]; ns2 = $global:FakeReg[1]; ns3 = $global:FakeReg[2]; ns4 = $global:FakeReg[3] } }
            'DomainUpdateNameservers' {
                if (-not $global:FakeRegistrarIgnoresWrites) {
                    # Like a registrar that keeps a slot the caller did not mention.
                    $keep = @($global:FakeReg)
                    $global:FakeReg = @($Body.ns1, $Body.ns2) + @(3, 4 | ForEach-Object { if ($Body.ContainsKey("ns$_")) { $Body["ns$_"] } else { $keep[$_ - 1] } })
                }
                return [pscustomobject]@{ result = 'success' }
            }
            'UpdateClientDomain' { $global:FakeDb = @($Body.ns1, $Body.ns2); return [pscustomobject]@{ result = 'success' } }
        }
    }
}

AfterAll {
    Remove-Item -Path Function:\global:Invoke-RestMethod -ErrorAction SilentlyContinue
}

Describe 'whmcs-domain-nameservers-update.ps1 registrar push' {
    BeforeEach {
        $global:FakeCalls = @()
        $global:FakeDomainIds = @()
        $global:FakeOtherRecords = @()
        $global:FakeRegistrarIgnoresWrites = $false
        $global:FakeRdap = @('NS1.FREEFORCHARITY.ORG', 'NS2.FREEFORCHARITY.ORG')
    }

    It 'pushes to the registrar even when the WHMCS record already matches (the Cortes case)' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')

        $r = Invoke-Target
        $r.Exit | Should -Be 0
        $global:FakeCalls | Should -Contain 'DomainUpdateNameservers'
        $global:FakeCalls | Should -Not -Contain 'UpdateClientDomain'
        $r.Output | Should -Match 'Registrar readback matches'
    }

    It 'updates both the WHMCS record and the registrar when both differ' {
        $global:FakeDb = @('', '')
        $global:FakeReg = @('old1.example.net', 'old2.example.net')

        $r = Invoke-Target
        $r.Exit | Should -Be 0
        $global:FakeCalls | Should -Contain 'UpdateClientDomain'
        $global:FakeCalls | Should -Contain 'DomainUpdateNameservers'
    }

    It 'fails when the registrar readback still shows the old nameservers' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')
        $global:FakeRegistrarIgnoresWrites = $true

        $r = Invoke-Target
        $r.Exit | Should -Be 1
        $r.Output | Should -Match 'Registrar readback does not match'
    }

    It 'is a no-op only when the WHMCS record AND the registrar already match' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')

        $r = Invoke-Target
        $r.Exit | Should -Be 0
        $r.Output | Should -Match 'already match in the WHMCS record and registrar'
        $global:FakeCalls | Should -Not -Contain 'DomainUpdateNameservers'
    }

    It 'writes nothing on -DryRun but reports the registrar change it would make' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')

        $r = Invoke-Target -Extra @{ DryRun = $true }
        $r.Exit | Should -Be 0
        $r.Output | Should -Match '2 registrar change'
        $global:FakeCalls | Should -Not -Contain 'DomainUpdateNameservers'
        $global:FakeCalls | Should -Not -Contain 'UpdateClientDomain'
    }

    It 'warns (not fails) on an RDAP lag, and fails with -RequireRegistryMatch' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')
        $global:FakeRdap = @('ANITA.NS.CLOUDFLARE.COM', 'JOEL.NS.CLOUDFLARE.COM')

        $r = Invoke-Target
        $r.Exit | Should -Be 0
        $r.Output | Should -Match 'Registry \(RDAP\) still lists'

        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')
        $r2 = Invoke-Target -Extra @{ RequireRegistryMatch = $true }
        $r2.Exit | Should -Be 1
    }

    It '-Exact empties the slots the old provider still holds' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org', 'old3.example.net', 'old4.example.net')

        $r = Invoke-Target
        $r.Output | Should -Match 'already match'

        $r = Invoke-Target -Extra @{ Exact = $true }
        $r.Exit | Should -Be 0
        $global:FakeCalls | Should -Contain 'DomainUpdateNameservers'
        @($global:FakeReg | Where-Object { $_ }) | Should -Be @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
    }

    It '-Exact fails when the registrar keeps an old slot' {
        $global:FakeDb = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org')
        $global:FakeReg = @('ns1.freeforcharity.org', 'ns2.freeforcharity.org', 'old3.example.net')
        $global:FakeRegistrarIgnoresWrites = $true

        $r = Invoke-Target -Extra @{ Exact = $true }
        $r.Exit | Should -Be 1
        $r.Output | Should -Match 'Registrar readback does not match'
    }

    It 'takes the live record with a registrar when WHMCS holds several of one domain' {
        $global:FakeOtherRecords = @(
            [pscustomobject]@{ id = '7'; domainname = 'example.com'; registrar = ''; status = 'Active' }
            [pscustomobject]@{ id = '8'; domainname = 'example.com'; registrar = 'enom'; status = 'Cancelled' }
        )
        $global:FakeDb = @('', '')
        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')

        $r = Invoke-Target
        $r.Exit | Should -Be 0
        @($global:FakeDomainIds | Select-Object -Unique) | Should -Be @('42')
    }

    It '-WhmcsRecordOnly never calls the registrar' {
        $global:FakeDb = @('', '')
        $global:FakeReg = @('anita.ns.cloudflare.com', 'joel.ns.cloudflare.com')

        $r = Invoke-Target -Extra @{ WhmcsRecordOnly = $true }
        $r.Exit | Should -Be 0
        $global:FakeCalls | Should -Contain 'UpdateClientDomain'
        $global:FakeCalls | Should -Not -Contain 'DomainGetNameservers'
        $global:FakeCalls | Should -Not -Contain 'DomainUpdateNameservers'
    }
}
