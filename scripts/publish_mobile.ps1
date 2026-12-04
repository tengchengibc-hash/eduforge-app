[CmdletBinding()]
param(
    [string]$CommitMessage = ''
)

$ErrorActionPreference = 'Stop'

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$git = if (Get-Command 'git' -ErrorAction SilentlyContinue) { 'git' } else { 'C:\Users\zhouh\tools\MinGit\cmd\git.exe' }
$gh = if (Get-Command 'gh' -ErrorAction SilentlyContinue) { 'gh' } else { 'C:\Users\zhouh\tools\gh\bin\gh.exe' }

if ([string]::IsNullOrWhiteSpace($env:HTTPS_PROXY)) {
    $env:HTTPS_PROXY = 'http://127.0.0.1:10808'
    $env:HTTP_PROXY = 'http://127.0.0.1:10808'
}

Set-Location $repo
python -m eduforge.builder

& $git -C $repo add -A
$bad = (& $git -C $repo ls-files) | Where-Object { $_ -match 'library/|\\.env|\\.pdf$|\\.docx?$' }
if ($bad) {
    throw "安全拦截：禁止向远端提交私有教材或密钥文件：$bad"
}

$dirty = & $git -C $repo status --porcelain
if (-not [string]::IsNullOrWhiteSpace(($dirty -join ''))) {
    if ([string]::IsNullOrWhiteSpace($CommitMessage)) {
        $CommitMessage = "chore(mobile): $(Get-Date -Format 'yyyy-MM-dd HH:mm') 更新离线课程与手机App资源"
    }
    & $git -C $repo commit -m $CommitMessage
}

$tok = (& $gh auth token).Trim()
if ([string]::IsNullOrWhiteSpace($tok)) {
    throw '请先登录 GitHub CLI (gh auth login)。'
}
$b64 = [Convert]::ToBase64String([System.Text.Encoding]::ASCII.GetBytes("x-access-token:$tok"))
$hdr = "http.https://github.com/.extraheader=AUTHORIZATION: basic $b64"

& $git -C $repo -c $hdr push origin main
if ($LASTEXITCODE -ne 0) { throw '推送 main 分支失败。' }

$treeHash = (& $git -C $repo rev-parse 'HEAD:dist').Trim()
if ([string]::IsNullOrWhiteSpace($treeHash)) { throw '未能读取 HEAD:dist 树对象。' }

$commitHash = (& $git -C $repo commit-tree $treeHash -m "deploy(pages): $(Get-Date -Format 'yyyy-MM-dd HH:mm') 发布 EduForge PWA 离线端").Trim()
& $git -C $repo -c $hdr push -f origin "${commitHash}:refs/heads/gh-pages"
if ($LASTEXITCODE -ne 0) { throw '推送 gh-pages 分支失败。' }

Write-Host '[OK] 已将最新课程同步至 main 与 gh-pages 分支！'
