<#
.SYNOPSIS
  Instala Monitor en Google Antigravity (App + CLI + Agente de Antigravity IDE)
  y empaqueta e instala la extensión visual .vsix en Antigravity IDE.
#>
param(
    [switch]$SkipIdeExtension
)

$ErrorActionPreference = "Stop"
$AgyDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $AgyDir
$PluginDst = Join-Path $HOME ".gemini\config\plugins\claude-monitor"
$VsixFile = Join-Path $AgyDir "claude-monitor-antigravity-0.9.0.vsix"

Write-Host "==> 1/2 Instalando plugin nativo en Antigravity ($PluginDst)..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $PluginDst | Out-Null

foreach ($item in @("plugin.json", "mcp_config.json", "hooks.json", "LICENSE", "NOTICE", "ANTIGRAVITY.md", "CONFIGURAR.md", "assets", "rules", "collector", "antigravity")) {
    $srcPath = Join-Path $RepoRoot $item
    $dstPath = Join-Path $PluginDst $item
    if (Test-Path $dstPath) { Remove-Item -Recurse -Force $dstPath }
    if (Test-Path $srcPath) { Copy-Item -Recurse -Force $srcPath $dstPath }
}

$SkillsDst = Join-Path $PluginDst "skills"
if (Test-Path $SkillsDst) { Remove-Item -Recurse -Force $SkillsDst }
New-Item -ItemType Directory -Force -Path $SkillsDst | Out-Null
foreach ($sk in @("monitor-antigravity", "orquestar", "revisar-alcance")) {
    Copy-Item -Recurse -Force (Join-Path $RepoRoot "skills\$sk") (Join-Path $SkillsDst $sk)
}
Write-Host "    [OK] Plugin instalado en $PluginDst" -ForegroundColor Green

if (-not $SkipIdeExtension) {
    Write-Host "==> 2/2 Empaquetando e instalando extensión visual (.vsix) en Antigravity IDE..." -ForegroundColor Cyan
    python (Join-Path $AgyDir "ide-extension\build_vsix.py")
    $IdeCandidates = @(@(
        (Get-Command "antigravity-ide" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        "$env:LOCALAPPDATA\Programs\Antigravity IDE\bin\antigravity-ide.cmd",
        "$env:LOCALAPPDATA\Programs\Antigravity\bin\antigravity-ide.cmd"
    ) | Where-Object { $_ -and (Test-Path $_) })

    if ($IdeCandidates.Count -gt 0) {
        $IdeCli = $IdeCandidates[0]
        & $IdeCli --install-extension $VsixFile --force
        Write-Host "    [OK] Extensión instalada en Antigravity IDE mediante $IdeCli" -ForegroundColor Green
    } else {
        Write-Host "    [AVISO] No se encontró antigravity-ide en rutas estándar. Puedes instalar manualmente:" -ForegroundColor Yellow
        Write-Host "            Extensions -> '...' -> Install from VSIX... -> $VsixFile" -ForegroundColor Yellow
    }
}

Write-Host "`nListo. Monitor está activo para Google Antigravity y Antigravity IDE." -ForegroundColor Green
