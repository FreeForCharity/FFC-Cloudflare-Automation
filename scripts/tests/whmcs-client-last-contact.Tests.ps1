<#
.SYNOPSIS
    Pester (v5) unit tests for whmcs-client-last-contact.ps1 (workflow 248).
    Offline fixtures only, no WHMCS call.

    Run locally: Invoke-Pester -Path scripts/tests -Output Detailed
#>

BeforeAll {
    $scriptsDir = Split-Path $PSScriptRoot -Parent
    . (Join-Path $scriptsDir 'whmcs-client-last-contact.ps1')

    function New-Reply([string]$Date, [string]$Admin, [string]$Message) {
        [pscustomobject]@{ date = $Date; admin = $Admin; message = $Message; name = 'n'; email = 'e' }
    }
    function New-Ticket([string]$Tid, [string]$UserId, [string]$Subject, [object[]]$Replies, [string]$Email = '') {
        [pscustomobject]@{
            ticketid = "9$Tid"; tid = $Tid; userid = $UserId; subject = $Subject; email = $Email
            replies = [pscustomobject]@{ reply = $Replies }
        }
    }
}

Describe 'ConvertFrom-WhmcsLastLogin' {
    It 'keeps the date and drops the IP address and host' {
        $out = ConvertFrom-WhmcsLastLogin 'Date: 01/12/2026 10:22<br>IP Address: 203.0.113.9<br>Host: example.net'
        $out | Should -Be '01/12/2026 10:22'
        $out | Should -Not -Match '203\.0'
    }
    It 'returns empty for "No Login Logged" and blank' {
        ConvertFrom-WhmcsLastLogin 'No Login Logged' | Should -Be ''
        ConvertFrom-WhmcsLastLogin '' | Should -Be ''
    }
    It 'refuses anything that is not date-shaped' {
        ConvertFrom-WhmcsLastLogin 'Date: someone@example.org' | Should -Be ''
    }
}

Describe 'Test-FfcAuthoredOpener' {
    It 'recognises FFC notices by subject prefix, phone number or hub link' {
        Test-FfcAuthoredOpener -Subject '[Application] Are you still interested?' -Message 'x' | Should -BeTrue
        Test-FfcAuthoredOpener -Subject 'Your website is offline' -Message 'text Clarke Moyer at 520-222-8104' | Should -BeTrue
        Test-FfcAuthoredOpener -Subject 'Hello' -Message 'reply in your client area at https://freeforcharity.org/hub' | Should -BeTrue
        Test-FfcAuthoredOpener -Subject 'Re: your ticket #811373' -Message 'x' | Should -BeTrue
    }
    It 'treats an ordinary charity-written ticket as the charity''s' {
        Test-FfcAuthoredOpener -Subject 'Need help with our domain' -Message 'Our email stopped working.' | Should -BeFalse
    }
}

Describe 'Get-TicketContactEvents' {
    It 'attributes an API-opened FFC notice to FFC and the client''s reply to the charity' {
        $t = New-Ticket '111' '42' '[Application] Are you still interested?' @(
            (New-Reply '2026-11-16 10:00:00' '' 'Text Clarke at 520-222-8104'),
            (New-Reply '2026-11-18 09:00:00' '' 'Yes we are!'),
            (New-Reply '2026-11-30 12:00:00' 'Clarke Moyer' 'Thanks'))
        $ev = @(Get-TicketContactEvents -Ticket $t)
        $ev.Count | Should -Be 3
        $ev[0].who | Should -Be 'ffc'; $ev[0].kind | Should -Be 'opened'
        $ev[1].who | Should -Be 'charity'; $ev[1].kind | Should -Be 'reply'
        $ev[2].who | Should -Be 'ffc'
    }
    It 'counts a charity-opened ticket as charity contact' {
        $t = New-Ticket '222' '42' 'Website question' @((New-Reply '2026-10-01 08:00:00' '' 'Can you help?'))
        $ev = @(Get-TicketContactEvents -Ticket $t)
        $ev[0].who | Should -Be 'charity'
    }
    It 'never carries message text into an event' {
        $t = New-Ticket '333' '42' 'Q' @((New-Reply '2026-10-01 08:00:00' '' 'SECRET-BODY'))
        $ev = @(Get-TicketContactEvents -Ticket $t)
        ($ev | ConvertTo-Json -Depth 4) | Should -Not -Match 'SECRET-BODY'
    }
    It 'skips undated messages' {
        $t = New-Ticket '444' '42' 'Q' @((New-Reply '0000-00-00 00:00:00' '' 'x'))
        @(Get-TicketContactEvents -Ticket $t).Count | Should -Be 0
    }
}

Describe 'New-LastContactSummary' {
    It 'picks the newest charity and FFC message, the newest order, and keeps guests apart' {
        $clients = @([pscustomobject]@{ id = '42'; firstname = 'Ann'; lastname = 'Lee'; companyname = 'Org'; email = 'A@Org.org'; status = 'Active'; datecreated = '2024-01-02' })
        $orders = @(
            [pscustomobject]@{ id = '10'; userid = '42'; date = '2025-05-01 00:00:00'; status = 'Active' },
            [pscustomobject]@{ id = '11'; userid = '42'; date = '2026-02-01 00:00:00'; status = 'Pending' })
        $events = @(
            [pscustomobject]@{ date = '2026-11-18 09:00:00'; who = 'charity'; kind = 'reply'; tid = '111'; subject = 's1'; userid = '42'; email = '' },
            [pscustomobject]@{ date = '2026-10-01 08:00:00'; who = 'charity'; kind = 'opened'; tid = '222'; subject = 's2'; userid = '42'; email = '' },
            [pscustomobject]@{ date = '2026-11-30 12:00:00'; who = 'ffc'; kind = 'reply'; tid = '111'; subject = 's1'; userid = '42'; email = '' },
            [pscustomobject]@{ date = '2026-09-01 12:00:00'; who = 'charity'; kind = 'opened'; tid = '555'; subject = 'g'; userid = '0'; email = 'guest@x.org' })
        $s = New-LastContactSummary -Clients $clients -LastLoginById @{ '42' = '01/12/2026 10:22' } -Orders $orders -Events $events
        $c = $s.clients[0]
        $c.email | Should -Be 'a@org.org'
        $c.last_charity_message.date | Should -Be '2026-11-18 09:00:00'
        $c.last_ffc_message.date | Should -Be '2026-11-30 12:00:00'
        $c.last_order.id | Should -Be '11'
        $c.ticket_count | Should -Be 2
        $c.last_login | Should -Be '01/12/2026 10:22'
        $s.guests.Count | Should -Be 1
        $s.guests[0].email | Should -Be 'guest@x.org'
    }
    It 'leaves a client with no contact at all with null last messages' {
        $clients = @([pscustomobject]@{ id = '7'; firstname = 'B'; lastname = 'C'; companyname = ''; email = 'b@c.org'; status = 'Active'; datecreated = '2020-01-01' })
        $s = New-LastContactSummary -Clients $clients -LastLoginById @{} -Orders @() -Events @()
        $s.clients[0].last_charity_message | Should -BeNullOrEmpty
        $s.clients[0].order_count | Should -Be 0
    }
}
