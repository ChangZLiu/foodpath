# OpenTripPlanner for FoodPath on Windows (same as run.sh): walking and transit times from a starting point to each place.
#   .\run.ps1 serve     serve graph\graph.obj on http://localhost:8081 (GraphQL at /otp/gtfs/v1); ~4 min to load
#   .\run.ps1 build     rebuild the graph from graph\*.osm.pbf and graph\*.gtfs.zip (~10 min, needs ~10 GB memory)
# Needs Java 21+ (set JAVA to java.exe if it is not on PATH). The graph must come from the same OTP version as the jar.
param(
  [Parameter(Mandatory = $true)][ValidateSet('build', 'serve')][string]$Command,
  [int]$Port = 8081,
  [string]$Memory = ''
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$java = if ($env:JAVA) { $env:JAVA } else { 'java' }
$jar = Get-ChildItem -Path bin -Filter 'otp-*-shaded.jar' | Sort-Object Name | Select-Object -Last 1
if (-not $jar) { throw 'Put otp-2.6.0-shaded.jar in otp\bin first' }
$graph = Join-Path $PSScriptRoot 'graph'
if ($Command -eq 'build') {
  $mem = if ($Memory) { $Memory } else { '10G' }
  & $java "-Xmx$mem" -jar $jar.FullName --build --save $graph
} else {
  $mem = if ($Memory) { $Memory } else { '6G' }
  & $java "-Xmx$mem" -jar $jar.FullName --load --port $Port $graph
}
exit $LASTEXITCODE
