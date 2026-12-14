# TEMP (not for merge): who owns a domain in WHMCS. Prints ids, statuses and product names only (public log: no names, emails, phones).
param([string]$ApiUrl, [string]$Domain)
. "$PSScriptRoot/whmcs-api-common.ps1"
$creds = Resolve-WhmcsCredentials
function Call($b) { $b2 = @{ identifier = $creds.Identifier; secret = $creds.Secret; responsetype = 'json' } + $b; Invoke-WhmcsApi -ApiUrl $ApiUrl -Body $b2 }
$d = Call @{ action = 'GetClientsDomains'; domain = $Domain }
"domains found: $($d.totalresults)"
foreach ($x in @($d.domains.domain)) {
  "domain id=$($x.id) client=$($x.userid) status=$($x.status) reg=$($x.regdate) expiry=$($x.expirydate) next due=$($x.nextduedate) registrar=$($x.registrar) recurring=$($x.recurringamount) autorenew=$(-not $x.donotrenew) idprotect=$($x.idprotection)"
  $c = Call @{ action = 'GetClientsDetails'; clientid = $x.userid; stats = 'true' }
  "client $($x.userid): status=$($c.client.status) created=$($c.client.datecreated) lastlogin=$($c.client.lastlogin) companyname_set=$(-not [string]::IsNullOrWhiteSpace($c.client.companyname)) country=$($c.client.countrycode) email_domain=$(($c.client.email -split '@')[-1])"
  $p = Call @{ action = 'GetClientsProducts'; clientid = $x.userid; limitnum = 50 }
  foreach ($s in @($p.products.product)) { "  service id=$($s.id) product=$($s.name) domain=$($s.domain) status=$($s.status) reg=$($s.regdate) server=$($s.servername) username=$($s.username)" }
  $alld = Call @{ action = 'GetClientsDomains'; clientid = $x.userid; limitnum = 50 }
  foreach ($y in @($alld.domains.domain)) { "  domain $($y.domainname) status=$($y.status) expiry=$($y.expirydate)" }
  $t = Call @{ action = 'GetTickets'; clientid = $x.userid; limitnum = 10; ignore_dept_assignments = 'true' }
  "tickets total=$($t.totalresults)"
  foreach ($k in @($t.tickets.ticket)) { "  ticket #$($k.tid) status=$($k.status) last=$($k.lastreply) dept=$($k.deptname)" }
}
