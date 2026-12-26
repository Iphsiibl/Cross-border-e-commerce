#requires -Version 7.4
# 仅限项目授权的 S-002 测试账号。未显式选择时既不读凭据也不联网。
param([switch]$VerifyAccount, [string]$VerifiedSha256 = '')
$ErrorActionPreference = 'Stop'

function New-S002Handler([string]$pin) {
    if ($pin -cnotmatch '^[A-F0-9]{64}$') { throw 'invalid pin' }
    if (-not ('S002IdentityPolicy' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Net.Http;
using System.Net.Security;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;

public static class S002IdentityPolicy {
    public static HttpClientHandler Create(string pin) {
        var client = new HttpClientHandler { AllowAutoRedirect=false, UseCookies=false, UseProxy=false };
        client.ServerCertificateCustomValidationCallback = (request, cert, chain, errors) => {
            var uri = request.RequestUri.AbsoluteUri;
            if (uri != "https://47.107.76.124/lingxing-erp/api/auth-server/oauth/access-token" &&
                uri != "https://47.107.76.124/lingxing-erp/api/v1/me") return false;
            if (cert == null || (errors & ~SslPolicyErrors.RemoteCertificateChainErrors) != 0 ||
                cert.NotBefore.ToUniversalTime() > DateTime.UtcNow ||
                cert.NotAfter.ToUniversalTime() < DateTime.UtcNow ||
                cert.GetCertHashString(HashAlgorithmName.SHA256) != pin) return false;

            // Only this independently verified self-signed leaf is a trust anchor for this handler.
            using (var trusted = new X509Chain()) {
                trusted.ChainPolicy.TrustMode = X509ChainTrustMode.CustomRootTrust;
                trusted.ChainPolicy.CustomTrustStore.Add(cert);
                trusted.ChainPolicy.DisableCertificateDownloads = true;
                trusted.ChainPolicy.ApplicationPolicy.Add(new Oid("1.3.6.1.5.5.7.3.1"));
                return trusted.Build(cert) && trusted.ChainElements.Count == 1;
            }
        };
        return client;
    }
}
'@
    }
    return [S002IdentityPolicy]::Create($pin)
}

function Test-S002Identity($login, $profile) {
    $matched = $false
    foreach ($field in @('id', 'userId', 'user_id', 'username', 'account')) {
        $a = $login.$field
        $b = $profile.$field
        if ($null -eq $a -or $null -eq $b) { continue }
        foreach ($value in @($a,$b)) {
            if ($value -isnot [string] -and $value -isnot [int] -and $value -isnot [long]) { return $false }
        }
        if ([string]::IsNullOrWhiteSpace($a) -or [string]$a -cne [string]$b) { return $false }
        $matched = $true
    }
    return $matched
}

if (!$VerifyAccount) { return }
$stage = 'configuration'
$client = $content = $authResponse = $request = $meResponse = $null
try {
    if (!$IsWindows) { throw 'Windows required' }
    $pin = $VerifiedSha256.Replace(':','').ToUpperInvariant()
    $client = [Net.Http.HttpClient]::new((New-S002Handler $pin))
    $client.Timeout = [TimeSpan]::FromSeconds(15)
    $client.MaxResponseContentBufferSize = 1048576
    $stage = 'local credentials'
    $erp = Import-Clixml -LiteralPath "$env:LOCALAPPDATA\CrossBorderEcommerce\S002.clixml"
    foreach ($v in @($erp.appId, $erp.appSecret)) {
        if ($v -isnot [securestring] -or !$v.Length) { throw 'credential' }
    }
    $body = @{
        appId = [Net.NetworkCredential]::new('', $erp.appId).Password
        appSecret = [Net.NetworkCredential]::new('', $erp.appSecret).Password
    } | ConvertTo-Json -Compress
    $content = [Net.Http.StringContent]::new($body, [Text.Encoding]::UTF8, 'application/json')
    $stage = 'OAuth TLS or transport'
    $base = 'https://47.107.76.124/lingxing-erp/api'
    $authResponse = $client.PostAsync("$base/auth-server/oauth/access-token", $content).GetAwaiter().GetResult()
    $stage = 'OAuth HTTP ' + [int]$authResponse.StatusCode
    if ([int]$authResponse.StatusCode -ne 200) { throw 'rejected' }
    $auth = ($authResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json).data
    if ($auth.access_token -isnot [string] -or [string]::IsNullOrWhiteSpace($auth.access_token)) { throw 'token' }

    $stage = 'identity TLS or transport'
    $request = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::Get, "$base/v1/me")
    $request.Headers.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $auth.access_token)
    $meResponse = $client.SendAsync($request).GetAwaiter().GetResult()
    $stage = 'identity HTTP ' + [int]$meResponse.StatusCode
    if ([int]$meResponse.StatusCode -ne 200) { throw 'rejected' }
    $profile = ($meResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json).data
    if (!(Test-S002Identity $auth.user $profile)) { throw 'mismatch' }
    Write-Output 'PASS S-002 pinned TLS, OAuth 200, matching Bearer identity 200. No business data queried.'
} catch {
    Write-Output "STOP S-002 $stage"
    exit 1
} finally {
    foreach ($resource in @($meResponse, $request, $authResponse, $content, $client)) {
        if ($null -ne $resource) { $resource.Dispose() }
    }
    $auth = $profile = $body = $erp = $v = $null
}
