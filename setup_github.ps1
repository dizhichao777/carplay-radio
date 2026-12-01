<#
.SYNOPSIS
  一键将「行途新闻广播」推送到你的 GitHub 仓库，开启免费全自动云端播客更新。
.EXAMPLE
  .\setup_github.ps1 -RepoUrl "https://github.com/dizhichao777/carplay-radio.git"
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$RepoUrl
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".git")) {
    git init -b main
}

git add -A
$status = git status --porcelain
if ($status) {
    git commit -m "feat: 初始化行途新闻广播私人 CarPlay 电台（晓晓女主播版）"
}

$remotes = git remote
if ($remotes -contains "origin") {
    git remote set-url origin $RepoUrl
} else {
    git remote add origin $RepoUrl
}

Write-Host "`n正在推送到 $RepoUrl (main 分支)..." -ForegroundColor Cyan
git push -u origin main

if ($RepoUrl -match "github\.com[:/]([^/]+)/([^/.]+)") {
    $owner = $Matches[1]
    $repo = $Matches[2]
    $feedUrl = "https://$owner.github.io/$repo/feed.xml"
    Write-Host "`n推送成功！接下来在 GitHub 网页只需做两步：" -ForegroundColor Green
    Write-Host "1. 打开 https://github.com/$owner/$repo/actions -> 点击 'Build & Publish CarPlay Radio' -> 点一次 'Run workflow' 生成第一期云端节目"
    Write-Host "2. 等待约 2 分钟跑完后，打开 Settings -> Pages -> Source 选 'Deploy from a branch' -> 分支选 'gh-pages' -> Save"
    Write-Host "`n你的永久免费 iPhone Apple 播客订阅地址为：" -ForegroundColor Yellow
    Write-Host "   $feedUrl`n" -ForegroundColor White
}
