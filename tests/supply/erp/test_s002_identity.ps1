#requires -Version 7.4
# 只用临时测试证书和合成身份。默认载入验证脚本不能读凭据或发请求。
$ErrorActionPreference = 'Stop'
function Import-Clixml { throw 'offline test cannot read credentials' }
. (Join-Path $PSScriptRoot 'verify_s002_identity.ps1')

function Assert-Result($condition, $name) {
    if (-not $condition) { throw "FAIL $name" }
}

$key = [Security.Cryptography.RSA]::Create(2048)
$request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
    'CN=offline', $key, [Security.Cryptography.HashAlgorithmName]::SHA256,
    [Security.Cryptography.RSASignaturePadding]::Pkcs1)
$now = [DateTimeOffset]::UtcNow
$cert = $request.CreateSelfSigned($now.AddDays(-1), $now.AddDays(1))
$expired = $request.CreateSelfSigned($now.AddDays(-2), $now.AddDays(-1))
function Test-Sample($leaf, $digest, $uri, $errors) {
    $handler = New-S002Handler $digest
    $message = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::Get, $uri)
    try {
        Assert-Result (!$handler.AllowAutoRedirect -and !$handler.UseProxy -and !$handler.UseCookies) 'transport'
        return $handler.ServerCertificateCustomValidationCallback.Invoke($message,$leaf,$null,$errors)
    } finally { $handler.Dispose(); $message.Dispose() }
}
try {
    $url = 'https://47.107.76.124/lingxing-erp/api/v1/me'
    $pin = $cert.GetCertHashString('SHA256')
    Assert-Result (Test-Sample $cert $pin $url 4) 'trusted self-signed'
    Assert-Result (!(Test-Sample $cert ('0' * 64) $url 0)) 'changed pin even with trusted issuer'
    Assert-Result (!(Test-Sample $cert $pin $url 6)) 'TLS name mismatch'
    Assert-Result (!(Test-Sample $cert $pin 'https://example.invalid/' 0)) 'wrong host'
    Assert-Result (!(Test-Sample $cert $pin ($url + '/x') 0)) 'wrong route'
    Assert-Result (!(Test-Sample $expired ($expired.GetCertHashString('SHA256')) $url 4)) 'expired'
    Assert-Result (Test-S002Identity @{id=1} @{id=1}) 'id'
    Assert-Result (!(Test-S002Identity @{id=1;username='a'} @{id=2;username='a'})) 'inconsistent id'
    Assert-Result (!(Test-S002Identity @{} @{})) 'no shared id'
    Write-Output 'PASS offline S-002 certificate, scope and identity checks'
} finally { $cert.Dispose(); $expired.Dispose(); $key.Dispose() }
