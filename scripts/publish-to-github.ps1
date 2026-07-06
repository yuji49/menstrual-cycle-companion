# 一键发布到 GitHub（需已安装 Git，推荐再装 GitHub CLI: winget install GitHub.cli）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts/publish-to-github.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/publish-to-github.ps1 -Username YOUR_GITHUB_USER -Visibility private

param(
    [string]$Username = "",
    [ValidateSet("public", "private")]
    [string]$Visibility = "public",
    [string]$RepoName = "menstrual-cycle-companion"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

function Require-Command($name) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
        throw "未找到 $name。请先安装：winget install Git.Git"
    }
}

Require-Command git

if (-not (Test-Path ".git")) {
    git init
    git branch -M main
}

git add -A
$status = git status --porcelain
if ($status) {
    git commit -m "Release menstrual cycle companion plugin v2.4.0"
} else {
    Write-Host "没有新的变更需要提交。"
}

if (Get-Command gh -ErrorAction SilentlyContinue) {
    $auth = gh auth status 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host "请先登录 GitHub CLI： gh auth login"
        exit 1
    }
    $exists = gh repo view "$RepoName" 2>$null
    if ($LASTEXITCODE -ne 0) {
        $args = @("repo", "create", $RepoName, "--source=.", "--remote=origin", "--push")
        if ($Visibility -eq "private") { $args += "--private" } else { $args += "--public" }
        gh @args
    } else {
        git push -u origin main
    }
    $owner = (gh api user --jq .login)
    Write-Host ""
    Write-Host "完成：https://github.com/$owner/$RepoName"
    exit 0
}

if (-not $Username) {
    Write-Host "未安装 gh，且未指定 -Username。"
    Write-Host "请先在 GitHub 网页新建空仓库，然后执行："
    Write-Host "  git remote add origin https://github.com/你的用户名/$RepoName.git"
    Write-Host "  git push -u origin main"
    exit 1
}

$remote = "https://github.com/$Username/$RepoName.git"
$hasOrigin = git remote | Select-String -Pattern "^origin$" -Quiet
if (-not $hasOrigin) {
    git remote add origin $remote
}
git push -u origin main
Write-Host ""
Write-Host "完成：https://github.com/$Username/$RepoName"
