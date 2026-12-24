# Every domain FFC pays for should have a site repository; this pins how a
# paid domain is matched to one.
BeforeAll {
    . (Join-Path (Resolve-Path (Join-Path $PSScriptRoot '..')).Path 'scripts/domain-repo-coverage-common.ps1')
    $script:Repos = @{ 'example.org' = 'live'; 'old.org' = 'archived' }
}

Describe 'Get-DomainRepoCoverage' {
    It '<Domain> is <Expected>' -ForEach @(
        @{ Domain = 'Example.org'; Expected = 'repo' }
        @{ Domain = 'example.com'; Expected = 'sibling' }
        @{ Domain = 'old.org'; Expected = 'archived' }
        @{ Domain = 'missing.org'; Expected = 'none' }
    ) {
        (Get-DomainRepoCoverage -Domains @($Domain) -RepoDomains $script:Repos).State | Should -Be $Expected
    }
    It 'counts a repeated domain once' {
        @(Get-DomainRepoCoverage -Domains @('a.org', 'A.org ', '') -RepoDomains $script:Repos).Count | Should -Be 1
    }
}
