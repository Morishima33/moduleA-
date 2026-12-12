# Configure the optional A02 model in the current Windows user's environment.
$ErrorActionPreference = 'Stop'
$endpoint = 'https://api.openai.com/v1/chat/completions'
Write-Host "A02 API: $endpoint"

$model = (Read-Host 'OpenAI API 模型 ID').Trim()
if ($model -cnotmatch '\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\z') {
    Write-Host '请输入账户可用的 OpenAI API 模型 ID。'
    exit 1
}

$secret = Read-Host '本机 API 密钥（隐藏输入）' -AsSecureString
$buffer = [IntPtr]::Zero
try {
    $buffer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
    $key = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($buffer).Trim()
    if ($key -cnotmatch '\A[!-~]+\z') {
        Write-Host '密钥为空或含非法字符，未保存。'
        exit 1
    }
    [Environment]::SetEnvironmentVariable('MODULEA_A02_AI_API_URL', $endpoint, 'User')
    [Environment]::SetEnvironmentVariable('MODULEA_A02_AI_MODEL', $model, 'User')
    [Environment]::SetEnvironmentVariable('MODULEA_A02_AI_API_KEY', $key, 'User')
    Write-Host '配置已保存。请从资源管理器双击 restart_v2.cmd，使工作台读取新配置。'
} catch {
    Write-Host '保存配置失败，请检查当前 Windows 账户的用户环境变量写入权限。'
    exit 1
} finally {
    $key = $null
    if ($buffer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($buffer)
    }
    $secret.Dispose()
}
